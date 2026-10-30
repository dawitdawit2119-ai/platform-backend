import hmac
import secrets
import string
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from src.core.exceptions import CustomHTTPException
from sqlalchemy import insert
from sqlalchemy.orm import Session

from src.api.schemas.captcha import CaptchaData
from src.core.settings.auth_settings import auth_settings
from src.core.settings.settings import settings
from src.models.models import Captcha
from src.repositories.captcha_repository import CaptchaRepository

CAPTCHA_TEXT_LENGTH = 6
_CAPTCHA_ALPHABET = string.ascii_uppercase + string.digits


def generate_captcha_text() -> CaptchaData:
    return CaptchaData(
        captcha_id=str(uuid.uuid4()),
        captcha_text="".join(secrets.choice(_CAPTCHA_ALPHABET) for _ in range(CAPTCHA_TEXT_LENGTH)),
    )


def _repo(db: Session) -> CaptchaRepository:
    return CaptchaRepository(db=db, organization_id=None, tenant_enabled=False)


def get_captcha(captcha_data: CaptchaData, db: Session) -> CaptchaData:
    """Persist a new CAPTCHA (commits). Core insert so the solution isn't copied into audit_log."""
    repo = _repo(db)
    repo.delete_expired_captchas()
    db.execute(
        insert(Captcha).values(
            captcha_id=captcha_data.captcha_id,
            solution=captcha_data.captcha_text,
            expires_at=datetime.now(UTC) + timedelta(seconds=auth_settings.captcha_ttl_seconds),
            deleted=False,
        )
    )
    db.commit()
    return captcha_data


def verify_captcha(captcha_id: str, solution: str, db: Session) -> bool:
    """
    Verify the CAPTCHA solution. The captcha is consumed by any attempt (right or wrong)
    and the consumption is committed before an error is raised.
    """
    if not settings.require_captcha:
        return True

    captcha = _repo(db).consume(captcha_id=captcha_id)
    db.commit()

    if not captcha:
        raise CustomHTTPException(400, "Invalid CAPTCHA ID", code="CAPTCHA_INVALID")

    if captcha.expires_at <= datetime.now(UTC):
        raise CustomHTTPException(400, "CAPTCHA expired", code="CAPTCHA_EXPIRED")

    if not hmac.compare_digest((solution or "").strip().upper().encode(), captcha.solution.upper().encode()):
        raise CustomHTTPException(400, "Incorrect CAPTCHA", code="CAPTCHA_INCORRECT")

    return True
