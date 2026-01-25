import base64
from datetime import UTC, datetime, timedelta, timezone
import random
import string
import uuid
from fastapi import APIRouter, Depends, Form, HTTPException, Response, status, Body, Cookie
from typing import Optional
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session
from sqlalchemy import Tuple, select
from src.api.schemas.auth import LoginRequest, ResetPassword, ResetPasswordRequest, ResetPasswordWithCode, UserMeResponse
from src.api.schemas.captcha import CaptchaData
from src.core.db.decorators import transactional, transactional_endpoint
from src.core.db.session import get_db
from src.core.security.captcha import generate_captcha_text, get_captcha, verify_captcha
from src.core.security.password import hash_password, verify_password
from src.core.security.jwt import (
    create_access_token,
    create_refresh_token,
    decode_token,
)
from src.email.service import EmailTemplateService
from src.models.models import Otp, User
from src.repositories.captcha_repository import CaptchaRepository
from src.repositories.dependencies import get_repository
from src.repositories.otp_repository import OtpRepository
from src.repositories.user_repository import UserRepository
from src.core.security.dependencies import get_current_user
from src.core.settings.settings import settings
from captcha.image import ImageCaptcha

router = APIRouter()

get_user_repo = get_repository(UserRepository)
get_otp_repo = get_repository(OtpRepository)

# class OtpRepository(BaseRepository[Otp]):

@router.get("/captcha-test")
@transactional_endpoint()
def tesy(
    repo: CaptchaRepository = Depends(get_repository(CaptchaRepository)),
    repo_otp: OtpRepository = Depends(get_repository(OtpRepository))):
    
    #  user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    # code: Mapped[str] = mapped_column(String(250), nullable=False)
    # expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # used: Mapped[Optional[bool]] = mapped_column(Boolean, default=False, nullable=False)

    new_otp = Otp(
        user_id = 1,
        code = "124578",
        expires_at = datetime.now(UTC) + timedelta(seconds=1000),
        used = False
    )
    # obj_in=repo_otp.model_to_dict(new_otp)
    repo_otp.create(obj_in=repo_otp.model_to_dict(new_otp))
    return repo.test_transaction()



@router.get("/captcha", responses={
    200: {
        "content": {"image/png": {}},
        "description": "Returns a captcha image directly.",
    }
})
def get_captcha_image(
    captcha: CaptchaData = Depends(generate_captcha_text),
    repo_captcha: CaptchaRepository = Depends(get_repository(CaptchaRepository))
):

    """
    Generate a new CAPTCHA image and return it with a unique captcha_id
    """
    captcha: CaptchaData = get_captcha(captcha_data=captcha, repo=repo_captcha)
    image = ImageCaptcha(width=280, height=90)
    data = image.generate(captcha.captcha_text)

    return StreamingResponse(data, media_type="image/png", headers={"X-Captcha-Id": captcha.captcha_id})


@router.post("/verify-captcha")
def verify_captcha_solution(
    captcha_id: str = Form(...), 
    captcha_solution: str = Form(...),
    repo_captcha: CaptchaRepository = Depends(get_repository(CaptchaRepository))
):
    """
    Verify the CAPTCHA solution
    """
    is_valid: bool = verify_captcha(captcha_id=captcha_id, solution=captcha_solution, repo=repo_captcha)
    if is_valid:
        return {"success": True, "message": "CAPTCHA verified"}
    
    raise HTTPException(status_code=400, detail="Incorrect CAPTCHA")

# TODO REFACTOR TO USE BASE REPO
@router.post(
    "/login",
    summary="Login",
    description="Authenticate using email and password",
)
def login(
    payload: LoginRequest,
    response: Response,
    db: Session = Depends(get_db),
    repo_captcha: CaptchaRepository = Depends(get_repository(CaptchaRepository)),
):
    
    verify_captcha(captcha_id=payload.captcha_id, solution=payload.captcha_solution, repo=repo_captcha)

    result = db.execute(
        select(User).where(User.email == payload.email)
    )
    user = result.scalar_one_or_none()

    if not user or not verify_password(payload.password, user.password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    if user.user_type.value != payload.role.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User role mismatch",
        )

    access_token = create_access_token(
        subject=str(user.id),
        role=user.user_type.value,
        organization_id=user.organization_id,
    )

    refresh_token = create_refresh_token(
        subject=str(user.id),
        organization_id=user.organization_id,
    )

    # Set HttpOnly cookies (secure in production)
    response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        secure=False,  # Set to False in local dev if not using HTTPS
        samesite="lax",
        max_age=60 * 60 * 24,
    )
    response.set_cookie(
        key="refresh_token",
        value=refresh_token,
        httponly=True,
        secure=False,  # Set to False in local dev if not using HTTPS
        samesite="lax",
        max_age=60 * 60 * 24 * 30,
    )

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": 60 * 60 * 24,
        "role": user.user_type.value,
        "organization_id": user.organization_id,
        "role": user.user_type.value,
        "organization_id": user.organization_id,
    }

@router.post(
    "/logout",
    summary="Logout",
    description="Clear authentication cookies and log out user",
)
def logout(response: Response):
    """
    Logout the user by clearing the access_token and refresh_token cookies.
    """
    # Clear access_token cookie
    response.delete_cookie(
        key="access_token",
        path="/",
        samesite="lax",
    )
    
    # Clear refresh_token cookie
    response.delete_cookie(
        key="refresh_token",
        path="/",
        samesite="lax",
    )
    
    return {"message": "Successfully logged out"}


@router.post(
    "/refresh",
    summary="Refresh access token",
    description="Uses refresh_token cookie to generate a new access_token",
)
def refresh_token_endpoint(
    response: Response,
    refresh_token: Optional[str] = Cookie(None),
    db: Session = Depends(get_db),
):
    """
    Refresh the access token using the refresh_token cookie.
    Returns a new access_token as an HttpOnly cookie.
    """
    if not refresh_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token not found",
        )

    try:
        payload = decode_token(refresh_token)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
        )

    if payload.get("type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token",
        )

    result = db.execute(
        select(User).where(User.id == int(payload["sub"]))
    )
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User no longer exists",
        )

    access_token = create_access_token(
        subject=str(user.id),
        role=user.user_type.value,
        organization_id=user.organization_id,
    )

    response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=60 * 60 * 24,
    )

    return {
        "message": "Token refreshed successfully",
        "token_type": "bearer",
        "expires_in": 60 * 60 * 24,
        "role": user.user_type.value,
        "organization_id": user.organization_id,
        "role": user.user_type.value,
        "organization_id": user.organization_id,
    }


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

@router.post("/password-reset")
def password_reset(
    req: ResetPassword,
    current_user_payload: dict = Depends(get_current_user),
    repo: UserRepository = Depends(get_user_repo)
    ):
    
    user_id = int(current_user_payload["sub"])
    user = repo.get_user(id=user_id)
    if not user:
        raise HTTPException(status_code=403, detail="User not found")
    
    if not verify_password(req.current_password, user.password):
        raise HTTPException(status_code=403, detail="Unauthorized incorrect old password")
    
    user.password = hash_password(req.new_password)
    repo.commit()

    return {"message": "Password reset successfully"}


def generate_otp_code()-> str:
    length = 6  # desired OTP length
    chars = string.ascii_uppercase + string.digits  # A-Z and 0-9 only

    otp = ''.join(random.choices(chars, k=length))

    return otp

@router.post("/password-reset/request")
def request_password_reset(
    req: ResetPasswordRequest,
    repo: UserRepository = Depends(get_user_repo),
    repo_otp : OtpRepository = Depends(get_otp_repo)    
    ):
    
    user = repo.get_by_email(email=req.email)
    if not user:
        raise HTTPException(status_code=404, detail="No user with this email")

    otp_code = generate_otp_code()
    expires_at = datetime.now(UTC) + timedelta(
        minutes=settings.otp_validity_minutes
    )
    new_otp = Otp(
        user_id=user.id,
        code=otp_code,
        expires_at=expires_at
    )
    repo_otp.create(
        obj_in=repo_otp.model_to_dict(new_otp)
    )

    EmailTemplateService.send_password_reset(
        to_email= user.email,
          user_name=user.first_name+" "+user.last_name,
          reset_code=otp_code)
    
    return {"message": "Password reset code sent please check your email"}




@router.post("/password-reset/confirm")
def reset_password_with_code(
    req: ResetPasswordWithCode,
    repo: UserRepository = Depends(get_user_repo),
    repo_otp : OtpRepository = Depends(get_otp_repo)
):

    reset_entry: Otp = repo_otp.get_code(code=req.code)
    if not reset_entry:
        raise HTTPException(status_code=400, detail="Invalid or expired code")
    user: User = repo.get_user(id=reset_entry.user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User does not exist")

    user.password = hash_password(req.new_password)
    reset_entry.used = True
    repo.commit()

    return {"message": "Password reset successfully"}
