import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from jose import jwt, JWTError  # noqa: F401  (JWTError re-exported for callers)
from src.core.settings.auth_settings import auth_settings
from src.core.settings.settings import settings

TOKEN_TYPE_ACCESS = "access"
TOKEN_TYPE_REFRESH = "refresh"


def access_token_expire_seconds() -> int:
    return int(settings.access_token_expire_minutes) * 60


def refresh_token_expire_seconds() -> int:
    return int(auth_settings.refresh_token_expire_days) * 24 * 60 * 60


def new_jti() -> str:
    return uuid.uuid4().hex


def _create_token(payload: Dict[str, Any], expires_delta: timedelta) -> str:
    now = datetime.now(timezone.utc)
    exp = now + expires_delta

    payload.update(
        {
            "iat": int(now.timestamp()),
            "exp": int(exp.timestamp()),
        }
    )

    return jwt.encode(
        payload,
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )


def create_access_token(*, subject: str, role: str, organization_id: Optional[int] = None) -> str:
    payload = {
        "sub": subject,
        "role": role,
        "type": TOKEN_TYPE_ACCESS,
        "jti": new_jti(),
    }
    if organization_id is not None:
        payload["organization_id"] = organization_id

    return _create_token(
        payload=payload,
        expires_delta=timedelta(seconds=access_token_expire_seconds()),
    )


def create_refresh_token(
    *,
    subject: str,
    jti: str,
    family_id: str,
    organization_id: Optional[int] = None,
) -> str:
    """Refresh token JWT. The caller must persist (jti, family_id) in auth_refresh_token,
    see src/core/security/refresh_tokens.py."""
    payload = {
        "sub": subject,
        "type": TOKEN_TYPE_REFRESH,
        "jti": jti,
        "fam": family_id,
    }
    if organization_id is not None:
        payload["organization_id"] = organization_id

    return _create_token(
        payload=payload,
        expires_delta=timedelta(seconds=refresh_token_expire_seconds()),
    )


def decode_token(token: str) -> Dict[str, Any]:
    """Decode and verify signature + exp. Raises jose.JWTError on failure."""
    return jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=[settings.jwt_algorithm],
    )
