from datetime import datetime
from typing import Any, List, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from src.api.schemas.generic import PaginatedResponse
from src.domain.enums.user import UserStatusEnum, UserTypeEnum
from src.domain.regex.regex import PASSWORD_REGEX, USERNAME_REGEX, RESERVED_USERNAMES, E164_PHONE_REGEX


PASSWORD_MAX_LENGTH = 128


def validate_password_strength(value: str) -> str:
    """Shared password policy (CS-created users, self sign-up, team invitations):
    8-128 chars, no spaces, at least one lower, upper, digit and special char (@$!%*?&#)."""
    if " " in value:
        raise ValueError("Password must not contain spaces")
    if len(value) > PASSWORD_MAX_LENGTH:
        raise ValueError(f"Password must be at most {PASSWORD_MAX_LENGTH} characters")
    if not PASSWORD_REGEX.match(value):
        raise ValueError(
            "Password must be at least 8 characters and contain at least one uppercase letter, "
            "one lowercase letter, one digit, and one special character (@$!%*?&#)"
        )
    return value


#registration

class UserRegisterBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    username: str = Field(..., min_length=3, max_length=30, description="Unique username")
    password: str = Field(..., min_length=8)
    email: EmailStr

    phone: Optional[str] = Field(default=None, min_length=7, max_length=20)
    first_name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    last_name: Optional[str] = Field(default=None, min_length=1, max_length=100)

    user_type: UserTypeEnum
    status: UserStatusEnum = UserStatusEnum.ACTIVE
    organization_id: Optional[int] = None


    # validators

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        value = value.replace(" ", "").replace("-", "")
        if not E164_PHONE_REGEX.match(value):
            raise ValueError(
                "Invalid phone number. Must be in E.164 format like +2519XXXXXXXX"
            )
        return value

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        return validate_password_strength(value)

    @field_validator("organization_id")
    @classmethod
    def validate_organization_id(cls, v: Any, info: ValidationInfo) -> Any:
        user_type = info.data.get("user_type")

        if user_type in (UserTypeEnum.TRANSPORTER, UserTypeEnum.SHIPPER):
            if v is None:
                raise ValueError(
                    "organization_id is required for TRANSPORTER and SHIPPER users"
                )

        if user_type in (UserTypeEnum.ADMIN, UserTypeEnum.CUSTOMER_SUPPORT):
            # Backoffice users must not be tied to an organization
            if v is not None:
                raise ValueError(
                    "organization_id must be null for ADMIN and CUSTOMER_SUPPORT users"
                )

        return v

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str) -> str:
        value = value.lower()

        if " " in value:
            raise ValueError("Username must not contain spaces")

        if not USERNAME_REGEX.match(value):
            raise ValueError(
                "Username must start with a letter and contain only "
                "lowercase letters, numbers, '.', or '_'"
            )

        if ".." in value or "__" in value or "._" in value or "_." in value:
            raise ValueError("Username contains invalid character sequence")

        if value in RESERVED_USERNAMES:
            raise ValueError("This username is reserved")

        return value


class UserRegisterResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: EmailStr
    user_type: UserTypeEnum
    organization_id: Optional[int]
    created_at: datetime



# User Profiles read only


class UserProfileBase(BaseModel):
    user_id: int


class BackOfficeUserBase(UserProfileBase):
    model_config = ConfigDict(from_attributes=True)


class TransporterUserBase(UserProfileBase):
    model_config = ConfigDict(from_attributes=True)


class ShipperUserBase(UserProfileBase):
    model_config = ConfigDict(from_attributes=True)



# ───────────────────────────────────────────────
# 1. Base schema (common fields for read/update)
# ───────────────────────────────────────────────
class UserBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    username: str = Field(..., min_length=3, max_length=255)
    email: EmailStr = Field(..., max_length=255)
    phone: Optional[str] = Field(None, max_length=20, pattern=r"^\+?\d{7,15}$")
    first_name: Optional[str] = Field(None, max_length=100)
    last_name: Optional[str] = Field(None, max_length=100)
    user_type: UserTypeEnum
    status: UserStatusEnum = UserStatusEnum.ACTIVE
    organization_id: Optional[int] = None

# ───────────────────────────────────────────────
# 4. Response / Read schema (without password)
# ───────────────────────────────────────────────
class UserRead(UserBase):
    id: int
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    # If you use AuditMixin that adds created_by / updated_by etc.
    # created_by: Optional[int] = None
    # updated_by: Optional[int] = None

    model_config = ConfigDict(from_attributes=True)

class UserPaginatedResponse(PaginatedResponse):
    items: List[UserRead]