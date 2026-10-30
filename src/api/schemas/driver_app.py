from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.domain.enums.ship_item import ShipItemDocumentTypeEnum, ShipItemStatusEnum


# --------------------------------------------------------------------------- auth

class DriverRequestCode(BaseModel):
    phone: str = Field(..., min_length=7, max_length=20, description="Driver phone, e.g. 0911223344 or +251911223344")


class DriverRequestCodeResponse(BaseModel):
    message: str
    expires_in: int = Field(..., description="Seconds the code stays valid (if one was sent)")


class DriverVerifyCode(BaseModel):
    phone: str = Field(..., min_length=7, max_length=20)
    code: str = Field(..., min_length=4, max_length=10)


class DriverRefreshRequest(BaseModel):
    refresh_token: str = Field(..., min_length=10, max_length=4096)


class DriverLogoutRequest(BaseModel):
    refresh_token: Optional[str] = Field(None, max_length=4096)
    all_sessions: bool = False


class DriverTokenResponse(BaseModel):
    access_token: str
    refresh_token: Optional[str] = None
    token_type: str = "bearer"
    expires_in: int
    driver_id: int
    organization_id: int


class MessageResponse(BaseModel):
    message: str


# --------------------------------------------------------------------------- profile

class DriverMeResponse(BaseModel):
    driver_id: int
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    phone_masked: Optional[str] = None
    driver_license_number: Optional[str] = None
    status: str
    organization_id: int
    transporter_name: Optional[str] = None
    language: str = "en"
    sms_enabled: bool = True
    telegram_linked: bool = False


# --------------------------------------------------------------------------- trips

class TripContainer(BaseModel):
    id: int
    container_number: str
    container_size: Optional[str] = None
    container_type: Optional[str] = None
    is_returning: bool = False


class TripTruck(BaseModel):
    id: int
    plate_number: str
    truck_type: Optional[str] = None
    has_gps_device: bool = False


class TripDocumentRequirement(BaseModel):
    document_type: ShipItemDocumentTypeEnum
    container_id: Optional[int] = None
    container_number: Optional[str] = None
    uploaded: bool
    document_id: Optional[int] = None


class TripDocument(BaseModel):
    id: int
    document_type: ShipItemDocumentTypeEnum
    container_id: Optional[int] = None
    file_ext: str
    created_at: datetime
    presigned_url: Optional[str] = None


class TripMilestone(BaseModel):
    milestone: Optional[str] = None
    occurred_at: Optional[datetime] = None
    eta: Optional[datetime] = None


class TripSummary(BaseModel):
    ship_item_id: int
    status: ShipItemStatusEnum
    ship_id: int
    tracking_number: Optional[str] = None
    origin: Optional[str] = None
    destination: Optional[str] = None
    pickup_date: Optional[datetime] = None
    delivery_date: Optional[datetime] = None
    pickup_facility: Optional[Dict[str, Any]] = None
    delivery_facility: Optional[Dict[str, Any]] = None
    truck: Optional[TripTruck] = None
    containers: List[TripContainer] = []
    required_documents: List[TripDocumentRequirement] = []
    missing_documents_count: int = 0
    ready_for_delivery: bool = False
    latest_milestone: Optional[TripMilestone] = None
    eta: Optional[datetime] = None
    allowed_actions: List[str] = []


class TripDetail(TripSummary):
    documents: List[TripDocument] = []


class TripListResponse(BaseModel):
    active: List[TripSummary]
    recent: List[TripSummary]


class TripActionResponse(BaseModel):
    status: bool = True
    message: str
    trip: TripDetail


# --------------------------------------------------------------------------- checkpoint / location

class DriverCheckpointCreate(BaseModel):
    note: str = Field(..., min_length=1, max_length=300, description='e.g. "At Galafi, waiting"')
    latitude: Optional[float] = Field(None, ge=-90, le=90)
    longitude: Optional[float] = Field(None, ge=-180, le=180)

    @model_validator(mode="after")
    def _both_or_neither(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be given together")
        return self


class DriverCheckpointResponse(BaseModel):
    status: bool = True
    message: str
    milestone_id: Optional[int] = None


class DriverLocationPoint(BaseModel):
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)
    speed_kmh: Optional[float] = Field(None, ge=0, le=250)
    accuracy_m: Optional[float] = Field(None, ge=0, le=100000)
    recorded_at: Optional[datetime] = Field(None, description="Phone timestamp (ISO 8601); defaults to now")


class DriverLocationPing(DriverLocationPoint):
    backlog: List[DriverLocationPoint] = Field(
        default_factory=list, max_length=100,
        description="Older points buffered while offline (stored together with this one)",
    )


class DriverLocationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    accepted: int
    ship_item_id: Optional[int] = None


# --------------------------------------------------------------------------- transporter side

class DriverInviteResponse(BaseModel):
    message: str
    driver_id: int
    phone_masked: Optional[str] = None
    app_url: Optional[str] = None


class DriverSessionsRevokedResponse(BaseModel):
    message: str
    driver_id: int
    revoked_refresh_tokens: int
