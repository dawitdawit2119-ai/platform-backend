"""
Driver app authentication: phone + SMS code login, driver access tokens, rotating refresh
tokens (with reuse detection) and the `get_current_driver` dependency.

Drivers are rows in `driver` (owned by a transporter organization), not users:
- access token:  JWT {"type": "driver_access", "sub": "driver:<id>", "driver_id", "organization_id"}
  get_current_user only accepts type == "access", so these never authenticate user endpoints;
  get_current_driver only accepts type == "driver_access", so user tokens never reach driver endpoints.
- refresh token: JWT {"type": "driver_refresh", "jti", "fam"} tracked in driver_refresh_token.

Helpers only flush unless documented; the caller commits (and must commit before raising,
because get_db rolls back on exceptions).
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import jwt
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from src.core.app_logging import logger
from src.core.db.session import get_db
from src.core.security.jwt import new_jti
from src.core.security.throttle import (
    count_attempts,
    enforce_ip_failure_limit,
    record_attempt,
    too_many_requests,
)
from src.core.settings.driver_app_settings import driver_app_settings as cfg
from src.core.settings.settings import settings
from src.domain.enums.driver import DriverStatusEnum
from src.domain.enums.organization import OrganizationTypeEnum
from src.models.driver_app import DriverAppAccount, DriverLoginChallenge, DriverRefreshToken
from src.models.models import Driver, Organization
from src.notifications.contact import normalize_phone
from src.services.notifications import build_notification_message

TOKEN_TYPE_DRIVER_ACCESS = "driver_access"
TOKEN_TYPE_DRIVER_REFRESH = "driver_refresh"

ACTION_DRIVER_LOGIN_REQUEST = "driver_login_request"
ACTION_DRIVER_LOGIN_VERIFY = "driver_login_verify"
ACTION_DRIVER_APP_INVITE = "driver_app_invite"

EVENT_DRIVER_LOGIN_CODE = "driver_login_code"
EVENT_DRIVER_APP_INVITE = "driver_app_invite"

INVALID_CODE = "Invalid or expired code"
REQUEST_CODE_MESSAGE = "If this phone number belongs to an active driver, a login code has been sent by SMS."

_bearer = HTTPBearer(auto_error=False)


def _now() -> datetime:
    return datetime.now(UTC)


def _truncate(value: Optional[str], length: int) -> Optional[str]:
    return value[:length] if value else None


# --------------------------------------------------------------------------- phone / code helpers

def _hmac(message: str) -> str:
    return hmac.new(cfg.effective_code_pepper.encode(), message.encode(), hashlib.sha256).hexdigest()


def phone_key(e164: str) -> str:
    """Stable keyed hash of a phone number, used for throttling / challenge lookup (never the raw number)."""
    return _hmac(f"driver-phone:{e164}")


def phone_variants(e164: str) -> List[str]:
    """Formats a driver's phone may be stored in (driver.phone_number is free text)."""
    variants = {e164, e164.lstrip("+")}
    if e164.startswith("+251") and len(e164) == 13:
        local = e164[4:]                  # 9XXXXXXXX
        variants.update({local, "0" + local, "251" + local, "00251" + local})
    return sorted(variants)


def generate_login_code() -> str:
    length = min(max(int(cfg.login_code_length), 6), 8)
    return f"{secrets.randbelow(10 ** length):0{length}d}"


def hash_login_code(driver_id: int, code: str) -> str:
    return _hmac(f"driver-code:{driver_id}:{code.strip()}")


def verify_login_code(driver_id: int, code: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_login_code(driver_id, code), stored_hash or "")


def driver_display_name(driver: Driver) -> str:
    return " ".join(p for p in (driver.first_name, driver.last_name) if p).strip() or f"Driver #{driver.id}"


# --------------------------------------------------------------------------- driver lookup

def driver_can_sign_in(db: Session, driver: Optional[Driver]) -> bool:
    if driver is None or driver.deleted or driver.status != DriverStatusEnum.ACTIVE:
        return False
    org = db.get(Organization, driver.organization_id)
    return bool(org) and not org.deleted and org.type == OrganizationTypeEnum.TRANSPORTER


def find_driver_by_phone(db: Session, e164: str) -> Optional[Driver]:
    return db.scalars(
        select(Driver)
        .where(Driver.phone_number.in_(phone_variants(e164)), Driver.deleted.is_(False))
        .order_by(Driver.id)
        .limit(1)
    ).first()


def get_or_create_account(db: Session, driver_id: int) -> DriverAppAccount:
    account = db.scalars(
        select(DriverAppAccount).where(DriverAppAccount.driver_id == driver_id)
    ).first()
    if account is None:
        account = DriverAppAccount(driver_id=driver_id)
        db.add(account)
        db.flush()
    return account


# --------------------------------------------------------------------------- login: request code

def request_login_code(db: Session, phone: str, ip: Optional[str]) -> Optional[Dict[str, Any]]:
    """
    Throttle, then (only for an active driver of an existing transporter) create a login challenge.
    Returns the SQS notification body to publish AFTER the caller commits, or None.
    Raises 429 (after committing the attempt) when a limit is hit; otherwise the caller always
    returns the same response, so it does not reveal which numbers are drivers.
    """
    e164 = normalize_phone(phone)
    key = phone_key(e164) if e164 else phone_key(f"invalid:{phone.strip()[:40]}")
    hour = timedelta(hours=1)

    if ip and count_attempts(db, action=ACTION_DRIVER_LOGIN_REQUEST, window=hour, ip=ip) \
            >= cfg.login_request_max_per_ip_per_hour:
        raise too_many_requests(hour.total_seconds())
    if count_attempts(db, action=ACTION_DRIVER_LOGIN_REQUEST, window=hour, identifier=key) \
            >= cfg.login_request_max_per_phone_per_hour:
        raise too_many_requests(hour.total_seconds())

    record_attempt(db, action=ACTION_DRIVER_LOGIN_REQUEST, ip=ip, identifier=key, success=True)
    if not e164:
        return None

    driver = find_driver_by_phone(db, e164)
    if not driver_can_sign_in(db, driver):
        return None

    now = _now()
    # Only the newest code is valid
    db.execute(
        update(DriverLoginChallenge)
        .where(DriverLoginChallenge.driver_id == driver.id,
               DriverLoginChallenge.consumed_at.is_(None),
               DriverLoginChallenge.invalidated_reason.is_(None))
        .values(invalidated_reason="superseded")
    )
    code = generate_login_code()
    challenge = DriverLoginChallenge(
        driver_id=driver.id,
        phone_hash=key,
        code_hash=hash_login_code(driver.id, code),
        expires_at=now + timedelta(minutes=cfg.login_code_ttl_minutes),
        attempt_count=0,
        ip=_truncate(ip, 64),
    )
    db.add(challenge)
    db.flush()
    logger.info("driver_app: login code issued", extra={"driver_id": driver.id, "challenge_id": challenge.id})

    return build_notification_message(
        EVENT_DRIVER_LOGIN_CODE,
        # The number the driver typed (it matched driver.phone_number); bypasses the driver's
        # contact preference so an SMS opt-out / preferred phone cannot block sign-in.
        recipients=[{"phone": e164}],
        context={
            "code": code,
            "validity_minutes": cfg.login_code_ttl_minutes,
            "driver_name": driver_display_name(driver),
            "dedupe_key": f"driver_login_code:{challenge.id}",
        },
        channels=["sms"],
    )


# --------------------------------------------------------------------------- tokens

@dataclass
class DriverTokens:
    access_token: str
    refresh_token: Optional[str]   # None when a concurrent refresh already rotated the token (grace window)
    expires_in: int


def access_expire_seconds() -> int:
    return int(cfg.access_token_expire_minutes) * 60


def _refresh_expire_seconds() -> int:
    return int(cfg.refresh_token_expire_days) * 24 * 60 * 60


def _encode(payload: Dict[str, Any], seconds: int) -> str:
    now = _now()
    payload.update({"iat": int(now.timestamp()), "exp": int((now + timedelta(seconds=seconds)).timestamp())})
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def _decode(token: str) -> Dict[str, Any]:
    return jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])


def create_driver_access_token(driver: Driver) -> str:
    return _encode({
        "sub": f"driver:{driver.id}",      # deliberately non-numeric: never parses as a user id
        "type": TOKEN_TYPE_DRIVER_ACCESS,
        "driver_id": driver.id,
        "organization_id": driver.organization_id,
        "jti": new_jti(),
    }, access_expire_seconds())


def _issue_refresh(db: Session, driver: Driver, *, family_id: Optional[str], user_agent, ip) -> tuple[str, DriverRefreshToken]:
    jti = new_jti()
    family_id = family_id or new_jti()
    token = _encode({
        "sub": f"driver:{driver.id}",
        "type": TOKEN_TYPE_DRIVER_REFRESH,
        "driver_id": driver.id,
        "jti": jti,
        "fam": family_id,
    }, _refresh_expire_seconds())
    row = DriverRefreshToken(
        jti=jti,
        driver_id=driver.id,
        family_id=family_id,
        expires_at=_now() + timedelta(seconds=_refresh_expire_seconds()),
        user_agent=_truncate(user_agent, 512),
        ip=_truncate(ip, 64),
    )
    db.add(row)
    db.flush()
    return token, row


def issue_driver_tokens(db: Session, driver: Driver, *, user_agent: Optional[str], ip: Optional[str]) -> DriverTokens:
    refresh, _ = _issue_refresh(db, driver, family_id=None, user_agent=user_agent, ip=ip)
    return DriverTokens(create_driver_access_token(driver), refresh, access_expire_seconds())


def _invalid(detail: str = "Invalid refresh token") -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail)


def _decode_refresh(token: str) -> Dict[str, Any]:
    try:
        payload = _decode(token)
    except Exception:
        raise _invalid()
    if payload.get("type") != TOKEN_TYPE_DRIVER_REFRESH or not payload.get("jti") or payload.get("driver_id") is None:
        raise _invalid()
    return payload


def revoke_family(db: Session, family_id: str, reason: str) -> None:
    db.execute(
        update(DriverRefreshToken)
        .where(DriverRefreshToken.family_id == family_id, DriverRefreshToken.revoked_at.is_(None))
        .values(revoked_at=_now(), revoked_reason=reason)
    )


def revoke_all_for_driver(db: Session, driver_id: int, reason: str) -> int:
    """Sign the driver out everywhere: revoke every refresh token and reject older access tokens."""
    result = db.execute(
        update(DriverRefreshToken)
        .where(DriverRefreshToken.driver_id == driver_id, DriverRefreshToken.revoked_at.is_(None))
        .values(revoked_at=_now(), revoked_reason=reason)
    )
    account = get_or_create_account(db, driver_id)
    account.tokens_valid_after = _now()
    db.flush()
    return int(result.rowcount or 0)


def revoke_by_token(db: Session, token: Optional[str], reason: str = "logout") -> Optional[DriverRefreshToken]:
    if not token:
        return None
    try:
        payload = _decode_refresh(token)
    except HTTPException:
        return None
    row = db.scalars(select(DriverRefreshToken).where(DriverRefreshToken.jti == payload["jti"])).first()
    if row:
        revoke_family(db, row.family_id, reason)
    return row


def _load_active_driver(db: Session, driver_id: int, iat: int) -> Driver:
    driver = db.get(Driver, driver_id)
    if not driver_can_sign_in(db, driver):
        raise _invalid("Please sign in again")
    account = db.scalars(select(DriverAppAccount).where(DriverAppAccount.driver_id == driver_id)).first()
    if account and account.tokens_valid_after and iat < int(account.tokens_valid_after.timestamp()):
        raise _invalid("Please sign in again")
    return driver


def rotate_refresh_token(db: Session, token: str, *, user_agent: Optional[str], ip: Optional[str]) -> tuple[Driver, DriverTokens]:
    """Validate and rotate a driver refresh token. Raises 401 on any problem.
    Commits on reuse detection so the family revocation survives the 401."""
    payload = _decode_refresh(token)
    row = db.execute(
        select(DriverRefreshToken).where(DriverRefreshToken.jti == payload["jti"]).with_for_update()
    ).scalar_one_or_none()
    if row is None:
        raise _invalid("Please sign in again")
    try:
        driver_id = int(payload["driver_id"])
    except (TypeError, ValueError):
        raise _invalid()
    if row.driver_id != driver_id:
        raise _invalid()

    now = _now()
    iat = int(payload.get("iat", 0))
    if row.revoked_at is not None:
        within_grace = (
            row.revoked_reason == "rotated"
            and row.replaced_by is not None
            and (now - row.revoked_at).total_seconds() <= cfg.refresh_reuse_grace_seconds
        )
        if within_grace:
            successor = db.scalars(
                select(DriverRefreshToken).where(DriverRefreshToken.jti == row.replaced_by)
            ).first()
            if successor is not None and successor.revoked_at is None:
                driver = _load_active_driver(db, driver_id, iat)
                return driver, DriverTokens(create_driver_access_token(driver), None, access_expire_seconds())
        if row.revoked_reason == "rotated":
            logger.warning("Driver refresh token reuse detected; revoking family",
                           extra={"driver_id": row.driver_id, "family_id": row.family_id})
            revoke_family(db, row.family_id, "reuse_detected")
            db.commit()
        raise _invalid("Please sign in again")

    if row.expires_at <= now:
        raise _invalid("Please sign in again")

    driver = _load_active_driver(db, driver_id, iat)
    new_token, new_row = _issue_refresh(db, driver, family_id=row.family_id, user_agent=user_agent, ip=ip)
    row.revoked_at = now
    row.revoked_reason = "rotated"
    row.replaced_by = new_row.jti
    db.flush()
    return driver, DriverTokens(create_driver_access_token(driver), new_token, access_expire_seconds())


# --------------------------------------------------------------------------- login: verify code

def verify_login(db: Session, phone: str, code: str, *, ip: Optional[str], user_agent: Optional[str]) -> tuple[Driver, DriverTokens]:
    """Check the SMS code and issue tokens. Same 400 for unknown phone, wrong / expired / used code."""
    enforce_ip_failure_limit(
        db, action=ACTION_DRIVER_LOGIN_VERIFY, ip=ip,
        limit=cfg.login_verify_ip_max_failed_attempts, window_minutes=cfg.login_verify_ip_window_minutes,
    )
    e164 = normalize_phone(phone)
    key = phone_key(e164) if e164 else phone_key(f"invalid:{phone.strip()[:40]}")
    if count_attempts(db, action=ACTION_DRIVER_LOGIN_VERIFY, window=timedelta(hours=1),
                      identifier=key, success=False) >= cfg.login_verify_phone_max_failed_per_hour:
        raise too_many_requests(3600)

    def fail() -> HTTPException:
        record_attempt(db, action=ACTION_DRIVER_LOGIN_VERIFY, ip=ip, identifier=key, success=False)
        db.commit()
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_CODE)

    if not e164 or not code or not code.strip().isdigit():
        raise fail()

    now = _now()
    challenge = db.execute(
        select(DriverLoginChallenge)
        .where(DriverLoginChallenge.phone_hash == key,
               DriverLoginChallenge.consumed_at.is_(None),
               DriverLoginChallenge.invalidated_reason.is_(None),
               DriverLoginChallenge.deleted.is_(False))
        .order_by(DriverLoginChallenge.created_at.desc(), DriverLoginChallenge.id.desc())
        .limit(1)
        .with_for_update()
    ).scalar_one_or_none()
    if challenge is None or challenge.expires_at <= now:
        raise fail()

    challenge.attempt_count = (challenge.attempt_count or 0) + 1
    if not verify_login_code(challenge.driver_id, code, challenge.code_hash):
        if challenge.attempt_count >= cfg.login_code_max_attempts:
            challenge.invalidated_reason = "too_many_attempts"
        raise fail()

    challenge.consumed_at = now
    driver = db.get(Driver, challenge.driver_id)
    if not driver_can_sign_in(db, driver):
        raise fail()

    account = get_or_create_account(db, driver.id)
    account.last_login_at = now
    record_attempt(db, action=ACTION_DRIVER_LOGIN_VERIFY, ip=ip, identifier=key, success=True)
    tokens = issue_driver_tokens(db, driver, user_agent=user_agent, ip=ip)
    logger.info("driver_app: driver signed in", extra={"driver_id": driver.id})
    return driver, tokens


# --------------------------------------------------------------------------- current driver dependency

@dataclass
class CurrentDriver:
    driver: Driver
    driver_id: int
    organization_id: int
    claims: Dict[str, Any]


def _unauthorized(detail: str = "Authentication failed. The access token is invalid or has expired.") -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail,
                         headers={"WWW-Authenticate": "Bearer"})


def get_current_driver(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
    db: Session = Depends(get_db),
) -> CurrentDriver:
    """Authenticate a driver app request. Only `driver_access` bearer tokens are accepted."""
    if not credentials or not credentials.credentials:
        raise _unauthorized("Authentication failed. No access token provided.")
    try:
        payload = _decode(credentials.credentials)
    except Exception:
        raise _unauthorized()
    if payload.get("type") != TOKEN_TYPE_DRIVER_ACCESS:
        raise _unauthorized()
    try:
        driver_id = int(payload.get("driver_id"))
        organization_id = int(payload.get("organization_id"))
        iat = int(payload.get("iat"))
    except (TypeError, ValueError):
        raise _unauthorized()

    driver = db.get(Driver, driver_id)
    if not driver_can_sign_in(db, driver) or driver.organization_id != organization_id:
        raise _unauthorized("Please sign in again")
    account = db.scalars(select(DriverAppAccount).where(DriverAppAccount.driver_id == driver_id)).first()
    if account and account.tokens_valid_after and iat < int(account.tokens_valid_after.timestamp()):
        raise _unauthorized("Please sign in again")

    # No user behind driver requests; audit_log rows get user_id NULL (driver_action_log records the driver)
    db.info["current_user_id"] = None
    db.info["organization_id"] = organization_id
    return CurrentDriver(driver=driver, driver_id=driver_id, organization_id=organization_id, claims=payload)


# --------------------------------------------------------------------------- transporter: invite

def build_invite_message(db: Session, driver: Driver, *, invited_by_user_id: Optional[int]) -> Dict[str, Any]:
    """Throttle + record the invite; returns the SQS body to publish after the caller commits."""
    ident = f"driver:{driver.id}"
    if count_attempts(db, action=ACTION_DRIVER_APP_INVITE, window=timedelta(days=1), identifier=ident) \
            >= cfg.invite_max_per_driver_per_day:
        raise too_many_requests(24 * 3600, detail="This driver was already invited several times today.")
    record_attempt(db, action=ACTION_DRIVER_APP_INVITE, ip=None, identifier=ident, success=True)

    now = _now()
    account = get_or_create_account(db, driver.id)
    account.invited_at = now
    account.invited_by_user_id = invited_by_user_id
    org = db.get(Organization, driver.organization_id)
    return build_notification_message(
        EVENT_DRIVER_APP_INVITE,
        recipients=[{"driver_id": driver.id}],
        context={
            "driver_name": driver_display_name(driver),
            "transporter_name": org.name if org else None,
            "app_url": cfg.app_download_url,
            "dedupe_key": f"driver_app_invite:{driver.id}:{int(now.timestamp())}",
        },
        channels=["sms"],
    )
