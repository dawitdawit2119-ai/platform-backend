from typing import Dict
import pytest
from src.core.db.session import Base, engine, SessionLocal
from src.domain.enums.organization import OrganizationTypeEnum
from src.domain.enums.user import UserTypeEnum
from src.models.models import Organization, User
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from tests.register_users_fixture import UserOrgDataFactory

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

    ]

    for user_type, index, key, org_key in user_types_with_keys:
        user = UserOrgDataFactory.get_user_by_type(user_type=user_type, index=index)
        if org_key:
            user.organization_id = created_objects[org_key].id
        registered_user = UserOrgDataFactory.register_user(data=user)
        created_objects[key] = registered_user

    return created_objects