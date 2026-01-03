import pytest
from src.core.db.session import Base, engine, SessionLocal
from src.models.models import User
from src.repositories.backoffice_repository import BackOfficeUserRepository
from src.repositories.user_repository import UserRepository
from src.services.on_start import register_admin


from alembic import command
from alembic.config import Config
from sqlalchemy import text

@pytest.fixture(scope="session", autouse=True)
def apply_migrations():
    """
    Applies alembic migrations at the start of the test session.
    'autouse=True' ensures this runs without needing to call it in every test.
    """
    # 1. Load the alembic configuration
    # Ensure alembic.ini is in your project root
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

    # 2. Teardown: Drop everything directly (Faster & ignores naming issues)
    print("\n[Pytest] Cleaning up database...")
    Base.metadata.drop_all(bind=engine)
    with engine.connect() as conn:
        conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
        conn.commit()


# @pytest.fixture(scope="function")
# def admin_user(apply_migrations):
#     register_admin()

@pytest.fixture(scope="session", autouse=True)
def admin_user(apply_migrations):
    # Create a fresh session for this fixture
    print("\n[Pytest] Register admin user...")
    db = SessionLocal()
    try:
        # Pass the session explicitly
        user = register_admin(db)
        return user
    except Exception as e:
        db.rollback()
        print(f"[Pytest] Error creating admin: {e}")
        raise
    finally:
        db.close()
