import logging
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
import os
from src.core.settings.settings import settings
LOCK_ID = 987654  # constant across all instances

def run_migrations():

    if not settings.enable_auto_migration:
        return
    
    database_url = f"postgresql+psycopg2://{settings.db_username}:{settings.db_password}@{settings.db_host}:{settings.db_port}/{settings.db_name}"

    if not database_url:
        raise RuntimeError("DATABASE_URL is not set")

    engine = create_engine(database_url)

    with engine.connect() as conn:
        # Acquire advisory lock (BLOCKING is safer here)
        conn.execute(
            text("SELECT pg_advisory_lock(:id)"),
            {"id": LOCK_ID},
        )

        try:
            alembic_cfg = Config("alembic.ini")
            # alembic_cfg.attributes["configure_logger"] = False
            alembic_cfg.attributes["connection"] = conn

            #If this fails, exception is raised → app startup fails
            command.upgrade(alembic_cfg, "head")

        except Exception:
            # DO NOT swallow the exception
            raise

        finally:
            conn.execute(
                text("SELECT pg_advisory_unlock(:id)"),
                {"id": LOCK_ID},
            )
