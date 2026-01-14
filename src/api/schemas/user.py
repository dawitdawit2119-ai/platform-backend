from datetime import datetime
from typing import Any, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from src.domain.enums.user import UserStatusEnum, UserTypeEnum

#registration

class UserRegisterBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    username: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=6, max_length=8)
    email: EmailStr

    phone: Optional[str] = Field(default=None, min_length=7, max_length=20)
    first_name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    last_name: Optional[str] = Field(default=None, min_length=1, max_length=100)

    user_type: UserTypeEnum
    status: UserStatusEnum = UserStatusEnum.ACTIVE
    organization_id: Optional[int] = None


    # validators


    @field_validator("username")
    @classmethod
    def username_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Username cannot be empty")
        return v

    @field_validator("password")
    @classmethod
    def password_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Password cannot be empty")
        return v

    @field_validator("phone")
    @classmethod
    def phone_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("Phone number cannot be empty")
        return v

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
