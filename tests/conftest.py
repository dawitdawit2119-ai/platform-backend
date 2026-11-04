from typing import Dict
import pytest
from src.core.db.session import Base, engine, SessionLocal
from src.domain.enums.organization import OrganizationTypeEnum
from src.domain.enums.user import UserTypeEnum
from src.domain.enums.document import DocumentEntityType, DocumentStatusEnum, DocumentTypeEnum
from src.models.models import Document, Organization, User
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from tests.register_users_fixture import UserOrgDataFactory
from src.core.settings.settings import settings


SENT_SQS_MESSAGES: list = []


@pytest.fixture(scope="session", autouse=True)
def fake_sqs():
    """Record queued jobs instead of sending them to AWS."""
    from src.aws_sqs_client.sqs_client import SQSClient

    async def connect(self):
        self._client = None

    async def close(self):
        pass

    async def publish_message(self, message_body, message_attributes=None, delay_seconds=0):
        SENT_SQS_MESSAGES.append(message_body)
        return {"message_id": f"test-{len(SENT_SQS_MESSAGES)}", "md5_of_message_body": "", "success": True}

    async def publish_batch(self, messages, message_attributes=None):
        SENT_SQS_MESSAGES.extend(messages)
        return {"successful": [{"Id": str(i)} for i in range(len(messages))], "failed": [], "total_sent": len(messages)}

    patch = pytest.MonkeyPatch()
    patch.setattr(SQSClient, "connect", connect)
    patch.setattr(SQSClient, "close", close)
    patch.setattr(SQSClient, "publish_message", publish_message)
    patch.setattr(SQSClient, "publish_batch", publish_batch)
    yield SENT_SQS_MESSAGES
    patch.undo()


class FakeS3Client:
    """In-memory stand-in for the boto3 S3 client calls the app makes."""

    def __init__(self):
        self.objects: dict = {}

    def put_object(self, Bucket, Key, Body=b"", **kwargs):
        self.objects[Key] = Body if isinstance(Body, bytes) else Body.read()
        return {"ETag": "test"}

    def get_object(self, Bucket, Key, **kwargs):
        import io
        return {"Body": io.BytesIO(self.objects.get(Key, b""))}

    def head_object(self, Bucket, Key, **kwargs):
        return {"ContentLength": len(self.objects.get(Key, b""))}

    def delete_object(self, Bucket, Key, **kwargs):
        self.objects.pop(Key, None)
        return {}

    def generate_presigned_url(self, operation, Params=None, ExpiresIn=3600, **kwargs):
        return f"https://test-bucket.local/{(Params or {}).get('Key', '')}"


ORIGINAL_S3_INIT = None  # the real S3FileService.__init__, for tests of the storage config


@pytest.fixture(scope="session", autouse=True)
def fake_s3():
    """Keep uploads in memory instead of sending them to S3."""
    import gc
    from src.services.s3_service import S3FileService

    global ORIGINAL_S3_INIT
    client = FakeS3Client()
    original_init = ORIGINAL_S3_INIT = S3FileService.__init__

    def init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        self.s3_client = client
        self.presign_client = client

    patch = pytest.MonkeyPatch()
    patch.setattr(S3FileService, "__init__", init)
    # Module-level instances were created at import time
    previous = {}
    for obj in gc.get_objects():
        if isinstance(obj, S3FileService):
            previous[id(obj)] = (obj, obj.s3_client, obj.presign_client)
            obj.s3_client = client
            obj.presign_client = client
    yield client
    for obj, original_client, original_presign in previous.values():
        obj.s3_client = original_client
        obj.presign_client = original_presign
    patch.undo()


@pytest.fixture
def sqs_messages(fake_sqs):
    """Jobs queued during the current test."""
    fake_sqs.clear()
    return fake_sqs


@pytest.fixture(scope="session", autouse=True)
def disable_captcha():
    """Tests log in directly; captcha images can't be solved here."""
    previous = settings.require_captcha
    settings.require_captcha = False
    yield
    settings.require_captcha = previous

@pytest.fixture(scope="session", autouse=True)
def apply_migrations():
    """
    Applies alembic migrations at the start of the test session.
    'autouse=True' ensures this runs without needing to call it in every test.
    """
    # 1. Load the alembic configuration
    # Ensure alembic.ini is in your project root
    # Teardown drops every table, so refuse to run against anything but a *_test database
    if not engine.url.database or not engine.url.database.endswith("_test"):
        pytest.exit(f"Refusing to run tests against database '{engine.url.database}'. "
                    "Point DB_NAME at a database ending in '_test'.", returncode=1)

    alembic_cfg = Config("alembic.ini")
    
    # 2. Optional: Override the database URL to use a test database
    # This prevents accidentally wiping your local dev data
    # alembic_cfg.set_main_option("sqlalchemy.url", settings.TEST_DATABASE_URL)

    # 3. Run the migrations
    print("\n[Pytest] Applying migrations...")
    command.upgrade(alembic_cfg, "head")

    yield # Tests run here

    # 4. Optional: Rollback migrations after all tests are done
    # print("\n[Pytest] Rolling back migrations...")
    # command.downgrade(alembic_cfg, "base")


    try:
        # Close all connections in the pool first
        engine.dispose()  # This is key — closes all connections forcefully
        
        # Now drop everything
        Base.metadata.drop_all(bind=engine)
        
        # Drop alembic_version table if it still exists
        with engine.connect() as conn:
            conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
            conn.commit()
            
        print("[Pytest] Database cleanup completed successfully.")
    except Exception as e:
        print(f"[Pytest] Error during database cleanup: {e}")
        raise  # Re-raise so you know if it fails

    # 2. Teardown: Drop everything directly (Faster & ignores naming issues)
    # print("\n[Pytest] Cleaning up database...")
    # Base.metadata.drop_all(bind=engine)
    # with engine.connect() as conn:
    #     conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
    #     conn.commit()


@pytest.fixture(scope="session", autouse=True)
def user_and_organization_setup(apply_migrations) -> Dict[str, User | Organization]:
    """
    Seed the database with test users and organizations for the test session.
    Returns a dictionary of created objects for easy access in tests.
    """

    created_objects: Dict[str, User | Organization] = {}

    # -------------------- Organizations -------------------- #
    org_types_with_indices = [
        (OrganizationTypeEnum.SHIPPER, 0, "shipper1"),
        (OrganizationTypeEnum.SHIPPER, 1, "shipper2"),
        (OrganizationTypeEnum.TRANSPORTER, 0, "transporter1"),
        (OrganizationTypeEnum.TRANSPORTER, 1, "transporter2"),
    ]

    for org_type, index, key in org_types_with_indices:
        org = UserOrgDataFactory.get_org_by_type(org_type=org_type, index=index)
        registered_org = UserOrgDataFactory.register_organization(data=org)
        created_objects[key] = registered_org

    # -------------------- Users -------------------- #
    user_types_with_keys = [
        (UserTypeEnum.ADMIN, 0, "admin_user", None),
        (UserTypeEnum.SHIPPER, 0, "shipper_user1", "shipper1"),
        (UserTypeEnum.SHIPPER, 1, "shipper_user2", "shipper2"),
        (UserTypeEnum.CUSTOMER_SUPPORT, 0, "cs_user1", None),  # <-- Add CS user
        (UserTypeEnum.TRANSPORTER, 0, "transporter_user1", "transporter1"),
        (UserTypeEnum.TRANSPORTER, 1, "transporter_user2", "transporter2"),

    ]

    for user_type, index, key, org_key in user_types_with_keys:
        user = UserOrgDataFactory.get_user_by_type(user_type=user_type, index=index)
        if org_key:
            user.organization_id = created_objects[org_key].id
        registered_user = UserOrgDataFactory.register_user(data=user)
        created_objects[key] = registered_user

    # Shippers may only create ships once these organization documents are approved
    with SessionLocal() as db:
        for key in ("shipper1", "shipper2"):
            for doc_type in (DocumentTypeEnum.TRADE_LICENCE, DocumentTypeEnum.AUTHORISED_CONTACT_PERSON_COMPANY_ID):
                db.add(Document(
                    organization_id=created_objects[key].id,
                    document_type=doc_type,
                    entity_type=DocumentEntityType.ORGANIZATION,
                    status=DocumentStatusEnum.APPROVED,
                    file_path=f"test/{key}/{doc_type.value}.pdf",
                    file_ext="pdf",
                ))
        # Tokens issued before user.updated_at are rejected. The DB clock can run ahead of the
        # test process (e.g. Docker VM drift), so date the seeded rows a minute back.
        db.execute(text("UPDATE \"user\" SET created_at = now() - interval '1 minute', updated_at = now() - interval '1 minute'"))
        db.commit()

    return created_objects