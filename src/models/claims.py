"""
claims models: incidents (with attachments), damage/loss claims and shipment templates.
Imported at the end of src/models/models.py so Alembic sees them.

Organization meaning per table:
    Incident        -> no tenant column; shipper_organization_id / transporter_organization_id / reported_by_organization_id
    Claim           -> claimant_organization_id (usually the shipper), against_organization_id (transporter, nullable)
    ShipTemplate    -> organization_id (TenantMixin) = shipper organization
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import DOUBLE_PRECISION, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.db.session import Base  # noqa: F401
from src.domain.enums.claims import (
    ClaimAgainstPartyEnum,
    ClaimStatusEnum,
    ClaimTypeEnum,
    IncidentSeverityEnum,
    IncidentStatusEnum,
    IncidentTypeEnum,
)
from src.domain.enums.location import LocationEnum
from src.models.models import AuditMixin, TenantMixin


# ---------------------------------------------------------------------------
# Incidents
# ---------------------------------------------------------------------------
class Incident(Base, AuditMixin):
    __tablename__ = "incident"
    __table_args__ = (
        Index("ix_incident_ship_occurred", "ship_id", "occurred_at"),
        Index("ix_incident_transporter_status", "transporter_organization_id", "status"),
        Index("ix_incident_shipper_status", "shipper_organization_id", "status"),
    )

    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False)
    ship_item_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("ship_item.id"), nullable=True, index=True)
    container_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("container.id"), nullable=True)
    truck_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("truck.id"), nullable=True)
    driver_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("driver.id"), nullable=True)
    # Denormalised parties (snapshot at report time) for fast, explicit access checks
    shipper_organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=False)
    transporter_organization_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("organization.id"), nullable=True
    )
    # Set when the incident was raised from a GPS alert (one incident per alert)
    truck_alert_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("truck_alert.id"), nullable=True, unique=True
    )

    type: Mapped[IncidentTypeEnum] = mapped_column(
        SAEnum(IncidentTypeEnum, native_enum=False, length=50), nullable=False
    )
    severity: Mapped[IncidentSeverityEnum] = mapped_column(
        SAEnum(IncidentSeverityEnum, native_enum=False, length=20), nullable=False,
        default=IncidentSeverityEnum.MEDIUM,
    )
    status: Mapped[IncidentStatusEnum] = mapped_column(
        SAEnum(IncidentStatusEnum, native_enum=False, length=20), nullable=False,
        default=IncidentStatusEnum.OPEN, index=True,
    )
    title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    description: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    latitude: Mapped[Optional[float]] = mapped_column(DOUBLE_PRECISION, nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(DOUBLE_PRECISION, nullable=True)
    location_description: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    reported_by_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=False)
    reported_by_organization_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("organization.id"), nullable=True
    )
    reported_by_role: Mapped[str] = mapped_column(String(50), nullable=False)

    resolution_note: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    milestone_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)  # shipment_milestone.id

    attachments: Mapped[list["IncidentAttachment"]] = relationship(
        "IncidentAttachment", back_populates="incident",
        primaryjoin="and_(IncidentAttachment.incident_id == Incident.id, IncidentAttachment.deleted.is_(False))",
        order_by="IncidentAttachment.id", viewonly=True,
    )


class IncidentAttachment(Base, AuditMixin):
    """Photo / document for an incident, stored in S3 (file_path = object key)."""
    __tablename__ = "incident_attachment"

    incident_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("incident.id"), nullable=False, index=True)
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    file_ext: Mapped[str] = mapped_column(String(10), nullable=False)
    file_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    content_type: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    description: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    uploaded_by_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=False)
    uploaded_by_organization_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("organization.id"), nullable=True
    )

    incident: Mapped["Incident"] = relationship("Incident", foreign_keys=[incident_id])


# ---------------------------------------------------------------------------
# Claims
# ---------------------------------------------------------------------------
class Claim(Base, AuditMixin):
    __tablename__ = "claim"
    __table_args__ = (
        Index("ix_claim_claimant_status", "claimant_organization_id", "status"),
        Index("ix_claim_against_status", "against_organization_id", "status"),
        Index("ix_claim_ship_item_status", "ship_item_id", "status"),
    )

    claim_number: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    incident_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("incident.id"), nullable=False, index=True)
    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False, index=True)
    ship_item_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("ship_item.id"), nullable=True)

    claimant_organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=False)
    against_party: Mapped[ClaimAgainstPartyEnum] = mapped_column(
        SAEnum(ClaimAgainstPartyEnum, native_enum=False, length=20), nullable=False
    )
    against_organization_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("organization.id"), nullable=True
    )
    ship_insurance_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ship_insurance.id"), nullable=True, index=True
    )

    claim_type: Mapped[ClaimTypeEnum] = mapped_column(
        SAEnum(ClaimTypeEnum, native_enum=False, length=30), nullable=False
    )
    description: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    claimed_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="ETB")
    approved_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)

    status: Mapped[ClaimStatusEnum] = mapped_column(
        SAEnum(ClaimStatusEnum, native_enum=False, length=20), nullable=False,
        default=ClaimStatusEnum.DRAFT, index=True,
    )
    created_by_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=False)
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    review_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)
    decided_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    settled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    settled_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    settlement_reference: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # --- Transporter payable interaction (claims against a transporter) ---
    payable_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("transporter_payable.id"), nullable=True, index=True
    )
    # True only when THIS claim put the payable on hold (so only those holds are released)
    payable_hold_applied: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # Amount to deduct from the transporter's payable (set on approval); applied by the finance flow
    deduction_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)
    deduction_applied_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    incident: Mapped["Incident"] = relationship("Incident", foreign_keys=[incident_id])


# ---------------------------------------------------------------------------
# Shipment templates (repeat bookings on regular routes)
# ---------------------------------------------------------------------------
class ShipTemplate(Base, AuditMixin, TenantMixin):
    __tablename__ = "ship_template"
    __table_args__ = (
        Index(
            "uq_ship_template_org_name",
            "organization_id", "name",
            unique=True,
            postgresql_where=text("NOT deleted"),
        ),
    )

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    origin: Mapped[LocationEnum] = mapped_column(SAEnum(LocationEnum, native_enum=False, length=100), nullable=False)
    destination: Mapped[LocationEnum] = mapped_column(
        SAEnum(LocationEnum, native_enum=False, length=100), nullable=False
    )
    pickup_facility: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    delivery_facility: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    shipment_details: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    # [{container_size, container_type, gross_weight, gross_weight_unit, tare_weight, is_returning,
    #   recommended_truck_type, container_details, return_location_info, sequencing_priority, quantity}]
    container_specs: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    default_clearing_agent_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("organization.id"), nullable=True
    )
    default_insurance_product_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("insurance_product.id"), nullable=True
    )
    notes: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    use_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    created_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    source_ship_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=True)
