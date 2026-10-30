from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.api.schemas.generic import PaginatedResponse
from src.domain.enums.finance import (
    BankBatchFormatEnum,
    BillingCycleEnum,
    EthiopianBankEnum,
    PayoutAccountStatusEnum,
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
    claim_deducted: Money = Decimal("0.00")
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
class _PayoutTargetFields(BaseModel):
    provider: Optional[str] = Field(
        None, description="manual | mock | bank_file | telebirr | cbe_birr; default FINANCE_PAYOUT_PROVIDER_<METHOD>"
    )
    payout_account_id: Optional[int] = Field(
        None, description="A specific VERIFIED account of the transporter; default: its default account"
    )
    destination: Optional[Dict[str, Any]] = Field(
        None,
        description="CS override instead of the verified account: {account_holder_name, bank_code, account_number} "
                    "or {account_holder_name, phone}. Requires destination_note.",
    )
    destination_note: Optional[str] = Field(None, max_length=500, description="Audit note for a destination override")


class PayoutCreate(_PayoutTargetFields):
    payable_ids: List[int] = Field(..., min_length=1, max_length=500)
    method: Optional[PayoutMethodEnum] = Field(None, description="None = method of the transporter's default account")


class PayoutMarkSent(BaseModel):
    provider_reference: str = Field(..., min_length=1, max_length=255)


class PayoutMarkFailed(BaseModel):
    reason: str = Field(..., min_length=1, max_length=500)
    confirm_not_paid: bool = Field(
        False, description="Required for a PROCESSING payout: you confirmed with the provider/bank no money left"
    )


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
    destination: Optional[Dict[str, Any]]  # always masked
    status: PayoutStatusEnum
    failure_reason: Optional[str]
    sent_at: Optional[datetime]
    failed_at: Optional[datetime]
    covered_payable_ids: Optional[List[int]]
    fuel_advance_id: Optional[int]
    payout_account_id: Optional[int] = None
    destination_override_note: Optional[str] = None
    provider_status: Optional[str] = None
    processing_started_at: Optional[datetime] = None
    submit_attempts: int = 0
    last_status_check_at: Optional[datetime] = None
    bank_batch_id: Optional[int] = None
    created_at: datetime

    @field_validator("destination", mode="after")
    @classmethod
    def _mask(cls, value):
        from src.services.payout_account_service import mask_destination

        return mask_destination(value)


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


class FuelAdvanceDisburse(_PayoutTargetFields):
    method: Optional[PayoutMethodEnum] = Field(None, description="None = method of the transporter's default account")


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
class NextPayoutEstimate(BaseModel):
    estimated_amount: Money
    currency: str
    payable_count: int
    estimated_pay_by: Optional[datetime]
    on_hold_count: int
    on_hold_amount: Money
    in_flight_count: int
    in_flight_amount: Money
    default_account: Optional[Dict[str, Any]]  # masked
    notes: List[str] = []


class StatementResponse(BaseModel):
    transporter_id: int
    date_from: Optional[datetime]
    date_to: Optional[datetime]
    totals: Dict[str, Money]
    payables: List[PayableResponse]
    fuel_advances: List[FuelAdvanceResponse]
    payouts: List[PayoutResponse]
    next_payout: Optional[NextPayoutEstimate] = None


# ---------------------------------------------------------------------------
# Payout accounts
# ---------------------------------------------------------------------------
class PayoutAccountCreate(BaseModel):
    method: PayoutMethodEnum = Field(..., description="bank_transfer | telebirr | cbe_birr")
    account_holder_name: str = Field(..., min_length=2, max_length=255)
    bank_code: Optional[EthiopianBankEnum] = Field(None, description="Required for bank_transfer")
    account_number: Optional[str] = Field(None, max_length=34, description="Required for bank_transfer")
    phone: Optional[str] = Field(None, max_length=20, description="Required for telebirr / cbe_birr")

    def __repr__(self) -> str:  # keep account numbers out of logs
        return f"PayoutAccountCreate(method={self.method.value})"


class PayoutAccountCsCreate(PayoutAccountCreate):
    transporter_id: int


class PayoutAccountResponse(BaseModel):
    """Masked: account number / phone show the last 4 digits only."""

    id: int
    organization_id: int
    method: PayoutMethodEnum
    bank_code: Optional[EthiopianBankEnum]
    bank_name: Optional[str]
    account_number_masked: Optional[str]
    phone_masked: Optional[str]
    account_holder_name: str
    is_default: bool
    status: PayoutAccountStatusEnum
    verified_at: Optional[datetime]
    disabled_at: Optional[datetime]
    disabled_reason: Optional[str]
    created_at: datetime

    @classmethod
    def from_model(cls, a) -> "PayoutAccountResponse":
        from src.services.payout_account_service import mask_account_number, mask_phone

        return cls(
            id=a.id, organization_id=a.organization_id, method=a.method, bank_code=a.bank_code,
            bank_name=a.bank_name,
            account_number_masked=mask_account_number(a.account_last4) if a.account_number else None,
            phone_masked=mask_phone(a.phone), account_holder_name=a.account_holder_name,
            is_default=a.is_default, status=a.status, verified_at=a.verified_at, disabled_at=a.disabled_at,
            disabled_reason=a.disabled_reason, created_at=a.created_at,
        )


class PayoutAccountDetailResponse(PayoutAccountResponse):
    """CS detail only (to check against the bank letter / ID): full number and phone."""

    account_number: Optional[str]
    phone: Optional[str]
    created_by_user_id: Optional[int]
    created_by_role: Optional[str]
    verified_by_user_id: Optional[int]
    verification_note: Optional[str]

    @classmethod
    def from_model(cls, a) -> "PayoutAccountDetailResponse":
        base = PayoutAccountResponse.from_model(a).model_dump()
        return cls(**base, account_number=a.account_number, phone=a.phone,
                   created_by_user_id=a.created_by_user_id, created_by_role=a.created_by_role,
                   verified_by_user_id=a.verified_by_user_id, verification_note=a.verification_note)


class PayoutAccountPaginatedResponse(PaginatedResponse):
    items: List[PayoutAccountResponse]


class PayoutAccountVerify(BaseModel):
    note: Optional[str] = Field(None, max_length=500, description="e.g. 'Matched bank letter dated ...'")


class PayoutAccountDisable(BaseModel):
    reason: Optional[str] = Field(None, max_length=500)


class BankOption(BaseModel):
    code: EthiopianBankEnum
    name: str


# ---------------------------------------------------------------------------
# Bank batch files + reporting
# ---------------------------------------------------------------------------
class BankBatchCreate(BaseModel):
    payout_ids: Optional[List[int]] = Field(None, max_length=1000, description="None = every pending bank_file payout")
    file_format: Optional[BankBatchFormatEnum] = Field(None, description="Default FINANCE_BANK_BATCH_FORMAT")


class BankBatchResponse(_ORM):
    id: int
    batch_reference: str
    file_format: BankBatchFormatEnum
    debit_bank: Optional[str]
    currency: str
    payout_count: int
    total_amount: Money
    payout_ids: List[int]
    generated_at: datetime
    generated_by_user_id: Optional[int]
    file_sha256: str
    download_count: int
    last_downloaded_at: Optional[datetime]


class BankBatchPaginatedResponse(PaginatedResponse):
    items: List[BankBatchResponse]


class BankBatchMarkSent(BaseModel):
    provider_reference: str = Field(..., min_length=1, max_length=255, description="Bank batch / transfer reference")
    exclude_payout_ids: List[int] = Field(default_factory=list, description="Rows the bank rejected")


class PayoutSummaryRow(BaseModel):
    method: str
    status: str
    count: int
    amount: Money


class PayoutInFlightRow(BaseModel):
    status: str
    count: int
    amount: Money
    oldest_processing_since: Optional[datetime]


class PayoutSummaryResponse(BaseModel):
    day: date
    timezone: str
    created: List[PayoutSummaryRow]
    sent: List[PayoutSummaryRow]
    failed: List[PayoutSummaryRow]
    in_flight_now: List[PayoutInFlightRow]
    payables_past_sla: Dict[str, Any]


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
