"""Server-side refresh tokens: issue, rotate (with reuse detection) and revoke.

Helpers only flush; the caller commits.
"""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Optional

from fastapi import HTTPException, status
from jose import JWTError
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from src.core.app_logging import logger
from src.core.security.jwt import (
    TOKEN_TYPE_REFRESH,
    create_access_token,
    create_refresh_token,
    decode_token,
    new_jti,
    refresh_token_expire_seconds,
)
from src.core.settings.auth_settings import auth_settings
from src.domain.enums.user import UserStatusEnum
from src.models.models import RefreshToken, User


@dataclass
class IssuedTokens:
    access_token: str
    refresh_token: Optional[str]  # None when a concurrent refresh already rotated the token (grace window)


def _invalid(detail: str = "Invalid refresh token") -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)


def _truncate(value: Optional[str], length: int) -> Optional[str]:
    return value[:length] if value else None


def issue_refresh_token(
    db: Session,
    user: User,
    *,
    family_id: Optional[str] = None,
    user_agent: Optional[str] = None,
    ip: Optional[str] = None,
) -> tuple[str, RefreshToken]:
    jti = new_jti()
    family_id = family_id or new_jti()
    token = create_refresh_token(
        subject=str(user.id),
        jti=jti,
        family_id=family_id,
        organization_id=user.organization_id,
    )
    row = RefreshToken(
        jti=jti,
        user_id=user.id,
        family_id=family_id,
        expires_at=datetime.now(UTC) + timedelta(seconds=refresh_token_expire_seconds()),
        user_agent=_truncate(user_agent, 512),
        ip=_truncate(ip, 64),
    )
    db.add(row)
    db.flush()
    return token, row


def issue_tokens(db: Session, user: User, *, user_agent: Optional[str], ip: Optional[str]) -> IssuedTokens:
    """New login: access token + refresh token in a brand-new family."""
    refresh, _ = issue_refresh_token(db, user, user_agent=user_agent, ip=ip)
    return IssuedTokens(access_token=_access_for(user), refresh_token=refresh)


def _access_for(user: User) -> str:
    return create_access_token(
        subject=str(user.id),
        role=user.user_type.value,
        organization_id=user.organization_id,
    )


def revoke_family(db: Session, family_id: str, reason: str) -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC), revoked_reason=reason)
    )


def revoke_all_for_user(db: Session, user_id: int, reason: str) -> None:
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC), revoked_reason=reason)
    )


def decode_refresh_token(token: str) -> dict:
    try:
        payload = decode_token(token)
    except (JWTError, Exception):
        raise _invalid()
    if payload.get("type") != TOKEN_TYPE_REFRESH or not payload.get("jti") or not payload.get("sub"):
        raise _invalid()
    return payload


def revoke_by_token(db: Session, token: Optional[str], reason: str = "logout") -> Optional[RefreshToken]:
    """Best-effort revoke of the refresh token's family (one device/session). Returns the row if found."""
    if not token:
        return None
    try:
        payload = decode_refresh_token(token)
    except HTTPException:
        return None
    row = db.execute(select(RefreshToken).where(RefreshToken.jti == payload["jti"])).scalar_one_or_none()
    if row:
        revoke_family(db, row.family_id, reason)
    return row


def rotate(db: Session, token: str, *, user_agent: Optional[str], ip: Optional[str]) -> tuple[User, IssuedTokens]:
    """Validate a refresh token and rotate it. Raises 401 on any problem.
    Commits on reuse detection so the family revocation survives the 401."""
    payload = decode_refresh_token(token)

    row = db.execute(
        select(RefreshToken).where(RefreshToken.jti == payload["jti"]).with_for_update()
    ).scalar_one_or_none()
    if row is None:
        # Signed by us but not tracked: issued before server-side tracking existed. Not accepted.
        raise _invalid("Please sign in again")

    try:
        user_id = int(payload["sub"])
    except (TypeError, ValueError):
        raise _invalid()
    if row.user_id != user_id:
        raise _invalid()

    now = datetime.now(UTC)

    if row.revoked_at is not None:
        within_grace = (
            row.revoked_reason == "rotated"
            and row.replaced_by is not None
            and (now - row.revoked_at).total_seconds() <= auth_settings.refresh_reuse_grace_seconds
        )
        if within_grace:
            successor = db.execute(
                select(RefreshToken).where(RefreshToken.jti == row.replaced_by)
            ).scalar_one_or_none()
            if successor is not None and successor.revoked_at is None:
                # Benign race (two tabs refreshing at once): give an access token, keep the
                # successor cookie the other response already set.
                user = _load_active_user(db, user_id, payload)
                return user, IssuedTokens(access_token=_access_for(user), refresh_token=None)
        if row.revoked_reason == "rotated":
            logger.warning(
                "Refresh token reuse detected; revoking family",
                extra={"user_id": row.user_id, "family_id": row.family_id},
            )
            revoke_family(db, row.family_id, "reuse_detected")
            db.commit()
        raise _invalid("Please sign in again")

    if row.expires_at <= now:
        raise _invalid("Please sign in again")

    user = _load_active_user(db, user_id, payload)

    new_token, new_row = issue_refresh_token(
        db, user, family_id=row.family_id, user_agent=user_agent, ip=ip
    )
    row.revoked_at = now
    row.revoked_reason = "rotated"
    row.replaced_by = new_row.jti
    db.flush()
    return user, IssuedTokens(access_token=_access_for(user), refresh_token=new_token)


def _load_active_user(db: Session, user_id: int, payload: dict) -> User:
    user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
    if user is None or user.deleted or user.status != UserStatusEnum.ACTIVE:
        raise _invalid("Please sign in again")
    # Password change/reset (or any user update) bumps updated_at and kills older tokens.
    if int(payload.get("iat", 0)) < int(user.updated_at.timestamp()):
        raise _invalid("Please sign in again")
    return user
