"""compliance models. Imported at the end of src/models/models.py so Alembic sees them.

Tables:
    ship_clearing_agent      - clearing agent organization assigned to a ship by the shipper
    customs_declaration      - one customs declaration (per ship, per office)
    customs_status_event     - status history + notes of a declaration
    customs_document         - declaration / release documents (S3)
    container_free_time      - detention & demurrage free time per container
    compliance_item          - expiry calendar for trucks / drivers / organizations / GPS devices
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional

from sqlalchemy import BigInteger, Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.db.session import Base  # noqa: F401
from src.domain.enums.compliance import (
    ComplianceEntityTypeEnum,
    ComplianceItemSourceEnum,
    ComplianceItemTypeEnum,
    CustomsDocumentTypeEnum,
    CustomsOfficeEnum,
    CustomsStatusEnum,
)
from src.models.models import AuditMixin


# ============================================================== clearing agent

class ShipClearingAgent(Base, AuditMixin):
    """A clearing agent organization linked to a ship by the ship's shipper. At most one active per ship."""
    __tablename__ = "ship_clearing_agent"
    __table_args__ = (
        Index(
            "uq_ship_clearing_agent_active",
            "ship_id",
            unique=True,
            postgresql_where=text("active AND NOT deleted"),
        ),
    )

    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False, index=True)
    clearing_agent_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=False, index=True)
    assigned_by: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    unassigned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    unassigned_by: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)

    ship = relationship("Ship", foreign_keys=[ship_id])
    clearing_agent = relationship("Organization", foreign_keys=[clearing_agent_id])


# ============================================================== customs

class CustomsDeclaration(Base, AuditMixin):
    __tablename__ = "customs_declaration"

    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False, index=True)
    # Clearing agent organization that opened / manages the declaration
    clearing_agent_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=True, index=True)
    declaration_number: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, index=True)
    customs_office: Mapped[CustomsOfficeEnum] = mapped_column(
        SAEnum(CustomsOfficeEnum, native_enum=False, length=50), nullable=False
    )
    status: Mapped[CustomsStatusEnum] = mapped_column(
        SAEnum(CustomsStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=CustomsStatusEnum.NOT_STARTED,
    )
    duty_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    duty_currency: Mapped[str] = mapped_column(String(3), nullable=False, default="ETB")
    status_changed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    released_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    events: Mapped[List["CustomsStatusEvent"]] = relationship(
        "CustomsStatusEvent", back_populates="declaration", order_by="CustomsStatusEvent.occurred_at"
    )
    documents: Mapped[List["CustomsDocument"]] = relationship("CustomsDocument", back_populates="declaration")


class CustomsStatusEvent(Base, AuditMixin):
    """Status change (from_status -> to_status) or a plain note (to_status NULL)."""
    __tablename__ = "customs_status_event"

    declaration_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("customs_declaration.id"), nullable=False, index=True)
    from_status: Mapped[Optional[CustomsStatusEnum]] = mapped_column(
        SAEnum(CustomsStatusEnum, native_enum=False, length=50), nullable=True
    )
    to_status: Mapped[Optional[CustomsStatusEnum]] = mapped_column(
        SAEnum(CustomsStatusEnum, native_enum=False, length=50), nullable=True
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    actor_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    actor_organization_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    declaration: Mapped["CustomsDeclaration"] = relationship("CustomsDeclaration", back_populates="events")


class CustomsDocument(Base, AuditMixin):
    __tablename__ = "customs_document"

    declaration_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("customs_declaration.id"), nullable=False, index=True)
    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False, index=True)
    document_type: Mapped[CustomsDocumentTypeEnum] = mapped_column(
        SAEnum(CustomsDocumentTypeEnum, native_enum=False, length=50), nullable=False
    )
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    file_ext: Mapped[str] = mapped_column(String(10), nullable=False)
    original_filename: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    uploaded_by: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    uploaded_by_organization_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=True)

    declaration: Mapped["CustomsDeclaration"] = relationship("CustomsDeclaration", back_populates="documents")


# ============================================================== detention & demurrage

class ContainerFreeTime(Base, AuditMixin):
    """
    Free time granted by the shipping line for one container.

    Port demurrage clock:  discharge_date (vessel discharge at Djibouti) -> gate_out_at (or now)
    Detention clock:       gate_out_at -> empty_returned_at (or now); only for returning containers.

    Rate tiers JSON: [{"from_day": 1, "to_day": 7, "daily_rate": "20"}, {"from_day": 8, "to_day": null, "daily_rate": "40"}]
    where day 1 is the first chargeable day after free time.
    """
    __tablename__ = "container_free_time"

    container_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("container.id"), nullable=False, unique=True)
    ship_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=True, index=True)
    shipping_line: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    discharge_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    port_free_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    detention_free_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    port_rate_tiers: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    detention_rate_tiers: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    gate_out_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    empty_returned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # Debounce for the daily demurrage_check job (local calendar date of the last warning)
    last_warning_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    last_warning_kind: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)

    container = relationship("Container", foreign_keys=[container_id])


# ============================================================== compliance calendar

class ComplianceItem(Base, AuditMixin):
    __tablename__ = "compliance_item"
    __table_args__ = (
        Index("ix_compliance_item_org_expires", "organization_id", "expires_at"),
        Index("ix_compliance_item_entity", "entity_type", "entity_id"),
    )

    entity_type: Mapped[ComplianceEntityTypeEnum] = mapped_column(
        SAEnum(ComplianceEntityTypeEnum, native_enum=False, length=50), nullable=False
    )
    entity_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=False)
    item_type: Mapped[ComplianceItemTypeEnum] = mapped_column(
        SAEnum(ComplianceItemTypeEnum, native_enum=False, length=50), nullable=False
    )
    title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    reference_number: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    document_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("document.id"), nullable=True)
    source: Mapped[ComplianceItemSourceEnum] = mapped_column(
        SAEnum(ComplianceItemSourceEnum, native_enum=False, length=50),
        nullable=False,
        default=ComplianceItemSourceEnum.MANUAL,
    )
    # "document:<id>" / "gps_device:<id>" for synced rows (idempotent sync); NULL for manual rows
    source_ref: Mapped[Optional[str]] = mapped_column(String(100), nullable=True, unique=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # {"30": "<iso ts>", "7": "...", "1": "...", "expired": "..."}; reset when expires_at changes
    last_reminded_at: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
