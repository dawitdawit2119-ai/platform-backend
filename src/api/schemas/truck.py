from __future__ import annotations

from datetime import date
from typing import List, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from src.api.schemas.generic import PaginatedResponse
from src.domain.enums.truck import TruckStatusEnum, TruckTypeEnum

# Base

class TruckBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: TruckStatusEnum
    truck_type: TruckTypeEnum

    vin: str = Field(..., min_length=11, max_length=17)
    plate_number: str = Field(..., min_length=3, max_length=20)

    registration_date: date

    gov_id: Optional[str] = Field(None, max_length=100)
    make: Optional[str] = Field(None, max_length=100)
    model: Optional[str] = Field(None, max_length=100)
    year: Optional[int] = Field(None, ge=1900, le=2100)
    color: Optional[str] = Field(None, max_length=50)

    capacity_quintal: int = Field(..., gt=0)

    libre_key: Optional[str] = Field(None, max_length=255)
    gps_device_id: Optional[int] = Field(None, gt=0)

    assigend: bool = False  

    # Validators

    @field_validator("vin")
    @classmethod
    def validate_vin(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("vin cannot be empty")
        return v.upper()

    @field_validator("plate_number")
    @classmethod
    def validate_plate_number(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("plate_number cannot be empty")
        return v.upper()

    @field_validator("registration_date")
    @classmethod
    def registration_date_not_future(cls, v: date) -> date:
        if v > date.today():
            raise ValueError("registration_date cannot be in the future")
        return v

# Create


class TruckCreate(TruckBase):
    pass

# Update

class TruckUpdate(BaseModel):
    status: Optional[TruckStatusEnum] = None
    truck_type: Optional[TruckTypeEnum] = None

    vin: Optional[str] = Field(None, min_length=11, max_length=17)
    plate_number: Optional[str] = Field(None, min_length=3, max_length=20)

    registration_date: Optional[date] = None

    gov_id: Optional[str] = Field(None, max_length=100)
    make: Optional[str] = Field(None, max_length=100)
    model: Optional[str] = Field(None, max_length=100)
    year: Optional[int] = Field(None, ge=1900, le=2100)
    color: Optional[str] = Field(None, max_length=50)

    capacity_quintal: Optional[int] = Field(None, gt=0)

    libre_key: Optional[str] = Field(None, max_length=255)
    gps_device_id: Optional[int] = Field(None, gt=0)

    assigend: Optional[bool] = None

    @field_validator("vin")
    @classmethod
    def optional_vin_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            if not v.strip():
                raise ValueError("vin cannot be empty")
            return v.upper()
        return v

    @field_validator("plate_number")
    @classmethod
    def optional_plate_number_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            if not v.strip():
                raise ValueError("plate_number cannot be empty")
            return v.upper()
        return v

    @field_validator("registration_date")
    @classmethod
    def optional_registration_date_not_future(cls, v: Optional[date]) -> Optional[date]:
        if v and v > date.today():
            raise ValueError("registration_date cannot be in the future")
        return v


# Read

class TruckRead(TruckBase):
    id: int

# Pagination

class TruckPaginatedResponse(PaginatedResponse):
    items: List[TruckRead]
