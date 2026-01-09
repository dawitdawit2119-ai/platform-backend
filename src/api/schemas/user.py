from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel, ConfigDict, EmailStr, Field, ValidationInfo, field_validator, validator
from enum import Enum

from src.domain.enums.user import UserStatusEnum, UserTypeEnum


class UserRegisterBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    username: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=8)
    email: EmailStr
    phone: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    user_type: UserTypeEnum
    status: Optional[UserStatusEnum] = UserStatusEnum.ACTIVE 

    # Only required for TRANSPORTER and SHIPPER
    organization_id: Optional[int] = None

    @field_validator("organization_id")
    @classmethod
    def validate_organization_id(cls, v: Any, info: ValidationInfo) -> Any:
        # Access other fields via info.data
        user_type = info.data.get("user_type")
        
        if user_type in (UserTypeEnum.TRANSPORTER, UserTypeEnum.SHIPPER):
            if v is None:
                raise ValueError("organization_id is required for TRANSPORTER and SHIPPER users")
        
        if user_type in [UserTypeEnum.ADMIN, UserTypeEnum.CUSTOMER_SUPPORT] and v is not None:
            # Logic for backoffice
            pass
            
        return v

class UserRegisterResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str
    user_type: UserTypeEnum
    organization_id: Optional[int]
    created_at: datetime


from pydantic import BaseModel, ConfigDict


# ---------- Base ----------
class UserProfileBase(BaseModel):
    user_id: int


# ---------- Read schemas ----------
class BackOfficeUserBase(UserProfileBase):
    model_config = ConfigDict(from_attributes=True)


class TransporterUserBase(UserProfileBase):
    model_config = ConfigDict(from_attributes=True)


class ShipperUserBase(UserProfileBase):
    model_config = ConfigDict(from_attributes=True)
