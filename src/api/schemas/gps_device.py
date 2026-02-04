from __future__ import annotations

from datetime import datetime,timezone
from typing import List, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from src.api.schemas.generic import PaginatedResponse

# Base

class GPSDeviceBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    external_device_id: str = Field(..., min_length=1, max_length=255)
    imei_number: str = Field(..., min_length=5, max_length=50)

    device_name: Optional[str] = Field(None, max_length=255)
    device_model: Optional[str] = Field(None, max_length=255)

    expire_date: datetime
    last_synced_at: datetime

    status: bool = Field(default=True)

    # Validators

    @field_validator("external_device_id", "imei_number")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Field cannot be empty")
        return v

    @field_validator("last_synced_at")
    @classmethod
    def last_sync_not_future(cls, v: datetime) -> datetime:
        # Ensure v is UTC-aware
        if v.tzinfo is None:
            v = v.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        if v > now:
            raise ValueError("last_synced_at cannot be in the future")
        return v

    @field_validator("expire_date")
    @classmethod
    def expire_date_not_past(cls, v: datetime) -> datetime:
        # Ensure v is UTC-aware
        if v.tzinfo is None:
            v = v.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        if v <= now:
            raise ValueError("expire_date must be a future date")
        return v



# Create

class GPSDeviceCreate(GPSDeviceBase):
    truck_id: Optional[int] = Field(
        default=None,
        gt=0,
        description="Truck ID to bind the GPS device to",
    )

# Update

class GPSDeviceUpdate(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    external_device_id: Optional[str] = Field(None, min_length=1, max_length=255)
    imei_number: Optional[str] = Field(None, min_length=5, max_length=50)

    device_name: Optional[str] = Field(None, max_length=255)
    device_model: Optional[str] = Field(None, max_length=255)

    expire_date: Optional[datetime] = None
    last_synced_at: Optional[datetime] = None

    status: Optional[bool] = None

    truck_id: Optional[int] = Field(
        default=None,
        description="Set to null to unlink, or provide truck_id to assign",
    )

    # Validators

    @field_validator("external_device_id", "imei_number")
    @classmethod
    def optional_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("Field cannot be empty")
        return v

    @field_validator("last_synced_at")
    @classmethod
    def optional_last_sync_not_future(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v:
            # Convert v to UTC-aware if naive
            if v.tzinfo is None:
                v = v.replace(tzinfo=timezone.utc)
            now = datetime.now(timezone.utc)
            if v > now:
                raise ValueError("last_synced_at cannot be in the future")
        return v

    @field_validator("expire_date")
    @classmethod
    def optional_expire_date_not_past(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v:
            # Convert v to UTC-aware if naive
            if v.tzinfo is None:
                v = v.replace(tzinfo=timezone.utc)
            now = datetime.now(timezone.utc)
            if v <= now:
                raise ValueError("expire_date must be a future date")
        return v
# Response

class GPSDeviceResponse(GPSDeviceBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organization_id: int
    created_at: datetime
    updated_at: datetime
# Pagination
class GPSDevicePaginatedResponse(PaginatedResponse):
    items: List[GPSDeviceResponse]