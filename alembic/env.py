from logging.config import fileConfig
from alembic import context
from sqlalchemy import engine_from_config, pool
from src.core.settings.settings import settings
from src.core.db.session import Base
from src.models import models  # noqa


def include_object(object, name, type_, reflected, compare_to):
    """Exclude ALL PostGIS system tables/views + only allow tables from your models."""
    if type_ == "table":
        # Complete list of PostGIS tables that should NEVER be touched by Alembic
        postgis_system_tables = {
            "spatial_ref_sys",
            "geography_columns",
            "geometry_columns",
            "raster_columns",
            "raster_overviews",
            "topology",           # ← Added (commonly missed)
            "layer",              # ← Added (commonly missed)
        }
        if name in postgis_system_tables:
            return False

        # Only migrate tables defined in src.models ===
        return name in target_metadata.tables

    # Allow indexes, constraints, sequences, etc. that belong to your models
    return True


config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False) # Modified line
    # fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_database_url() -> str:

    if settings.db_password:
        return f"postgresql+psycopg2://{settings.db_username}:{settings.db_password}@{settings.db_host}:{settings.db_port}/{settings.db_name}"
    else:
        return f"postgresql+psycopg2://{settings.db_username}@{settings.db_host}:{settings.db_port}/{settings.db_name}"


def run_migrations_offline():
    context.configure(
        url=get_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        include_object=include_object,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    configuration = config.get_section(config.config_ini_section) or {}
    configuration["sqlalchemy.url"] = get_database_url()

    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
