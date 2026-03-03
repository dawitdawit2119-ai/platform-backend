from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from src.core.settings.settings import settings
import os
import logging

logger = logging.getLogger(__name__)

LOCK_ID = 987654  # constant across all instances

def run_migrations():
    if not settings.enable_auto_migration:
        logger.info("Auto-migration disabled (ENABLE_AUTO_MIGRATION=false), skipping migrations")
        return
    
    # In Lambda, only run migrations if we can acquire the lock non-blocking
    # This prevents connection exhaustion when many Lambda instances start simultaneously
    # If lock is already held, skip migrations (another instance is running them)
    is_lambda = bool(os.environ.get('AWS_LAMBDA_FUNCTION_NAME'))
    
    database_url = f"postgresql+psycopg2://{settings.db_username}:{settings.db_password}@{settings.db_host}:{settings.db_port}/{settings.db_name}"

    if not database_url:
        raise RuntimeError("DATABASE_URL is not set")

    # Use minimal connection pool for migrations to avoid exhausting DB connections
    engine = create_engine(
        database_url,
        pool_pre_ping=True,
        pool_recycle=300,
        pool_size=1,
        max_overflow=0
    )

    lock_acquired = False
    try:
        with engine.connect() as conn:
            if is_lambda:
                # Try non-blocking lock in Lambda (returns immediately if lock is held)
                lock_acquired = conn.execute(
                    text("SELECT pg_try_advisory_lock(:id)"),
                    {"id": LOCK_ID},
                ).scalar()
                
                if not lock_acquired:
                    logger.info("Migration lock already held by another instance, skipping migrations")
                    return
                logger.info("Migration lock acquired (non-blocking)")
            else:
                # Blocking lock for non-Lambda environments
                logger.info("Acquiring migration lock (ID: %s)...", LOCK_ID)
                conn.execute(
                    text("SELECT pg_advisory_lock(:id)"),
                    {"id": LOCK_ID},
                )
                logger.info("Migration lock acquired")
                lock_acquired = True

            try:
                alembic_cfg = Config("alembic.ini")
                alembic_cfg.attributes["connection"] = conn

                logger.info("Running alembic upgrade head...")
                command.upgrade(alembic_cfg, "head")
                logger.info("Migrations completed successfully")

            except Exception as e:
                logger.error("Migration failed: %s", e, exc_info=True)
                raise

            finally:
                if lock_acquired:
                    logger.info("Releasing migration lock...")
                    conn.execute(
                        text("SELECT pg_advisory_unlock(:id)"),
                        {"id": LOCK_ID},
                    )
                    logger.info("Migration lock released")
                    
    except OperationalError as e:
        # If we can't connect due to connection limit or other DB issues,
        # log a warning but don't fail Lambda startup
        # This allows the Lambda to still serve requests even if migrations can't run
        error_msg = str(e)
        if "remaining connection slots are reserved" in error_msg or "too many connections" in error_msg.lower():
            logger.warning("Database connection limit reached - skipping migrations. Error: %s", error_msg)
            logger.warning("Lambda will continue without running migrations. Consider:")
            logger.warning("  1. Increasing RDS max_connections")
            logger.warning("  2. Running migrations manually: ./scripts/run-migrations-dev.sh")
            logger.warning("  3. Closing idle connections in the database")
        else:
            logger.warning("Database connection error during migrations: %s", error_msg)
            logger.warning("Lambda will continue without running migrations")
    except Exception as e:
        # For other exceptions (non-connection related), still fail to surface real issues
        logger.error("Migration failed with unexpected error: %s", e, exc_info=True)
        # In Lambda, don't fail startup for migration errors - allow app to serve requests
        if is_lambda:
            logger.warning("Lambda will continue without running migrations due to error")
        else:
            raise
