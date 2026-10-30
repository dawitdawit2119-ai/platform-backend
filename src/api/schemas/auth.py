from datetime import datetime
from typing import Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    computed_field,
    field_validator,
    model_validator,
)

from src.domain.enums.user import UserStatusEnum, UserTypeEnum
from src.domain.regex.regex import PASSWORD_REGEX


# Login

class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(
        min_length=8,
        max_length=128,
        description="Strong password"
    )
    role: UserTypeEnum
    captcha_id: str = Field(..., min_length=1)
    captcha_solution: str = Field(..., min_length=1)


    @field_validator("password")
    @classmethod
    def password_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Password cannot be empty")
        return v

    @field_validator("captcha_solution")
    @classmethod
    def captcha_solution_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Captcha solution cannot be empty")
        return v


class LoginResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = Field(default="bearer")
    role: UserTypeEnum
    expires_in: int = Field(..., gt=0)

# Password Reset

class ResetPassword(BaseModel):
    current_password: str = Field(..., min_length=8, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)

    @model_validator(mode="after")
    def validate_passwords(self):
        if self.current_password == self.new_password:
            raise ValueError("New password must be different from current password")
        if not PASSWORD_REGEX.match(self.new_password):
            raise ValueError(
                "New password must contain at least one uppercase letter, "
                "one lowercase letter, one digit, and one special character"
            )
        return self


class ResetPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordWithCode(BaseModel):
    # The code is bound to this account; required so codes can't be guessed across all users.
    email: EmailStr
    code: str = Field(..., min_length=6, max_length=10)
    new_password: str = Field(..., min_length=8, max_length=128)

    @field_validator("code")
    @classmethod
    def code_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Reset code cannot be empty")
        return v

    @field_validator("new_password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        if " " in value:
            raise ValueError("Password must not contain spaces")

        if not PASSWORD_REGEX.match(value):
            raise ValueError(
                "Password must contain at least one uppercase letter, "
                "one lowercase letter, one digit, and one special character"
            )

        return value

# Authenticated User
class UserMeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: EmailStr

    phone: Optional[str] = Field(default=None, min_length=7, max_length=20)
    first_name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    last_name: Optional[str] = Field(default=None, min_length=1, max_length=100)

    user_type: UserTypeEnum
    status: UserStatusEnum
    organization_id: Optional[int] = None

    created_at: datetime
    updated_at: Optional[datetime] = None

    @computed_field
    @property
    def full_name(self) -> Optional[str]:
        if self.first_name and self.last_name:
            return f"{self.first_name} {self.last_name}".strip()
        return self.first_name or self.last_name


class RefreshTokenBody(BaseModel):
    """Body for /auth/refresh from native clients that can't use the refresh cookie."""
    refresh_token: Optional[str] = None
