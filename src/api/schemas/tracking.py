from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.tracking import (
    AlertSeverityEnum,
    EtaMethodEnum,
    GeofenceTypeEnum,
    MilestoneSourceEnum,
    MilestoneTypeEnum,
    TruckAlertTypeEnum,
)


class LatLngIn(BaseModel):
    latitude: float = Field(..., ge=-90, le=90)
    longitude: float = Field(..., ge=-180, le=180)


# --- Geofences ---

class GeofenceCreate(BaseModel):
    name: str = Field(..., max_length=255)
    code: Optional[str] = Field(None, max_length=64)
    type: GeofenceTypeEnum
    latitude: Optional[float] = Field(None, ge=-90, le=90)
    longitude: Optional[float] = Field(None, ge=-180, le=180)
    radius_m: Optional[int] = Field(None, gt=0, le=100_000)
    polygon: Optional[List[LatLngIn]] = Field(None, description="Ring of points; closed automatically")
    organization_id: Optional[int] = Field(None, description="Set for a customer's own warehouse")
    active: bool = True
    is_approximate: bool = False
    notes: Optional[str] = Field(None, max_length=500)

    @model_validator(mode="after")
    def check_shape(self):
        if self.polygon:
            if len(self.polygon) < 3:
                raise ValueError("polygon needs at least 3 points")
        elif self.latitude is None or self.longitude is None or not self.radius_m:
            raise ValueError("provide either polygon, or latitude + longitude + radius_m")
        return self


class GeofenceUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=255)
    code: Optional[str] = Field(None, max_length=64)
    type: Optional[GeofenceTypeEnum] = None
    latitude: Optional[float] = Field(None, ge=-90, le=90)
    longitude: Optional[float] = Field(None, ge=-180, le=180)
    radius_m: Optional[int] = Field(None, gt=0, le=100_000)
    polygon: Optional[List[LatLngIn]] = None
    clear_polygon: bool = False
    organization_id: Optional[int] = None
    active: Optional[bool] = None
    is_approximate: Optional[bool] = None
    notes: Optional[str] = Field(None, max_length=500)


class GeofenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: Optional[str] = None
    name: str
    type: GeofenceTypeEnum
    latitude: float
    longitude: float
    radius_m: Optional[int] = None
    polygon: Optional[List[LatLngIn]] = None
    organization_id: Optional[int] = None
    active: bool
    is_approximate: bool
    notes: Optional[str] = None
    created_at: datetime
    updated_at: datetime


# --- Milestones ---

class MilestoneResponse(BaseModel):
    id: int
    ship_id: int
    ship_item_id: int
    truck_id: Optional[int] = None
    geofence_id: Optional[int] = None
    geofence_name: Optional[str] = None
    geofence_type: Optional[GeofenceTypeEnum] = None
    type: MilestoneTypeEnum
    source: MilestoneSourceEnum
    occurred_at: datetime
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    note: Optional[str] = None


class ManualMilestoneCreate(BaseModel):
    ship_item_id: int
    type: MilestoneTypeEnum = MilestoneTypeEnum.MANUAL
    occurred_at: Optional[datetime] = None
    geofence_id: Optional[int] = None
    latitude: Optional[float] = Field(None, ge=-90, le=90)
    longitude: Optional[float] = Field(None, ge=-180, le=180)
    note: Optional[str] = Field(None, max_length=500)


# --- ETA ---

class ShipItemEtaResponse(BaseModel):
    ship_item_id: int
    status: ShipItemStatusEnum
    eta: Optional[datetime] = None
    computed_at: Optional[datetime] = None
    method: Optional[EtaMethodEnum] = None
    confidence: Optional[float] = None
    remaining_km: Optional[float] = None
    speed_kmh: Optional[float] = None
    delivery_date: Optional[datetime] = None
    late: Optional[bool] = None


# --- Alerts ---

class TruckAlertResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    truck_id: Optional[int] = None
    ship_item_id: Optional[int] = None
    ship_id: Optional[int] = None
    transporter_id: Optional[int] = None
    driver_id: Optional[int] = None
    type: TruckAlertTypeEnum
    severity: AlertSeverityEnum
    started_at: datetime
    resolved_at: Optional[datetime] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    details: Optional[Dict[str, Any]] = None
    acknowledged_by: Optional[int] = None
    acknowledged_at: Optional[datetime] = None
    acknowledgement_note: Optional[str] = None


class AlertAcknowledgeRequest(BaseModel):
    note: Optional[str] = Field(None, max_length=500)


# --- Scorecards ---

class DriverTripScoreResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ship_item_id: int
    ship_id: int
    driver_id: int
    truck_id: Optional[int] = None
    transporter_id: int
    trip_started_at: Optional[datetime] = None
    trip_ended_at: Optional[datetime] = None
    total_km: float
    on_time: Optional[bool] = None
    metrics: Dict[str, Any]
    score: float
    computed_at: datetime


class DriverScorecardSummary(BaseModel):
    driver_id: int
    driver_name: Optional[str] = None
    transporter_id: int
    trips: int
    average_score: float
    total_km: float
    on_time_rate: Optional[float] = None
    speeding_events: int
    harsh_events: int
    long_unplanned_stops: int
    last_computed_at: Optional[datetime] = None


# --- Public timeline (no prices, no phone numbers, no coordinates) ---

class PublicMilestone(BaseModel):
    type: MilestoneTypeEnum
    place: Optional[str] = None
    place_type: Optional[GeofenceTypeEnum] = None
    occurred_at: datetime


class PublicTimelineItem(BaseModel):
    item_number: int
    status: ShipItemStatusEnum
    container_numbers: List[str] = []
    eta: Optional[datetime] = None
    eta_confidence: Optional[float] = None
    milestones: List[PublicMilestone] = []


class PublicTimelineResponse(BaseModel):
    tracking_number: str
    status: ShipStatusEnum
    origin: Optional[str] = None
    destination: Optional[str] = None
    delivery_date: Optional[datetime] = None
    items: List[PublicTimelineItem] = []
