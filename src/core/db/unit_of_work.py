"""
Unit of work for multi-step writes that span several repositories.

Repositories commit after every create/update unless `_in_transaction` is True.
`unit_of_work` flips that flag on every repository passed in, commits once when the
block finishes, rolls back on any exception, and restores the previous flags.

Usage (works in sync and async endpoints, since it does no awaiting itself):

    with unit_of_work(ship_repo, container_repo):
        container_repo.update(...)
        ship_repo.update(...)
    # committed here; publish side effects (SQS emails) only after this point
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from src.core.exception.database_exceptions import map_sqlalchemy_exception


@contextmanager
def unit_of_work(*repos) -> Iterator[Session]:
    repos = [r for r in repos if r is not None]
    if not repos:
        raise RuntimeError("unit_of_work requires at least one repository")

    db: Session = repos[0].db
    for r in repos:
        if r.db is not db:
            raise RuntimeError("All repositories in a unit_of_work must share the same DB session")

    old_flags = [(r, getattr(r, "_in_transaction", False)) for r in repos]
    # If an outer unit of work is already active, let it own the commit
    outer = any(flag for _, flag in old_flags)
    for r in repos:
        r._in_transaction = True

    try:
        yield db
        if not outer:
            db.commit()
    except Exception as exc:
        if not outer:
            db.rollback()
        if isinstance(exc, SQLAlchemyError):
            raise map_sqlalchemy_exception(exc) from exc
        raise
    finally:
        for r, old in old_flags:
            r._in_transaction = old
