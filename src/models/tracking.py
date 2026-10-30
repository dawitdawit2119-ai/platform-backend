"""tracking models. Imported at the end of src/models/models.py so Alembic sees them."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from geoalchemy2 import Geometry
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import DOUBLE_PRECISION, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.core.db.session import Base  # noqa: F401
from src.domain.enums.tracking import (
    AlertSeverityEnum,
    EtaMethodEnum,
    GeofenceTypeEnum,
    MilestoneSourceEnum,
    MilestoneTypeEnum,
    TruckAlertTypeEnum,
)
from src.models.models import AuditMixin


class Geofence(Base, AuditMixin):
    """
    A named area on the corridor (port, border, dry port, ...) or a customer warehouse.
    Either `area` (polygon) is set, or the fence is the circle `center` + `radius_m`.
    `center` is always set (polygon centroid for polygons) and is used for the corridor line.
    """
    __tablename__ = "geofence"

    code: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    type: Mapped[GeofenceTypeEnum] = mapped_column(
        SAEnum(GeofenceTypeEnum, native_enum=False, length=50), nullable=False
    )
    area: Mapped[Optional[Any]] = mapped_column(Geometry("POLYGON", srid=4326), nullable=True)
    center: Mapped[Any] = mapped_column(Geometry("POINT", srid=4326), nullable=False)
    latitude: Mapped[float] = mapped_column(DOUBLE_PRECISION, nullable=False)   # center, for responses
    longitude: Mapped[float] = mapped_column(DOUBLE_PRECISION, nullable=False)
    radius_m: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # NULL = platform-wide fence; set = a customer's (shipper's) own warehouse
    organization_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("organization.id"), nullable=True, index=True
    )
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_approximate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    # geoalchemy2 creates GiST indexes for `area` and `center` automatically (spatial_index=True).
    # ST_DWithin on geography also wants: CREATE INDEX ix_geofence_center_geog ON geofence USING gist ((center::geography));


class ShipmentMilestone(Base, AuditMixin):
    __tablename__ = "shipment_milestone"
    __table_args__ = (
        # Idempotency: the same event for the same item is recorded once
        UniqueConstraint("ship_item_id", "type", "geofence_id", "occurred_at", name="uq_shipment_milestone_event"),
        Index("ix_shipment_milestone_ship_occurred", "ship_id", "occurred_at"),
        Index("ix_shipment_milestone_item_occurred", "ship_item_id", "occurred_at"),
    )

    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False)
    ship_item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship_item.id"), nullable=False)
    truck_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("truck.id"), nullable=True)
    geofence_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("geofence.id"), nullable=True)
    type: Mapped[MilestoneTypeEnum] = mapped_column(
        SAEnum(MilestoneTypeEnum, native_enum=False, length=50), nullable=False
    )
    source: Mapped[MilestoneSourceEnum] = mapped_column(
        SAEnum(MilestoneSourceEnum, native_enum=False, length=20), nullable=False
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    latitude: Mapped[Optional[float]] = mapped_column(DOUBLE_PRECISION, nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(DOUBLE_PRECISION, nullable=True)
    location_log_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    note: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    created_by: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)


class TruckTrackingState(Base):
    """
    Per-truck processing cursor + detector state for the GPS pipeline (one row per truck).
    Written with set-based upserts (no ORM flush, so no audit-log rows per GPS run).
    """
    __tablename__ = "truck_tracking_state"

    truck_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("truck.id"), primary_key=True)
    ship_item_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("ship_item.id"), nullable=True)
    last_location_log_id: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)   # cursor
    last_gps_time: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_latitude: Mapped[Optional[float]] = mapped_column(DOUBLE_PRECISION, nullable=True)
    last_longitude: Mapped[Optional[float]] = mapped_column(DOUBLE_PRECISION, nullable=True)
    # Geofence state
    current_geofence_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("geofence.id"), nullable=True)
    geofence_entered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    outside_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    outside_since: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    outside_latitude: Mapped[Optional[float]] = mapped_column(DOUBLE_PRECISION, nullable=True)
    outside_longitude: Mapped[Optional[float]] = mapped_column(DOUBLE_PRECISION, nullable=True)
    # Stop detector
    stationary_since: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    stationary_latitude: Mapped[Optional[float]] = mapped_column(DOUBLE_PRECISION, nullable=True)
    stationary_longitude: Mapped[Optional[float]] = mapped_column(DOUBLE_PRECISION, nullable=True)
    stationary_in_geofence: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Deviation detector
    off_corridor_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    off_corridor_since: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # When the pipeline first saw the current ship item on this truck (GPS-offline grace / "no data since start")
    trip_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)


class ShipItemEta(Base, AuditMixin):
    __tablename__ = "ship_item_eta"

    ship_item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship_item.id"), nullable=False, unique=True)
    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False, index=True)
    eta: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    method: Mapped[EtaMethodEnum] = mapped_column(
        SAEnum(EtaMethodEnum, native_enum=False, length=50), nullable=False
    )
    confidence: Mapped[float] = mapped_column(Float, nullable=False)           # 0..1
    remaining_km: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    speed_kmh: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    details: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)


class TruckAlert(Base, AuditMixin):
    __tablename__ = "truck_alert"
    __table_args__ = (
        Index("ix_truck_alert_item_type_started", "ship_item_id", "type", "started_at"),
        Index("ix_truck_alert_transporter_started", "transporter_id", "started_at"),
        Index("ix_truck_alert_open", "resolved_at", postgresql_where=text("resolved_at IS NULL")),
    )

    truck_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("truck.id"), nullable=True, index=True)
    ship_item_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("ship_item.id"), nullable=True)
    ship_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=True)
    transporter_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=True)
    driver_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("driver.id"), nullable=True)
    type: Mapped[TruckAlertTypeEnum] = mapped_column(
        SAEnum(TruckAlertTypeEnum, native_enum=False, length=50), nullable=False
    )
    severity: Mapped[AlertSeverityEnum] = mapped_column(
        SAEnum(AlertSeverityEnum, native_enum=False, length=20), nullable=False
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    latitude: Mapped[Optional[float]] = mapped_column(DOUBLE_PRECISION, nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(DOUBLE_PRECISION, nullable=True)
    details: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    acknowledged_by: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    acknowledged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledgement_note: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)


class DriverTripScore(Base, AuditMixin):
    __tablename__ = "driver_trip_score"
    __table_args__ = (
        Index("ix_driver_trip_score_driver_computed", "driver_id", "computed_at"),
        Index("ix_driver_trip_score_transporter", "transporter_id"),
    )

    ship_item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship_item.id"), nullable=False, unique=True)
    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False)
    driver_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("driver.id"), nullable=False)
    truck_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("truck.id"), nullable=True)
    transporter_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=False)
    trip_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    trip_ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    total_km: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    on_time: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    metrics: Mapped[dict] = mapped_column(JSONB, nullable=False)
    score: Mapped[float] = mapped_column(Float, nullable=False)        # 0..100
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
