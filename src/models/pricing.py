"""pricing models. Imported at the end of src/models/models.py so Alembic sees them."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import List, Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.db.session import Base  # noqa: F401
from src.domain.enums.container import ContainerSizeEnum
from src.domain.enums.location import LocationEnum
from src.domain.enums.pricing import (
    ContractPriceUnitEnum,
    ContractRateStatusEnum,
    LoadOfferPriceSourceEnum,
    LoadOfferStatusEnum,
)
from src.models.models import AuditMixin


class ContractRate(Base, AuditMixin):
    """Negotiated price for a large shipper on a route. Preferred over market quotes."""
    __tablename__ = "contract_rate"
    __table_args__ = (
        Index("ix_contract_rate_lookup", "shipper_id", "origin", "destination", "container_size", "status"),
    )

    shipper_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=False, index=True)
    # Optional: the contract is with a specific transporter
    transporter_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=True, index=True)

    origin: Mapped[LocationEnum] = mapped_column(SAEnum(LocationEnum, native_enum=False, length=100), nullable=False)
    destination: Mapped[LocationEnum] = mapped_column(SAEnum(LocationEnum, native_enum=False, length=100), nullable=False)
    container_size: Mapped[ContainerSizeEnum] = mapped_column(
        SAEnum(ContainerSizeEnum, native_enum=False, length=50), nullable=False
    )

    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    price_unit: Mapped[ContractPriceUnitEnum] = mapped_column(
        SAEnum(ContractPriceUnitEnum, native_enum=False, length=50),
        nullable=False,
        default=ContractPriceUnitEnum.PER_LOAD,
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="ETB")

    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_to: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    monthly_volume_commitment: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)  # containers / month

    status: Mapped[ContractRateStatusEnum] = mapped_column(
        SAEnum(ContractRateStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=ContractRateStatusEnum.DRAFT,
    )
    notes: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)

    shipper: Mapped["Organization"] = relationship("Organization", foreign_keys=[shipper_id])  # noqa: F821
    transporter: Mapped[Optional["Organization"]] = relationship("Organization", foreign_keys=[transporter_id])  # noqa: F821


class LoadOfferContainer(Base, AuditMixin):
    __tablename__ = "load_offer_container"
    __table_args__ = (UniqueConstraint("load_offer_id", "container_id", name="uq_load_offer_container"),)

    load_offer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("load_offer.id"), nullable=False, index=True)
    container_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("container.id"), nullable=False, index=True)


class LoadOffer(Base, AuditMixin):
    """
    A load (1 truck: one 40ft or up to two 20ft containers) pushed to a transporter.
    Offers that share a `group_key` compete for the same containers: first to accept wins.
    """
    __tablename__ = "load_offer"
    __table_args__ = (
        Index("ix_load_offer_status_expires", "status", "expires_at"),
        Index("ix_load_offer_transporter_status", "transporter_id", "status"),
    )

    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False, index=True)
    transporter_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=False)
    group_key: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    round: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    score: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 4), nullable=True)

    offered_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)       # transport price (incl. fuel), excl. returning fee
    returning_price: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="ETB")
    price_source: Mapped[LoadOfferPriceSourceEnum] = mapped_column(
        SAEnum(LoadOfferPriceSourceEnum, native_enum=False, length=50),
        nullable=False,
        default=LoadOfferPriceSourceEnum.QUOTE,
    )
    contract_rate_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("contract_rate.id"), nullable=True)

    status: Mapped[LoadOfferStatusEnum] = mapped_column(
        SAEnum(LoadOfferStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=LoadOfferStatusEnum.OFFERED,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    responded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    decline_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    ship_item_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("ship_item.id"), nullable=True)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    ranking_details: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)  # why this transporter was ranked here

    ship: Mapped["Ship"] = relationship("Ship")  # noqa: F821
    transporter: Mapped["Organization"] = relationship("Organization", foreign_keys=[transporter_id])  # noqa: F821
    contract_rate: Mapped[Optional["ContractRate"]] = relationship("ContractRate")
    containers: Mapped[List["Container"]] = relationship("Container", secondary="load_offer_container")  # noqa: F821
