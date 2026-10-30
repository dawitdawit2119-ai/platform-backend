"""
Finance models: settlement ledger, payouts, fuel advances, cargo insurance, quote acceptance.
Imported at the end of src/models/models.py so Alembic sees them.

Tenant (organization_id) meaning per table:
    ShipperCreditTerms, ShipperInvoice, ShipInsurance, QuoteAcceptance -> shipper organization
    TransporterPayable, Payout, FuelAdvance, PayoutAccount             -> transporter organization
    PayoutBankBatch, PayoutProviderEvent                               -> platform-wide (no tenant)
"""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.db.session import Base  # noqa: F401
from src.domain.enums.finance import (
    BankBatchFormatEnum,
    BillingCycleEnum,
    EthiopianBankEnum,
    PayoutAccountStatusEnum,
    ProviderEventResultEnum,
    FuelAdvanceStatusEnum,
    InvoiceLineTypeEnum,
    PayableStatusEnum,
    PayoutMethodEnum,
    PayoutPurposeEnum,
    PayoutStatusEnum,
    ShipInsuranceStatusEnum,
    ShipperInvoiceStatusEnum,
)
from src.models.models import AuditMixin, TenantMixin

ZERO = Decimal("0.00")


# ---------------------------------------------------------------------------
# Shipper side
# ---------------------------------------------------------------------------
class ShipperCreditTerms(Base, AuditMixin, TenantMixin):
    """Credit terms of a shipper organization (organization_id = shipper). One row per shipper."""

    __tablename__ = "shipper_credit_terms"
    __table_args__ = (UniqueConstraint("organization_id", name="uq_shipper_credit_terms_org"),)

    credit_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # None = no limit enforced
    credit_limit: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)
    billing_cycle: Mapped[BillingCycleEnum] = mapped_column(
        SAEnum(BillingCycleEnum, native_enum=False, length=50),
        nullable=False,
        default=BillingCycleEnum.PER_SHIP,
    )
    notes: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)


class ShipperInvoice(Base, AuditMixin, TenantMixin):
    """What the shipper owes the platform (freight + returning fees + insurance premiums)."""

    __tablename__ = "shipper_invoice"

    invoice_number: Mapped[Optional[str]] = mapped_column(String(40), unique=True, nullable=True)
    billing_cycle: Mapped[BillingCycleEnum] = mapped_column(
        SAEnum(BillingCycleEnum, native_enum=False, length=50), nullable=False
    )
    ship_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=True, index=True)
    period_start: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    period_end: Mapped[Optional[date]] = mapped_column(Date, nullable=True)

    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="ETB")
    subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=ZERO)
    vat: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=ZERO)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=ZERO)  # subtotal + vat

    status: Mapped[ShipperInvoiceStatusEnum] = mapped_column(
        SAEnum(ShipperInvoiceStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=ShipperInvoiceStatusEnum.DRAFT,
        index=True,
    )
    credit_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # snapshot at issue
    issued_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    due_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True, index=True)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    overdue_notified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    reference: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)  # shipper's payment reference
    notes: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    ship: Mapped[Optional["Ship"]] = relationship("Ship")  # noqa: F821
    lines: Mapped[list["ShipperInvoiceLine"]] = relationship(
        "ShipperInvoiceLine", back_populates="invoice", order_by="ShipperInvoiceLine.id"
    )


class ShipperInvoiceLine(Base, AuditMixin):
    __tablename__ = "shipper_invoice_line"
    __table_args__ = (
        # Idempotency: a ship item's freight / returning fee and an insurance premium are billed once
        UniqueConstraint("line_type", "ship_item_id", name="uq_invoice_line_type_ship_item"),
        UniqueConstraint("line_type", "ship_insurance_id", name="uq_invoice_line_type_insurance"),
    )

    invoice_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("shipper_invoice.id"), nullable=False, index=True)
    line_type: Mapped[InvoiceLineTypeEnum] = mapped_column(
        SAEnum(InvoiceLineTypeEnum, native_enum=False, length=50), nullable=False
    )
    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False)
    ship_item_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("ship_item.id"), nullable=True)
    ship_insurance_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ship_insurance.id"), nullable=True
    )
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    vat: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=ZERO)
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    invoice: Mapped["ShipperInvoice"] = relationship("ShipperInvoice", back_populates="lines")


# ---------------------------------------------------------------------------
# Transporter side
# ---------------------------------------------------------------------------
class TransporterPayable(Base, AuditMixin, TenantMixin):
    """What the platform owes a transporter for one delivered ship item (organization_id = transporter)."""

    __tablename__ = "transporter_payable"

    ship_item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship_item.id"), nullable=False, unique=True)
    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False, index=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="ETB")

    gross_freight: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)      # ship_item.computed_price
    returning_fee: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=ZERO)
    gross_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)       # freight + returning fee

    commission_rate: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    commission_vat_rate: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    commission_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)  # informational
    commission_vat: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    # True when the commission was already collected up-front through the existing Payment flow
    commission_prepaid: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    commission_payment_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("payment.id"), nullable=True)
    commission_deducted: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=ZERO)  # incl. VAT
    fuel_advance_deducted: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=ZERO)
    # Approved claim deductions (claims_service) applied to this payable
    claim_deducted: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=ZERO, server_default=text("0")
    )
    # gross - commission_deducted - fuel_advance_deducted - claim_deducted, floored at 0
    net_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    status: Mapped[PayableStatusEnum] = mapped_column(
        SAEnum(PayableStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=PayableStatusEnum.PENDING,
        index=True,
    )
    delivered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    hold_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    sla_breached_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    payout_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("payout.id"), nullable=True, index=True)

    ship_item: Mapped["ShipItem"] = relationship("ShipItem")  # noqa: F821
    ship: Mapped["Ship"] = relationship("Ship")  # noqa: F821
    payout: Mapped[Optional["Payout"]] = relationship("Payout", back_populates="payables", foreign_keys=[payout_id])


class Payout(Base, AuditMixin, TenantMixin):
    """Money sent from the platform to a transporter (organization_id = transporter)."""

    __tablename__ = "payout"

    reference: Mapped[Optional[str]] = mapped_column(String(40), unique=True, nullable=True)
    batch_reference: Mapped[Optional[str]] = mapped_column(String(40), nullable=True, index=True)
    purpose: Mapped[PayoutPurposeEnum] = mapped_column(
        SAEnum(PayoutPurposeEnum, native_enum=False, length=50),
        nullable=False,
        default=PayoutPurposeEnum.SETTLEMENT,
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="ETB")
    method: Mapped[PayoutMethodEnum] = mapped_column(
        SAEnum(PayoutMethodEnum, native_enum=False, length=50), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(50), nullable=False, default="manual")
    provider_reference: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    destination: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)  # account / phone details
    status: Mapped[PayoutStatusEnum] = mapped_column(
        SAEnum(PayoutStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=PayoutStatusEnum.PENDING,
        index=True,
    )
    failure_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    confirmed_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    # Snapshot of payables covered (kept even if the payout fails and payables are released)
    covered_payable_ids: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    fuel_advance_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("fuel_advance.id", use_alter=True, name="fk_payout_fuel_advance"), nullable=True
    )
    # --- Payout rails ---
    # Saved account the money goes to (None for cash / mock / a CS destination override)
    payout_account_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("payout_account.id"), nullable=True, index=True
    )
    # Set when CS typed a destination instead of using a verified account (audit)
    destination_override_note: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    processing_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    submit_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    provider_status: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)  # raw provider state
    last_status_check_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status_check_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    stuck_alerted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    bank_batch_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("payout_bank_batch.id"), nullable=True, index=True
    )

    payout_account: Mapped[Optional["PayoutAccount"]] = relationship("PayoutAccount")
    payables: Mapped[list["TransporterPayable"]] = relationship(
        "TransporterPayable", back_populates="payout", foreign_keys="TransporterPayable.payout_id"
    )


class PayoutAccount(Base, AuditMixin, TenantMixin):
    """
    A transporter's saved payout destination (organization_id = transporter).

    Immutable once created: to change details the transporter adds a new account and disables the
    old one, so a verified account can never be edited into a different one. Only VERIFIED accounts
    receive payouts. At most one default per organization (partial unique index).
    """

    __tablename__ = "payout_account"
    __table_args__ = (
        Index(
            "uq_payout_account_default_per_org",
            "organization_id",
            unique=True,
            postgresql_where=text("is_default AND NOT deleted"),
        ),
        Index("ix_payout_account_org_status", "organization_id", "status"),
    )

    method: Mapped[PayoutMethodEnum] = mapped_column(
        SAEnum(PayoutMethodEnum, native_enum=False, length=50), nullable=False
    )
    bank_code: Mapped[Optional[EthiopianBankEnum]] = mapped_column(
        SAEnum(EthiopianBankEnum, native_enum=False, length=50), nullable=True
    )
    bank_name: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    account_number: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)  # bank accounts; never logged
    account_last4: Mapped[Optional[str]] = mapped_column(String(4), nullable=True)    # for masked display
    account_holder_name: Mapped[str] = mapped_column(String(255), nullable=False)
    phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)           # wallets, 2519XXXXXXXX
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    status: Mapped[PayoutAccountStatusEnum] = mapped_column(
        SAEnum(PayoutAccountStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=PayoutAccountStatusEnum.PENDING_VERIFICATION,
        index=True,
    )
    created_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    created_by_role: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)  # user type of the creator
    verified_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    verification_note: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    disabled_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    disabled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    disabled_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)


class PayoutBankBatch(Base, AuditMixin):
    """
    One bank upload file covering several bank_transfer payouts (platform-wide).
    The file is regenerated on download from the batch's frozen data, so it is byte-identical
    every time (file_sha256 proves it). Generating a batch moves its payouts to PROCESSING.
    """

    __tablename__ = "payout_bank_batch"

    batch_reference: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    file_format: Mapped[BankBatchFormatEnum] = mapped_column(
        SAEnum(BankBatchFormatEnum, native_enum=False, length=50), nullable=False
    )
    debit_bank: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="ETB")
    payout_count: Mapped[int] = mapped_column(Integer, nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    payout_ids: Mapped[list] = mapped_column(JSONB, nullable=False)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    generated_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    download_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_downloaded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_downloaded_by_user_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("user.id"), nullable=True
    )


class PayoutProviderEvent(Base, AuditMixin):
    """
    Every signature-valid provider callback. The unique (provider, nonce) doubles as the replay
    table: a re-delivered callback hits the constraint and is answered 200 "duplicate".
    """

    __tablename__ = "payout_provider_event"
    __table_args__ = (UniqueConstraint("provider", "nonce", name="uq_payout_provider_event_nonce"),)

    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    nonce: Mapped[str] = mapped_column(String(128), nullable=False)
    event_timestamp: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    payout_reference: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    payout_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("payout.id"), nullable=True, index=True)
    provider_reference: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    reported_status: Mapped[str] = mapped_column(String(50), nullable=False)
    result: Mapped[ProviderEventResultEnum] = mapped_column(
        SAEnum(ProviderEventResultEnum, native_enum=False, length=50), nullable=False
    )
    body_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)


class FuelAdvance(Base, AuditMixin, TenantMixin):
    """Cash advance to a transporter during a trip, deducted from its payable (organization_id = transporter)."""

    __tablename__ = "fuel_advance"

    ship_item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship_item.id"), nullable=False, index=True)
    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="ETB")
    requested_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    approved_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)
    max_allowed: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)  # snapshot at request
    status: Mapped[FuelAdvanceStatusEnum] = mapped_column(
        SAEnum(FuelAdvanceStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=FuelAdvanceStatusEnum.REQUESTED,
        index=True,
    )
    reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    requested_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    reviewed_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    disbursement_method: Mapped[Optional[PayoutMethodEnum]] = mapped_column(
        SAEnum(PayoutMethodEnum, native_enum=False, length=50), nullable=True
    )
    payout_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("payout.id", use_alter=True, name="fk_fuel_advance_payout"), nullable=True
    )
    disbursed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    payable_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("transporter_payable.id"), nullable=True, index=True
    )
    settled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    ship_item: Mapped["ShipItem"] = relationship("ShipItem")  # noqa: F821


# ---------------------------------------------------------------------------
# Cargo insurance
# ---------------------------------------------------------------------------
class InsuranceProduct(Base, AuditMixin):
    """Cargo insurance offered through a partner insurer (platform-wide, not tenant scoped)."""

    __tablename__ = "insurance_product"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    insurer_name: Mapped[str] = mapped_column(String(255), nullable=False)
    rate_percent: Mapped[Decimal] = mapped_column(Numeric(7, 4), nullable=False)  # % of declared value, e.g. 0.35
    min_premium: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=ZERO)
    max_declared_value: Mapped[Optional[Decimal]] = mapped_column(Numeric(14, 2), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="ETB")
    description: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    terms_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class ShipInsurance(Base, AuditMixin, TenantMixin):
    """Insurance chosen by the shipper for one ship (organization_id = shipper)."""

    __tablename__ = "ship_insurance"

    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False, index=True)
    product_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("insurance_product.id"), nullable=False)
    declared_value: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    rate_percent: Mapped[Decimal] = mapped_column(Numeric(7, 4), nullable=False)  # snapshot
    premium: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="ETB")
    status: Mapped[ShipInsuranceStatusEnum] = mapped_column(
        SAEnum(ShipInsuranceStatusEnum, native_enum=False, length=50),
        nullable=False,
        default=ShipInsuranceStatusEnum.QUOTED,
        index=True,
    )
    policy_number: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    activated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)

    product: Mapped["InsuranceProduct"] = relationship("InsuranceProduct")


# ---------------------------------------------------------------------------
# Quote acceptance (auditable click-accept)
# ---------------------------------------------------------------------------
class QuoteAcceptance(Base, AuditMixin, TenantMixin):
    """Who accepted which quote, when, from where (organization_id = shipper)."""

    __tablename__ = "quote_acceptance"

    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False, index=True)
    quote_reference: Mapped[str] = mapped_column(String(40), nullable=False)
    accepted_by_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=False)
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ip_address: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    document_hash: Mapped[str] = mapped_column(String(64), nullable=False)  # sha256 of the canonical quote
    terms_version: Mapped[str] = mapped_column(String(40), nullable=False)
    accepted_ship_item_ids: Mapped[list] = mapped_column(JSONB, nullable=False)
    quoted_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    accepted_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    quote_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)  # exactly what was hashed
