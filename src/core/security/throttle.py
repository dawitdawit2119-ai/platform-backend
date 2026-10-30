"""DB-backed login/reset throttling (no Redis available).

- AuthAttempt rows give sliding-window counters per IP / per identifier.
- LoginThrottle rows give a per-account failure counter with a temporary lockout.

All helpers here only flush; callers commit (and must commit before raising, because
get_db rolls back on exceptions).
"""
import math
import secrets
from datetime import UTC, datetime, timedelta
from typing import Optional

from fastapi import HTTPException, Request, status
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from src.core.settings.auth_settings import auth_settings
from src.models.models import AuthAttempt, LoginThrottle

ACTION_LOGIN = "login"
ACTION_RESET_REQUEST = "password_reset_request"
ACTION_RESET_CONFIRM = "password_reset_confirm"

_ATTEMPT_RETENTION = timedelta(days=1)


def get_client_ip(request: Request) -> Optional[str]:
    """Client IP. Behind ALB + Mangum, request.client.host is the whole X-Forwarded-For
    value ("spoofable, ..., real"); the right-most entry is the one the ALB appended."""
    host = request.client.host if request.client else None
    if not host:
        return None
    parts = [p.strip() for p in host.split(",") if p.strip()]
    return parts[-1][:64] if parts else None


def normalize_identifier(value: str) -> str:
    return value.strip().lower()[:255]


def too_many_requests(retry_after_seconds: int, detail: str = "Too many attempts. Please try again later.") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=detail,
        headers={"Retry-After": str(max(1, int(retry_after_seconds)))},
    )


# ---------------------------------------------------------------- sliding window

def record_attempt(db: Session, *, action: str, ip: Optional[str], identifier: Optional[str], success: bool) -> None:
    db.add(AuthAttempt(action=action, ip=ip, identifier=identifier, success=success))
    db.flush()
    # Opportunistic cleanup so the table stays small without a cron job.
    if secrets.randbelow(50) == 0:
        db.execute(delete(AuthAttempt).where(AuthAttempt.created_at < datetime.now(UTC) - _ATTEMPT_RETENTION))


def count_attempts(
    db: Session,
    *,
    action: str,
    window: timedelta,
    ip: Optional[str] = None,
    identifier: Optional[str] = None,
    success: Optional[bool] = None,
) -> int:
    stmt = select(func.count(AuthAttempt.id)).where(
        AuthAttempt.action == action,
        AuthAttempt.created_at >= datetime.now(UTC) - window,
    )
    if ip is not None:
        stmt = stmt.where(AuthAttempt.ip == ip)
    if identifier is not None:
        stmt = stmt.where(AuthAttempt.identifier == identifier)
    if success is not None:
        stmt = stmt.where(AuthAttempt.success.is_(success))
    return int(db.scalar(stmt) or 0)


def enforce_ip_failure_limit(db: Session, *, action: str, ip: Optional[str], limit: int, window_minutes: int) -> None:
    """Raise 429 if this IP already has `limit` failed `action` attempts inside the window."""
    if not ip or limit <= 0:
        return
    window = timedelta(minutes=window_minutes)
    if count_attempts(db, action=action, window=window, ip=ip, success=False) >= limit:
        raise too_many_requests(window.total_seconds())


# ---------------------------------------------------------------- account lockout

def _get_throttle_for_update(db: Session, email: str) -> LoginThrottle:
    db.execute(
        pg_insert(LoginThrottle.__table__)
        .values(email=email, failed_count=0, deleted=False)
        .on_conflict_do_nothing(index_elements=["email"])
    )
    return db.execute(
        select(LoginThrottle).where(LoginThrottle.email == email).with_for_update()
    ).scalar_one()


def check_account_lockout(db: Session, email: str) -> None:
    """Raise 429 while the account (email) is locked. Does not create rows."""
    row = db.execute(select(LoginThrottle).where(LoginThrottle.email == email)).scalar_one_or_none()
    if row and row.locked_until:
        remaining = (row.locked_until - datetime.now(UTC)).total_seconds()
        if remaining > 0:
            raise too_many_requests(
                math.ceil(remaining),
                detail="Too many failed login attempts. Please try again later.",
            )


def register_login_failure(db: Session, email: str) -> None:
    now = datetime.now(UTC)
    window = timedelta(minutes=auth_settings.login_lockout_minutes)
    row = _get_throttle_for_update(db, email)
    if row.last_failed_at is None or now - row.last_failed_at > window:
        row.failed_count = 0  # old failures have decayed
    row.failed_count += 1
    row.last_failed_at = now
    if row.failed_count >= auth_settings.login_max_failed_attempts:
        row.locked_until = now + window
        row.failed_count = 0
    db.flush()


def clear_login_failures(db: Session, email: str) -> None:
    row = db.execute(select(LoginThrottle).where(LoginThrottle.email == email)).scalar_one_or_none()
    if row and (row.failed_count or row.locked_until):
        row.failed_count = 0
        row.locked_until = None
        db.flush()
