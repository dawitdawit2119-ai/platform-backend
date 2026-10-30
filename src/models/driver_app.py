"""driver_app models. Imported at the end of src/models/models.py so Alembic sees them.

Drivers are not users: they authenticate with phone + SMS code and get their own token
type ("driver_access") and their own refresh-token table.
"""
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    DOUBLE_PRECISION,
    BigInteger,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.core.db.session import Base
from src.models.models import AuditMixin, TenantMixin


class DriverAppAccount(Base, AuditMixin):
    """Per-driver app state (one row per driver, created on first invite / login)."""
    __tablename__ = "driver_app_account"

    driver_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("driver.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    # Access tokens issued before this instant are rejected ("sign out everywhere").
    tokens_valid_after: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    invited_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    invited_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)


class DriverLoginChallenge(Base, AuditMixin):
    """One SMS login code. Only an HMAC of the code is stored (column name is redacted in audit_log)."""
    __tablename__ = "driver_login_challenge"
    __table_args__ = (
        Index("ix_driver_login_challenge_phone_created", "phone_hash", "created_at"),
    )

    driver_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("driver.id", ondelete="CASCADE"), nullable=False, index=True
    )
    phone_hash: Mapped[str] = mapped_column(String(64), nullable=False)   # HMAC of the E.164 phone
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    consumed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    invalidated_reason: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class DriverRefreshToken(Base, AuditMixin):
    """Server-side record of every driver refresh token (rotation + reuse detection).
    Mirrors auth_refresh_token, keyed by driver instead of user."""
    __tablename__ = "driver_refresh_token"

    jti: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    driver_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("driver.id", ondelete="CASCADE"), nullable=False, index=True
    )
    family_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_reason: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    replaced_by: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class DriverLocationPing(Base, AuditMixin, TenantMixin):
    """Phone GPS ping from the driver app (for trucks without a GPS device).
    organization_id = the driver's transporter. Written with Core inserts (no audit_log rows)."""
    __tablename__ = "driver_location_ping"
    __table_args__ = (
        Index("ix_driver_location_ping_driver_recorded", "driver_id", "recorded_at"),
        Index("ix_driver_location_ping_driver_created", "driver_id", "created_at"),  # rate limit lookup
        Index("ix_driver_location_ping_item_recorded", "ship_item_id", "recorded_at"),
    )

    driver_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("driver.id", ondelete="CASCADE"), nullable=False)
    ship_item_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("ship_item.id"), nullable=True)
    truck_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("truck.id"), nullable=True)
    latitude: Mapped[float] = mapped_column(DOUBLE_PRECISION, nullable=False)
    longitude: Mapped[float] = mapped_column(DOUBLE_PRECISION, nullable=False)
    speed_kmh: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    accuracy_m: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)  # phone timestamp


class DriverActionLog(Base, AuditMixin):
    """Who-did-what for ship item lifecycle actions done from the driver app
    (picked up, checkpoint, document upload, delivered)."""
    __tablename__ = "driver_action_log"
    __table_args__ = (
        Index("ix_driver_action_log_item_created", "ship_item_id", "created_at"),
    )

    driver_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("driver.id", ondelete="CASCADE"), nullable=False, index=True)
    organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=False)
    ship_item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship_item.id"), nullable=False)
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    milestone_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("shipment_milestone.id"), nullable=True)
    ship_item_document_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ship_item_document.id"), nullable=True
    )
    latitude: Mapped[Optional[float]] = mapped_column(DOUBLE_PRECISION, nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(DOUBLE_PRECISION, nullable=True)
    note: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    details: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
