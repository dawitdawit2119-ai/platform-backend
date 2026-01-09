# src/core/db/session.py

from __future__ import annotations
from typing import Generator, Optional
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session, DeclarativeBase

# Global engine and session factory (will be initialized lazily)
_engine = None
_SessionLocal = None
_Base = None

def get_engine():
    """Get or create SQLAlchemy engine."""
    global _engine
    if _engine is None:
        from src.core.settings.settings import settings
        _engine = create_engine(
            f"postgresql+psycopg2://{settings.db_username}:"
            f"{settings.db_password}@{settings.db_host}:"
            f"{settings.db_port}/{settings.db_name}",
            pool_pre_ping=True,
        )
    return _engine

def get_session_factory():
    """Get or create session factory."""
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(
            bind=get_engine(),
            autocommit=False,
            autoflush=False,
            class_=Session,
        )
    return _SessionLocal

def reset_db_connections():
    """Reset database connections (useful for testing)."""
    global _engine, _SessionLocal
    if _engine:
        _engine.dispose()
    _engine = None
    _SessionLocal = None

# Initialize on import
engine = get_engine()
SessionLocal = get_session_factory()

# Base for ALL models
class Base(DeclarativeBase):
    pass

# FastAPI dependency: one DB session per request
def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    # db.info["current_user"] = {"id": 1}

    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

# REGISTER LISTENERS: This attaches them to the Session class globally
from src.services.audit_event import register_audit_listeners
register_audit_listeners()

# Asynchronous Engine and Session
# async_engine = create_async_engine(SQLALCHEMY_DATABASE_URL, echo=True)
# AsyncSessionLocal = sessionmaker(
#     bind=async_engine,
#     class_=AsyncSession,
#     expire_on_commit=False,
# )

# Dependency to get asynchronous DB session
# async def get_async_db():
#     async with AsyncSessionLocal() as db:
#         try:
#             yield db
#         finally:
#             await db.close()

# async_get_db_session =next(get_async_db())

"""
@app.get("/async-customers/")
async def get_customers(db: AsyncSession = Depends(get_async_db)):
    result = await db.execute(select(Customer))
    customers = result.scalars().all()
    return customers

https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html
https://medium.com/@tclaitken/setting-up-a-fastapi-app-with-async-sqlalchemy-2-0-pydantic-v2-e6c540be4308
"""