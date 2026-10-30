from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from src.api.schemas.generic import PaginatedResponse
from src.domain.enums.finance import (
    BillingCycleEnum,
    FuelAdvanceStatusEnum,
    InvoiceLineTypeEnum,
    PayableStatusEnum,
    PayoutMethodEnum,
    PayoutPurposeEnum,
    PayoutStatusEnum,
    ShipInsuranceStatusEnum,
    ShipperInvoiceStatusEnum,
)

Money = Decimal


class _ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------------------
# Credit terms
# ---------------------------------------------------------------------------
class CreditTermsUpsert(BaseModel):
    credit_days: int = Field(0, ge=0, le=180)
    credit_limit: Optional[Money] = Field(None, ge=0, description="null = no limit enforced")
    billing_cycle: BillingCycleEnum = BillingCycleEnum.PER_SHIP
    notes: Optional[str] = Field(None, max_length=500)


class CreditTermsResponse(BaseModel):
    shipper_id: int
    credit_days: int
    credit_limit: Optional[Money]
    billing_cycle: BillingCycleEnum
    outstanding: Money
    available_credit: Optional[Money]


# ---------------------------------------------------------------------------
# Invoices
# ---------------------------------------------------------------------------
class InvoiceLineResponse(_ORM):
    id: int
    line_type: InvoiceLineTypeEnum
    ship_id: int
    ship_item_id: Optional[int]
    ship_insurance_id: Optional[int]
    description: str
    amount: Money
    vat: Money
    total: Money


class InvoiceResponse(_ORM):
    id: int
    organization_id: int
    invoice_number: Optional[str]
    billing_cycle: BillingCycleEnum
    ship_id: Optional[int]
    period_start: Optional[date]
    period_end: Optional[date]
    currency: str
    subtotal: Money
    vat: Money
    amount: Money
    status: ShipperInvoiceStatusEnum
    credit_days: int
    issued_at: Optional[datetime]
    due_date: Optional[date]
    paid_at: Optional[datetime]
    reference: Optional[str]
    created_at: datetime


class InvoiceDetailResponse(InvoiceResponse):
    lines: List[InvoiceLineResponse] = []


class InvoicePaginatedResponse(PaginatedResponse):
    items: List[InvoiceResponse]


class InvoiceMarkPaid(BaseModel):
    reference: str = Field(..., min_length=1, max_length=255, description="Bank slip / transfer reference")
    paid_at: Optional[datetime] = None


# ---------------------------------------------------------------------------
# Payables
# ---------------------------------------------------------------------------
class PayableResponse(_ORM):
    id: int
    organization_id: int
    ship_item_id: int
    ship_id: int
    currency: str
    gross_freight: Money
    returning_fee: Money
    gross_amount: Money
    commission_rate: Decimal
    commission_vat_rate: Decimal
    commission_amount: Money
    commission_vat: Money
    commission_prepaid: bool
    commission_payment_id: Optional[int]
    commission_deducted: Money
    fuel_advance_deducted: Money
    net_amount: Money
    status: PayableStatusEnum
    delivered_at: datetime
    due_at: datetime
    approved_at: Optional[datetime]
    hold_reason: Optional[str]
    sla_breached_at: Optional[datetime]
    paid_at: Optional[datetime]
    payout_id: Optional[int]


class PayablePaginatedResponse(PaginatedResponse):
    items: List[PayableResponse]


class HoldRequest(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)


# ---------------------------------------------------------------------------
# Payouts
# ---------------------------------------------------------------------------
class PayoutCreate(BaseModel):
    payable_ids: List[int] = Field(..., min_length=1, max_length=500)
    method: PayoutMethodEnum
    provider: Optional[str] = Field(None, description="manual | mock; default FINANCE_PAYOUT_PROVIDER")
    destination: Optional[Dict[str, Any]] = Field(None, description="Account / phone details for the transfer")


class PayoutMarkSent(BaseModel):
    provider_reference: str = Field(..., min_length=1, max_length=255)


class PayoutMarkFailed(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)


class PayoutResponse(_ORM):
    id: int
    organization_id: int
    reference: Optional[str]
    batch_reference: Optional[str]
    purpose: PayoutPurposeEnum
    amount: Money
    currency: str
    method: PayoutMethodEnum
    provider: str
    provider_reference: Optional[str]
    destination: Optional[Dict[str, Any]]
    status: PayoutStatusEnum
    failure_reason: Optional[str]
    sent_at: Optional[datetime]
    failed_at: Optional[datetime]
    covered_payable_ids: Optional[List[int]]
    fuel_advance_id: Optional[int]
    created_at: datetime


class PayoutPaginatedResponse(PaginatedResponse):
    items: List[PayoutResponse]


# ---------------------------------------------------------------------------
# Fuel advances
# ---------------------------------------------------------------------------
class FuelAdvanceCreate(BaseModel):
    ship_item_id: int
    amount: Money = Field(..., gt=0)
    reason: Optional[str] = Field(None, max_length=500)


class FuelAdvanceApprove(BaseModel):
    approved_amount: Optional[Money] = Field(None, gt=0, description="Defaults to the requested amount")


class FuelAdvanceReject(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)


class FuelAdvanceDisburse(BaseModel):
    method: PayoutMethodEnum
    provider: Optional[str] = None
    destination: Optional[Dict[str, Any]] = None


class FuelAdvanceResponse(_ORM):
    id: int
    organization_id: int
    ship_item_id: int
    ship_id: int
    currency: str
    requested_amount: Money
    approved_amount: Optional[Money]
    max_allowed: Money
    status: FuelAdvanceStatusEnum
    reason: Optional[str]
    rejection_reason: Optional[str]
    reviewed_at: Optional[datetime]
    disbursement_method: Optional[PayoutMethodEnum]
    payout_id: Optional[int]
    disbursed_at: Optional[datetime]
    payable_id: Optional[int]
    settled_at: Optional[datetime]
    created_at: datetime


class FuelAdvancePaginatedResponse(PaginatedResponse):
    items: List[FuelAdvanceResponse]


class FuelAdvanceAllowanceResponse(BaseModel):
    ship_item_id: int
    gross_freight: Money
    max_pct: Decimal
    max_allowed: Money
    already_committed: Money
    remaining: Money
    eligible: bool
    reason: Optional[str]


# ---------------------------------------------------------------------------
# Statement
# ---------------------------------------------------------------------------
class StatementResponse(BaseModel):
    transporter_id: int
    date_from: Optional[datetime]
    date_to: Optional[datetime]
    totals: Dict[str, Money]
    payables: List[PayableResponse]
    fuel_advances: List[FuelAdvanceResponse]
    payouts: List[PayoutResponse]


# ---------------------------------------------------------------------------
# Insurance
# ---------------------------------------------------------------------------
class InsuranceProductCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    insurer_name: str = Field(..., min_length=1, max_length=255)
    rate_percent: Decimal = Field(..., gt=0, le=100, description="% of declared cargo value, e.g. 0.35")
    min_premium: Money = Field(Decimal("0"), ge=0)
    max_declared_value: Optional[Money] = Field(None, gt=0)
    currency: str = Field("ETB", min_length=3, max_length=3)
    description: Optional[str] = Field(None, max_length=1000)
    terms_url: Optional[str] = Field(None, max_length=500)
    active: bool = True


class InsuranceProductUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    insurer_name: Optional[str] = Field(None, min_length=1, max_length=255)
    rate_percent: Optional[Decimal] = Field(None, gt=0, le=100)
    min_premium: Optional[Money] = Field(None, ge=0)
    max_declared_value: Optional[Money] = Field(None, gt=0)
    description: Optional[str] = Field(None, max_length=1000)
    terms_url: Optional[str] = Field(None, max_length=500)
    active: Optional[bool] = None


class InsuranceProductResponse(_ORM):
    id: int
    name: str
    insurer_name: str
    rate_percent: Decimal
    min_premium: Money
    max_declared_value: Optional[Money]
    currency: str
    description: Optional[str]
    terms_url: Optional[str]
    active: bool


class InsuranceQuoteResponse(BaseModel):
    ship_id: int
    product_id: int
    product_name: str
    insurer_name: str
    declared_value: Money
    rate_percent: Decimal
    premium: Money
    currency: str


class ShipInsuranceCreate(BaseModel):
    product_id: int
    declared_value: Money = Field(..., gt=0)


class ShipInsuranceResponse(_ORM):
    id: int
    organization_id: int
    ship_id: int
    product_id: int
    declared_value: Money
    rate_percent: Decimal
    premium: Money
    currency: str
    status: ShipInsuranceStatusEnum
    policy_number: Optional[str]
    activated_at: Optional[datetime]
    cancelled_at: Optional[datetime]
    created_at: datetime


class ShipInsurancePaginatedResponse(PaginatedResponse):
    items: List[ShipInsuranceResponse]


class ShipInsurancePolicyUpdate(BaseModel):
    policy_number: Optional[str] = Field(None, min_length=1, max_length=100)
    status: Optional[ShipInsuranceStatusEnum] = Field(
        None, description="Only ACTIVE -> CLAIMED is allowed here"
    )


# ---------------------------------------------------------------------------
# Quote
# ---------------------------------------------------------------------------
class QuoteResponse(BaseModel):
    quote_reference: str
    document_hash: str
    valid_until: datetime
    snapshot: Dict[str, Any]


class QuoteAcceptanceResponse(_ORM):
    id: int
    organization_id: int
    ship_id: int
    quote_reference: str
    accepted_by_user_id: int
    accepted_at: datetime
    ip_address: Optional[str]
    user_agent: Optional[str]
    document_hash: str
    terms_version: str
    accepted_ship_item_ids: List[int]
    quoted_total: Money
    accepted_total: Money
