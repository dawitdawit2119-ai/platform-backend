import secrets
from datetime import UTC, datetime, timedelta
from typing import Optional

from captcha.image import ImageCaptcha
from fastapi import APIRouter, BackgroundTasks, Body, Cookie, Depends, Form, HTTPException, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.api.schemas.auth import LoginRequest, RefreshTokenBody, ResetPassword, ResetPasswordRequest, ResetPasswordWithCode, UserMeResponse
from src.api.schemas.captcha import CaptchaData
from src.core.app_logging import logger
from src.core.db.session import get_db
from src.core.security import refresh_tokens
from src.core.security.captcha import generate_captcha_text, get_captcha, verify_captcha
from src.core.security.cookies import REFRESH_COOKIE, clear_auth_cookies, set_auth_cookies
from src.core.security.dependencies import get_current_user
from src.core.security.jwt import access_token_expire_seconds, decode_token, TOKEN_TYPE_ACCESS
from src.core.security.password import hash_password, verify_password
from src.core.security.reset_codes import generate_reset_code, hash_reset_code, verify_reset_code
from src.core.security.throttle import (
    ACTION_LOGIN,
    ACTION_RESET_CONFIRM,
    ACTION_RESET_REQUEST,
    check_account_lockout,
    clear_login_failures,
    count_attempts,
    enforce_ip_failure_limit,
    get_client_ip,
    normalize_identifier,
    record_attempt,
    register_login_failure,
    too_many_requests,
)
from src.core.settings.auth_settings import auth_settings
from src.domain.enums.user import UserStatusEnum
from src.email.service import EmailTemplateService
from src.models.models import Otp, User
from src.repositories.otp_repository import OtpRepository
from src.repositories.user_repository import UserRepository

router = APIRouter()

INVALID_CREDENTIALS = "Invalid credentials"
INVALID_RESET_CODE = "Invalid or expired code"
RESET_REQUEST_MESSAGE = (
    "If an account with this email exists, a password reset code has been sent. Please check your email."
)

# Verified against when the email is unknown, so response time doesn't reveal which accounts exist.
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(16))


def _is_legacy_hash(hashed: str) -> bool:
    return len(hashed) == 64 and all(c in "0123456789abcdef" for c in hashed.lower())


def _user_can_sign_in(user: Optional[User]) -> bool:
    return bool(user) and not user.deleted and user.status == UserStatusEnum.ACTIVE


def _token_response(user: User, access_token: str, refresh_token: Optional[str]) -> dict:
    body = {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": access_token_expire_seconds(),
        "role": user.user_type.value,
        "organization_id": user.organization_id,
    }
    if refresh_token:
        body["refresh_token"] = refresh_token
    return body


# ---------------------------------------------------------------- captcha

@router.get("/captcha", responses={
    200: {
        "content": {"image/png": {}},
        "description": "Returns a captcha image directly.",
    }
})
def get_captcha_image(
    captcha: CaptchaData = Depends(generate_captcha_text),
    db: Session = Depends(get_db),
):
    """
    Generate a new CAPTCHA image and return it with a unique captcha_id
    """
    captcha = get_captcha(captcha_data=captcha, db=db)
    image = ImageCaptcha(width=280, height=90)
    data = image.generate(captcha.captcha_text)

    return StreamingResponse(data, media_type="image/png", headers={"X-Captcha-Id": captcha.captcha_id})


@router.post("/verify-captcha")
def verify_captcha_solution(
    captcha_id: str = Form(...),
    captcha_solution: str = Form(...),
    db: Session = Depends(get_db),
):
    """
    Verify (and consume) the CAPTCHA solution. Raises 400 when wrong.
    """
    verify_captcha(captcha_id=captcha_id, solution=captcha_solution, db=db)
    return {"success": True, "message": "CAPTCHA verified"}


# ---------------------------------------------------------------- login / logout / refresh

@router.post(
    "/login",
    summary="Login",
    description="Authenticate using email and password",
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    from src.core.exceptions import CustomHTTPException

    ip = get_client_ip(request)
    email_key = normalize_identifier(payload.email)

    enforce_ip_failure_limit(
        db,
        action=ACTION_LOGIN,
        ip=ip,
        limit=auth_settings.login_ip_max_failed_attempts,
        window_minutes=auth_settings.login_ip_window_minutes,
    )

    try:
        verify_captcha(captcha_id=payload.captcha_id, solution=payload.captcha_solution, db=db)
    except HTTPException:
        record_attempt(db, action=ACTION_LOGIN, ip=ip, identifier=email_key, success=False)
        db.commit()
        raise

    check_account_lockout(db, email_key)

    user = db.execute(select(User).where(User.email == payload.email)).scalar_one_or_none()
    password_ok = verify_password(payload.password, user.password if user else _DUMMY_PASSWORD_HASH)

    # Same 401 for unknown email, wrong password, role mismatch and disabled account.
    # The role comes from the request and is compared generically, so every UserTypeEnum member works.
    if not (
        password_ok
        and _user_can_sign_in(user)
        and user.user_type.value == payload.role.value
    ):
        register_login_failure(db, email_key)
        record_attempt(db, action=ACTION_LOGIN, ip=ip, identifier=email_key, success=False)
        db.commit()
        raise CustomHTTPException(status.HTTP_401_UNAUTHORIZED, INVALID_CREDENTIALS, code="INVALID_CREDENTIALS")

    if _is_legacy_hash(user.password):
        user.password = hash_password(payload.password)  # upgrade legacy SHA256 hash to argon2

    clear_login_failures(db, email_key)
    record_attempt(db, action=ACTION_LOGIN, ip=ip, identifier=email_key, success=True)

    # Self-registered organizations (see /onboarding). Only checked after the password was verified,
    # so the distinct 403 can't be used to discover accounts. No onboarding row = CS-created = approved.
    from src.domain.enums.onboarding import OnboardingStatusEnum
    from src.services.onboarding_service import get_onboarding_status

    onboarding_status = get_onboarding_status(db, user.organization_id)
    if onboarding_status == OnboardingStatusEnum.EMAIL_UNVERIFIED:
        db.commit()
        raise CustomHTTPException(
            status.HTTP_403_FORBIDDEN,
            "Please verify your email address first. Use the link we emailed you, or request a new one.",
            code="EMAIL_NOT_VERIFIED",
        )

    tokens = refresh_tokens.issue_tokens(
        db, user, user_agent=request.headers.get("user-agent"), ip=ip
    )
    db.commit()

    set_auth_cookies(response, tokens.access_token, tokens.refresh_token)
    body = _token_response(user, tokens.access_token, tokens.refresh_token)
    # Users of organizations still in onboarding may sign in, but business endpoints answer
    # 403 ORGANIZATION_PENDING_APPROVAL until CS approves; the frontend routes them to onboarding.
    body["onboarding_status"] = (onboarding_status or OnboardingStatusEnum.APPROVED).value
    body["organization_approved"] = onboarding_status in (None, OnboardingStatusEnum.APPROVED)
    return body


@router.post(
    "/logout",
    summary="Logout",
    description="Revoke the current refresh token (or all of the user's sessions with ?all=true) and clear cookies",
)
def logout(
    request: Request,
    response: Response,
    all_sessions: bool = Query(False, alias="all", description="Revoke every session of this user"),
    refresh_token: Optional[str] = Cookie(None, alias=REFRESH_COOKIE),
    access_token: Optional[str] = Cookie(None, alias="access_token"),
    payload: Optional[RefreshTokenBody] = Body(None),
    db: Session = Depends(get_db),
):
    # Native clients send the refresh token in the body instead of the cookie
    if payload is not None and payload.refresh_token:
        refresh_token = payload.refresh_token
    row = refresh_tokens.revoke_by_token(db, refresh_token, reason="logout")

    if all_sessions:
        user_id: Optional[int] = row.user_id if row else None
        if user_id is None:
            # Fall back to the access token (header or cookie) to identify the user.
            auth = request.headers.get("authorization", "")
            token = auth[7:] if auth.lower().startswith("bearer ") else access_token
            if token:
                try:
                    claims = decode_token(token)
                    if claims.get("type") == TOKEN_TYPE_ACCESS:
                        user_id = int(claims["sub"])
                except Exception:
                    user_id = None
        if user_id is not None:
            refresh_tokens.revoke_all_for_user(db, user_id, reason="logout_all")
            user = db.get(User, user_id)
            if user:
                user.updated_at = datetime.now(UTC)  # also kills outstanding access tokens

    db.commit()
    clear_auth_cookies(response)
    return {"message": "Successfully logged out"}


@router.post(
    "/refresh",
    summary="Refresh access token",
    description=(
        "Uses the refresh_token cookie (browsers) or a JSON body {\"refresh_token\": ...} "
        "(native apps without cookies) to issue a new access_token and a rotated refresh_token"
    ),
)
def refresh_token_endpoint(
    request: Request,
    response: Response,
    refresh_token: Optional[str] = Cookie(None, alias=REFRESH_COOKIE),
    payload: Optional[RefreshTokenBody] = Body(None),
    db: Session = Depends(get_db),
):
    # Native (Capacitor) clients can't rely on cookies; they send the token in the body.
    # A body token wins over a cookie so the client's stored token never goes stale.
    from_body = payload is not None and bool(payload.refresh_token)
    if from_body:
        refresh_token = payload.refresh_token

    if not refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token not found",
        )

    user, tokens = refresh_tokens.rotate(
        db,
        refresh_token,
        user_agent=request.headers.get("user-agent"),
        ip=get_client_ip(request),
    )
    db.commit()

    set_auth_cookies(response, tokens.access_token, tokens.refresh_token)
    # Only hand the rotated refresh token back in the body to clients that sent it that way
    body = _token_response(user, tokens.access_token, tokens.refresh_token if from_body else None)
    body["message"] = "Token refreshed successfully"
    return body


# ---------------------------------------------------------------- me

def get_user_repo_for_me(
    current_user_payload: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserRepository:
    organization_id = current_user_payload.get("organization_id")
    return UserRepository(db=db, organization_id=organization_id)


@router.get(
    "/me",
    summary="Get current user",
    response_model=UserMeResponse,
)
def get_me(
    current_user_payload: dict = Depends(get_current_user),
    repo: UserRepository = Depends(get_user_repo_for_me),
):
    user_id = int(current_user_payload["sub"])
    try:
        return repo.get(user_id)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found or does not belong to your organization",
        )


# ---------------------------------------------------------------- password change / reset

@router.post("/password-reset")
def password_reset(
    req: ResetPassword,
    request: Request,
    response: Response,
    current_user_payload: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Change password while signed in. Revokes every other session and issues fresh tokens."""
    user_id = int(current_user_payload["sub"])
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=403, detail="User not found")

    if not verify_password(req.current_password, user.password):
        raise HTTPException(status_code=403, detail="Unauthorized incorrect old password")

    user.password = hash_password(req.new_password)
    user.updated_at = datetime.now(UTC)
    refresh_tokens.revoke_all_for_user(db, user.id, reason="password_change")
    tokens = refresh_tokens.issue_tokens(
        db, user, user_agent=request.headers.get("user-agent"), ip=get_client_ip(request)
    )
    db.commit()

    set_auth_cookies(response, tokens.access_token, tokens.refresh_token)
    body = _token_response(user, tokens.access_token, tokens.refresh_token)
    body["message"] = "Password reset successfully"
    return body


def _send_reset_email(to_email: str, user_name: str, code: str, validity_minutes: int) -> None:
    try:
        EmailTemplateService.send_password_reset(
            to_email=to_email,
            user_name=user_name,
            reset_code=code,
            validity_minutes=validity_minutes,
        )
    except Exception:
        logger.exception("Failed to send password reset email")


@router.post("/password-reset/request")
def request_password_reset(
    req: ResetPasswordRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Always answers 200 with the same message, whether or not the account exists."""
    ip = get_client_ip(request)
    email_key = normalize_identifier(req.email)
    hour = timedelta(hours=1)

    if ip and count_attempts(db, action=ACTION_RESET_REQUEST, window=hour, ip=ip) >= auth_settings.reset_request_max_per_ip_per_hour:
        raise too_many_requests(hour.total_seconds())

    over_email_limit = (
        count_attempts(db, action=ACTION_RESET_REQUEST, window=hour, identifier=email_key)
        >= auth_settings.reset_request_max_per_email_per_hour
    )
    record_attempt(db, action=ACTION_RESET_REQUEST, ip=ip, identifier=email_key, success=not over_email_limit)

    user = None if over_email_limit else db.execute(
        select(User).where(User.email == req.email)
    ).scalar_one_or_none()

    if _user_can_sign_in(user):
        otp_repo = OtpRepository(db=db, organization_id=None, tenant_enabled=False)
        otp_repo.invalidate_unused_for_user(user.id)
        code = generate_reset_code()
        db.add(Otp(
            user_id=user.id,
            code=hash_reset_code(user.id, code),
            expires_at=datetime.now(UTC) + timedelta(minutes=auth_settings.reset_code_ttl_minutes),
            used=False,
            attempts=0,
        ))
        db.commit()
        user_name = " ".join(p for p in (user.first_name, user.last_name) if p) or user.username
        background_tasks.add_task(
            _send_reset_email, user.email, user_name, code, auth_settings.reset_code_ttl_minutes
        )
    else:
        db.commit()

    return {"message": RESET_REQUEST_MESSAGE}


@router.post("/password-reset/confirm")
def reset_password_with_code(
    req: ResetPasswordWithCode,
    request: Request,
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    email_key = normalize_identifier(req.email)

    enforce_ip_failure_limit(
        db,
        action=ACTION_RESET_CONFIRM,
        ip=ip,
        limit=auth_settings.reset_confirm_ip_max_failed_attempts,
        window_minutes=auth_settings.reset_confirm_ip_window_minutes,
    )

    def fail() -> HTTPException:
        record_attempt(db, action=ACTION_RESET_CONFIRM, ip=ip, identifier=email_key, success=False)
        db.commit()
        return HTTPException(status_code=400, detail=INVALID_RESET_CODE)

    user = db.execute(select(User).where(User.email == req.email)).scalar_one_or_none()
    if not _user_can_sign_in(user):
        raise fail()

    otp_repo = OtpRepository(db=db, organization_id=None, tenant_enabled=False)
    entry = otp_repo.get_active_for_user_for_update(user.id)
    if entry is None:
        raise fail()

    now = datetime.now(UTC)
    if not verify_reset_code(user.id, req.code, entry.code):
        entry.attempts = (entry.attempts or 0) + 1
        if entry.attempts >= auth_settings.reset_code_max_attempts:
            entry.used = True
            entry.used_at = now
        raise fail()

    user.password = hash_password(req.new_password)
    user.updated_at = now  # existing access/refresh tokens (iat < updated_at) stop working
    entry.used = True
    entry.used_at = now
    otp_repo.invalidate_unused_for_user(user.id)
    refresh_tokens.revoke_all_for_user(db, user.id, reason="password_reset")
    clear_login_failures(db, email_key)
    record_attempt(db, action=ACTION_RESET_CONFIRM, ip=ip, identifier=email_key, success=True)
    db.commit()

    return {"message": "Password reset successfully"}
