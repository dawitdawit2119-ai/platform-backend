from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from src.api.schemas.generic import PaginatedResponse
from src.domain.enums.organization import OrganizationTypeEnum

# Base


class OrganizationBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    type: OrganizationTypeEnum
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(None, min_length=7, max_length=20)

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("name cannot be empty")
        return v

    @field_validator("phone")
    @classmethod
    def phone_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("phone cannot be empty")
        return v

# Create

class OrganizationCreate(OrganizationBase):
    @model_validator(mode="after")
    def validate_required_fields(self):
    
        if self.type != OrganizationTypeEnum.SYSTEM and not self.name:
            raise ValueError("name is required for non-system organizations")
        return self

# Update


class OrganizationUpdate(BaseModel):
    type: Optional[OrganizationTypeEnum] = None
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(None, min_length=7, max_length=20)

    @field_validator("name")
    @classmethod
    def optional_name_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("name cannot be empty")
        return v

    @field_validator("phone")
    @classmethod
    def optional_phone_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("phone cannot be empty")
        return v


# Read

class OrganizationRead(OrganizationBase):
    id: int
    deleted: bool = False
    created_at: datetime
    updated_at: datetime

# Pagination

class OrganizationPaginatedResponse(PaginatedResponse):
    items: List[OrganizationRead]
