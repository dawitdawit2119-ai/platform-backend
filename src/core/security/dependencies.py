from fastapi import Depends, HTTPException, Query, status, Cookie
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from typing import Optional
from sqlalchemy.orm import Session

from src.core.db.session import get_db
from src.core.security.jwt import TOKEN_TYPE_ACCESS, decode_token
from src.core.security.exceptions import InvalidTenantException
from src.domain.enums.user import UserStatusEnum, UserTypeEnum
from src.core.app_logging import logger
from src.models.models import User
from src.repositories.user_repository import UserRepository
security = HTTPBearer(auto_error=False)

# Defined locally to break circular import between security dependencies and repository wiring.
# Returns a full UserRepository instance with all BaseRepository-inherited methods
def get_user_repo(db: Session = Depends(get_db)):
    return UserRepository(db=db, organization_id=None, tenant_enabled=False)


def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    access_token: Optional[str] = Cookie(None, alias="access_token"),
    repo: UserRepository = Depends(get_user_repo),
):
    """
    Get current user from JWT token.
    Checks both Authorization header and access_token cookie.
    Ensures the token is not older than the user's updated_at (e.g., after password reset).
    """
    token: Optional[str] = None

    # Prefer Authorization header
    if credentials:
        token = credentials.credentials
    # Fallback to cookie
    elif access_token:
        token = access_token

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication failed. No access token provided.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = decode_token(token)

        # Only access tokens may authenticate requests (a refresh token is not a bearer token)
        if payload.get("type") != TOKEN_TYPE_ACCESS:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication failed. The access token is invalid or has expired.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        # Extract and convert user ID from subject (sub)
        subject = payload.get("sub")
        if subject is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token payload missing subject (sub).",
            )

        try:
            user_id = int(subject)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid subject format. User ID must be numeric.",
            )

        # Fetch user from DB
        user = repo.get_user(id=user_id)
        if not user or user.deleted or user.status != UserStatusEnum.ACTIVE:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Please sign in again",
                headers={"WWW-Authenticate": "Bearer"},
            )

        # Token issue time check (invalidate old token after update)
        iat = payload.get("iat")
        if iat is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token payload missing iat.",
            )

        updated_at_ts = int(user.updated_at.timestamp())
        if iat < updated_at_ts:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Please sign in again",
            )

        return payload


    except HTTPException:
        raise  # rethrow our own HTTP errors

    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication failed. The access token is invalid or has expired.",
            headers={"WWW-Authenticate": "Bearer"},
        )

def require_roles(*roles: str):
    def role_checker(user: dict = Depends(get_current_user)):
        if user.get("role") not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Authorization failed. You do not have permission to access this resource.",
            )
        return user

    return role_checker

def get_current_user_tenant(
    current_user: dict = Depends(get_current_user)
) -> int:
    organization_id = current_user.get("organization_id")

    if organization_id is None:
        raise InvalidTenantException()

    return organization_id

# TODO REFACTOR if not required remove
transporter_only = require_roles(UserTypeEnum.TRANSPORTER.value)
shipper_only = require_roles(UserTypeEnum.SHIPPER.value)
cs_only = require_roles(UserTypeEnum.CUSTOMER_SUPPORT.value)
shipper_or_transporter = require_roles(UserTypeEnum.SHIPPER.value,UserTypeEnum.TRANSPORTER.value)
admin_or_cs = require_roles(UserTypeEnum.ADMIN.value,UserTypeEnum.CUSTOMER_SUPPORT.value) #FIXME


