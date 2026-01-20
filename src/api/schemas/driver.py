from typing import Optional, List

from pydantic import (
    BaseModel,
    EmailStr,
    Field,
    ConfigDict,
    field_validator,
)

from src.api.schemas.generic import PaginatedResponse
from src.domain.enums.driver import DriverStatusEnum
from src.domain.regex.regex import E164_PHONE_REGEX


# Create

class DriverCreate(BaseModel):
    first_name: str = Field(..., min_length=2, max_length=50)
    last_name: str = Field(..., min_length=2, max_length=50)

    phone_number: str = Field(..., min_length=9, max_length=15)
    email: EmailStr

    driver_license_number: str = Field(..., min_length=1, max_length=100)

    @field_validator("first_name", "last_name", "driver_license_number")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Field cannot be empty")
        return v

    @field_validator("phone_number")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        value = value.replace(" ", "").replace("-", "")
        if not value:
            raise ValueError("phone_number cannot be empty")
        if not E164_PHONE_REGEX.match(value):
            raise ValueError(
                "Invalid phone number. Must be in E.164 format like +2519XXXXXXXX"
            )
        return value

# Update


class DriverUpdate(BaseModel):
    first_name: Optional[str] = Field(None, min_length=2, max_length=50)
    last_name: Optional[str] = Field(None, min_length=2, max_length=50)

    phone_number: Optional[str] = Field(None, min_length=9, max_length=15)
    email: Optional[EmailStr] = None

    driver_license_number: Optional[str] = Field(None, min_length=1, max_length=100)
    status: Optional[DriverStatusEnum] = None
    assigend: Optional[bool] = None

    @field_validator("first_name", "last_name", "driver_license_number")
    @classmethod
    def optional_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("Field cannot be empty")
        return v

    @field_validator("phone_number")
    @classmethod
    def optional_phone_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("phone_number cannot be empty")
        return v

# Response

class DriverResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    first_name: str
    last_name: str
    phone_number: str
    email: EmailStr
    driver_license_number: str

    organization_id: int
    status: DriverStatusEnum
    assigend: bool = False


# Pagination

class DriverPaginatedResponse(PaginatedResponse):
    items: List[DriverResponse]
