"""
Phone verification by OTP for phones entered in contact preferences.

- A changed preference phone is marked unverified (unless it equals the account phone, which
  predates verification). SMS keeps going to the account phone until the new one is verified
  (see SqlContactDirectory._apply_pref).
- Codes: 6 digits from `secrets`, stored only as HMAC-SHA256(secret, "pref_id:phone:code"),
  10-minute TTL, 5 wrong attempts then locked, resend cooldown + hourly cap.
- The code SMS is sent directly through the SMS provider (not the notification queue: the
  recipient phone is by definition unverified, and the user is waiting for it). The code is
  never logged, returned or stored in clear.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

from fastapi import status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from src.core.exceptions import CustomHTTPException
from src.domain.enums.engagement import PhoneVerificationStatusEnum as PV
from src.notifications.contact import mask_phone, normalize_phone

CODE_LENGTH = 6


def _cfg():
    from src.core.settings.notification_settings import notification_settings

    return notification_settings


def _log():
    from src.core.app_logging import logger

    return logger


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def generate_code() -> str:
    return f"{secrets.randbelow(10 ** CODE_LENGTH):0{CODE_LENGTH}d}"


def hash_code(pref_id: int, phone: str, code: str, secret: Optional[str] = None) -> str:
    key = (secret if secret is not None else _cfg().effective_phone_otp_secret()).encode()
    return hmac.new(key, f"{pref_id}:{phone}:{code.strip()}".encode(), hashlib.sha256).hexdigest()


def mark_phone_changed(pref, new_phone: Optional[str], account_phone: Optional[str] = None) -> bool:
    """
    Update verification flags after `pref.phone` changed. Returns True when a code must be sent.
    Clearing the phone, or setting it to the account phone, needs no verification.
    """
    new_n = normalize_phone(new_phone) if new_phone else None
    if new_n is None or new_n == normalize_phone(account_phone):
        pref.phone_verified = True
        pref.phone_verified_at = _now() if new_n else None
        return False
    pref.phone_verified = False
    pref.phone_verified_at = None
    return True


def _latest(db: Session, pref_id: int, exclude_expired: bool = False):
    from src.models.outbox import PhoneVerification

    stmt = select(PhoneVerification).where(
        PhoneVerification.contact_preference_id == pref_id, PhoneVerification.deleted.is_(False))
    if exclude_expired:
        stmt = stmt.where(PhoneVerification.status != PV.EXPIRED)
    return db.scalars(
        stmt
        .order_by(PhoneVerification.id.desc())
        .limit(1)
        .with_for_update()
    ).first()


def create_code(db: Session, pref, requested_by_user_id: Optional[int]) -> Tuple[str, datetime]:
    """
    Rate-limit, expire older codes and store a new one (HMAC only). Commits.
    Returns (code, expires_at); the caller sends it.
    """
    from src.models.outbox import PhoneVerification

    cfg = _cfg()
    phone = normalize_phone(pref.phone) if pref.phone else None
    if not phone:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "No phone number to verify",
                                  code="PHONE_NOT_SET")
    if pref.phone_verified:
        raise CustomHTTPException(status.HTTP_409_CONFLICT, "Phone number is already verified",
                                  code="PHONE_ALREADY_VERIFIED")
    now = _now()
    # Cooldown counts from the last code that was actually delivered (voided sends don't block a retry)
    last = _latest(db, pref.id, exclude_expired=True)
    if last is not None and _aware(last.created_at) > now - timedelta(seconds=cfg.phone_otp_resend_cooldown_seconds):
        wait = int(cfg.phone_otp_resend_cooldown_seconds - (now - _aware(last.created_at)).total_seconds()) + 1
        db.rollback()
        raise CustomHTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                                  f"Please wait {max(wait, 1)} seconds before requesting a new code.",
                                  code="OTP_RESEND_TOO_SOON")
    sent_last_hour = db.scalar(select(func.count(PhoneVerification.id)).where(
        PhoneVerification.contact_preference_id == pref.id,
        PhoneVerification.created_at >= now - timedelta(hours=1),
    )) or 0
    if sent_last_hour >= cfg.phone_otp_max_sends_per_hour:
        db.rollback()
        raise CustomHTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                                  "Too many codes requested. Please try again later.",
                                  code="OTP_TOO_MANY_REQUESTS")

    db.execute(update(PhoneVerification)
               .where(PhoneVerification.contact_preference_id == pref.id, PhoneVerification.status == PV.PENDING)
               .values(status=PV.EXPIRED))
    code = generate_code()
    expires_at = now + timedelta(minutes=cfg.phone_otp_ttl_minutes)
    db.add(PhoneVerification(
        contact_preference_id=pref.id, phone=phone, code_hash=hash_code(pref.id, phone, code),
        status=PV.PENDING, attempts=0, expires_at=expires_at, requested_by_user_id=requested_by_user_id,
    ))
    db.commit()
    return code, expires_at


async def send_code_sms(phone: str, code: str, language: str = "en", provider=None) -> bool:
    from src.notifications.providers import OutgoingMessage, get_provider
    from src.notifications.templates import bot_text

    text = bot_text("phone_otp", language, code=code, minutes=_cfg().phone_otp_ttl_minutes)
    try:
        result = await (provider or get_provider("sms")).send(phone, OutgoingMessage(text=text, sensitive=True))
    except Exception as exc:
        _log().warning(f"phone OTP to {mask_phone(phone)} failed: {type(exc).__name__}")
        return False
    if not result.ok:
        _log().warning(f"phone OTP to {mask_phone(phone)} failed ({result.provider})")
    return bool(result.ok)


async def request_verification(db: Session, pref, requested_by_user_id: Optional[int], provider=None) -> datetime:
    """Create + send a code for `pref.phone`. Raises CustomHTTPException. Returns expires_at."""
    from src.models.outbox import PhoneVerification

    language = getattr(pref.language, "value", pref.language) or "en"
    pref_id = pref.id
    code, expires_at = create_code(db, pref, requested_by_user_id)
    phone = normalize_phone(pref.phone)
    if not await send_code_sms(phone, code, language, provider):
        # The code never arrived: void it (it still counts toward the hourly cap)
        db.execute(update(PhoneVerification)
                   .where(PhoneVerification.contact_preference_id == pref_id, PhoneVerification.status == PV.PENDING)
                   .values(status=PV.EXPIRED))
        db.commit()
        raise CustomHTTPException(status.HTTP_502_BAD_GATEWAY, "Could not send the verification SMS",
                                  code="OTP_SEND_FAILED")
    return expires_at


def confirm_verification(db: Session, pref, code: str) -> None:
    """Check `code` against the latest pending code. Marks the phone verified. Commits. Raises on failure."""
    cfg = _cfg()
    now = _now()
    row = _latest(db, pref.id)
    phone = normalize_phone(pref.phone) if pref.phone else None
    if pref.phone_verified and phone:
        db.rollback()
        raise CustomHTTPException(status.HTTP_409_CONFLICT, "Phone number is already verified",
                                  code="PHONE_ALREADY_VERIFIED")
    if row is None or row.status != PV.PENDING:
        db.rollback()
        if row is not None and row.status == PV.LOCKED:
            raise CustomHTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                                      "Too many wrong codes. Request a new code.", code="OTP_LOCKED")
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "No active code. Request a new code.",
                                  code="OTP_NOT_FOUND")
    if _aware(row.expires_at) <= now:
        row.status = PV.EXPIRED
        db.commit()
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "The code has expired. Request a new code.",
                                  code="OTP_EXPIRED")
    if phone != row.phone:
        row.status = PV.EXPIRED
        db.commit()
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST,
                                  "The phone number changed since the code was sent. Request a new code.",
                                  code="OTP_PHONE_CHANGED")
    candidate = "".join(ch for ch in (code or "") if ch.isdigit())
    if not hmac.compare_digest(hash_code(pref.id, row.phone, candidate), row.code_hash):
        row.attempts = (row.attempts or 0) + 1
        remaining = cfg.phone_otp_max_attempts - row.attempts
        if remaining <= 0:
            row.status = PV.LOCKED
        db.commit()
        if remaining <= 0:
            raise CustomHTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                                      "Too many wrong codes. Request a new code.", code="OTP_LOCKED")
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST,
                                  f"Wrong code. {remaining} attempt(s) left.", code="OTP_INVALID")
    row.status = PV.VERIFIED
    row.verified_at = now
    pref.phone_verified = True
    pref.phone_verified_at = now
    db.commit()


__all__ = [
    "generate_code", "hash_code", "mark_phone_changed", "create_code", "send_code_sms",
    "request_verification", "confirm_verification",
]
