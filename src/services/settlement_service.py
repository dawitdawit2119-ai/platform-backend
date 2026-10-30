"""
Settlement ledger: shipper invoices, transporter payables, payouts and fuel advances.

Money flow (platform as middleman):
    shipper --(invoice, credit terms)--> platform --(payout, 24-48h after delivery)--> transporter

Rules
- Every function takes the caller's SQLAlchemy Session and only flushes. The caller owns the
  transaction (`unit_of_work(...)` in endpoints, explicit commit in jobs).
- Every money state change locks the rows it moves (SELECT ... FOR UPDATE) and re-checks
  the state after locking, so double clicks / concurrent CS users / provider callbacks are safe.
- Functions that should notify people return SQS message bodies; publish them after commit.
- The existing commission flow (Payment, paid by the transporter before starting) is untouched.
  A payable whose ship item's commission Payment is paid does NOT deduct commission again.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, Iterable, List, Optional, Tuple

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.core.exceptions import CustomHTTPException
from src.core.settings.finance_settings import finance_settings, get_commission_rates
from src.domain.enums.finance import (
    BillingCycleEnum,
    FuelAdvanceStatusEnum,
    InvoiceLineTypeEnum,
    PayableStatusEnum,
    PayoutMethodEnum,
    PayoutPurposeEnum,
    PayoutStatusEnum,
    ShipperInvoiceStatusEnum,
)
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.models.finance import (
    FuelAdvance,
    Payout,
    ShipperCreditTerms,
    ShipperInvoice,
    ShipperInvoiceLine,
    TransporterPayable,
)
from src.models.models import Organization, Payment, Ship, ShipItem
from src.services.notifications import NotificationEvent, build_notification_message
from src.services import payout_account_service as accounts
from src.services.payout_providers import (
    PayoutProvider,
    ProviderConfigurationError,
    get_payout_provider,
)

ZERO = Decimal("0.00")
CENT = Decimal("0.01")

# Extra notification events used by this module (templates keyed by event name)
EVENT_PAYOUT_SLA_BREACHED = "payout_sla_breached"
EVENT_INVOICE_ISSUED = "invoice_issued"
EVENT_INVOICE_OVERDUE = "invoice_overdue"

OPEN_INVOICE_STATUSES = (
    ShipperInvoiceStatusEnum.DRAFT,
    ShipperInvoiceStatusEnum.ISSUED,
    ShipperInvoiceStatusEnum.OVERDUE,
)
# Payouts whose money is (or may be) on its way: never resubmitted, counted as "in flight"
IN_FLIGHT_PAYOUT_STATUSES = (PayoutStatusEnum.PENDING, PayoutStatusEnum.PROCESSING)
UNPAID_PAYABLE_STATUSES = (
    PayableStatusEnum.PENDING,
    PayableStatusEnum.APPROVED,
    PayableStatusEnum.ON_HOLD,
)
# Items that have started (commission paid) and are not delivered yet
FUEL_ADVANCE_ITEM_STATUSES = (ShipItemStatusEnum.STARTED, ShipItemStatusEnum.PICKED_UP)
# Advances that count against the allowance
COUNTED_ADVANCE_STATUSES = (
    FuelAdvanceStatusEnum.REQUESTED,
    FuelAdvanceStatusEnum.APPROVED,
    FuelAdvanceStatusEnum.DISBURSED,
    FuelAdvanceStatusEnum.SETTLED,
)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def q2(value: Any) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENT, rounding=ROUND_HALF_UP)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _bad_request(message: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(status.HTTP_400_BAD_REQUEST, message, code=code)


def _not_found(message: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(status.HTTP_404_NOT_FOUND, message, code=code)


def _conflict(message: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(status.HTTP_409_CONFLICT, message, code=code)


def compute_commission(base: Decimal) -> Tuple[Decimal, Decimal]:
    """(commission, vat_on_commission) for a freight amount, using finance settings."""
    rate, vat_rate = get_commission_rates()
    commission = q2(Decimal(str(base)) * rate)
    return commission, q2(commission * vat_rate)


def _lock(db: Session, model, id: int):
    stmt = (
        select(model)
        .where(model.id == id, model.deleted.is_(False))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return db.scalars(stmt).one_or_none()


def _lock_many(db: Session, model, ids: Iterable[int]) -> list:
    ids = sorted(set(ids))
    if not ids:
        return []
    stmt = (
        select(model)
        .where(model.id.in_(ids), model.deleted.is_(False))
        .order_by(model.id)  # consistent lock order avoids deadlocks
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return list(db.scalars(stmt).all())


def _notify_org(event: str, org_id: int, context: Dict[str, Any]) -> Dict[str, Any]:
    return build_notification_message(event, [{"organization_id": org_id}], context)


def _notify_ops(event: str, context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not finance_settings.ops_notification_email:
        return None
    return build_notification_message(
        event, [{"email": finance_settings.ops_notification_email}], context, channels=["email"]
    )


# ---------------------------------------------------------------------------
# Shipper credit terms + invoices
# ---------------------------------------------------------------------------
@dataclass
class CreditTerms:
    credit_days: int
    credit_limit: Optional[Decimal]
    billing_cycle: BillingCycleEnum


def get_credit_terms(db: Session, shipper_id: int) -> CreditTerms:
    row = db.scalars(
        select(ShipperCreditTerms).where(
            ShipperCreditTerms.organization_id == shipper_id,
            ShipperCreditTerms.deleted.is_(False),
        )
    ).one_or_none()
    if row is None:
        return CreditTerms(finance_settings.default_credit_days, None, BillingCycleEnum.PER_SHIP)
    return CreditTerms(row.credit_days, row.credit_limit, row.billing_cycle)


def upsert_credit_terms(
    db: Session,
    shipper_id: int,
    credit_days: int,
    credit_limit: Optional[Decimal],
    billing_cycle: BillingCycleEnum,
    notes: Optional[str] = None,
) -> ShipperCreditTerms:
    org = db.get(Organization, shipper_id)
    from src.domain.enums.organization import OrganizationTypeEnum

    if org is None or org.deleted or org.type != OrganizationTypeEnum.SHIPPER:
        raise _not_found(f"Shipper organization {shipper_id} not found", "SHIPPER_NOT_FOUND")
    row = db.scalars(
        select(ShipperCreditTerms)
        .where(ShipperCreditTerms.organization_id == shipper_id, ShipperCreditTerms.deleted.is_(False))
        .with_for_update()
    ).one_or_none()
    if row is None:
        row = ShipperCreditTerms(organization_id=shipper_id)
        db.add(row)
    row.credit_days = credit_days
    row.credit_limit = q2(credit_limit) if credit_limit is not None else None
    row.billing_cycle = billing_cycle
    row.notes = notes
    db.flush()
    return row


def get_shipper_exposure(db: Session, shipper_id: int) -> Decimal:
    """Unpaid invoice total (draft + issued + overdue) for a shipper."""
    total = db.scalar(
        select(func.coalesce(func.sum(ShipperInvoice.amount), 0)).where(
            ShipperInvoice.organization_id == shipper_id,
            ShipperInvoice.deleted.is_(False),
            ShipperInvoice.status.in_(OPEN_INVOICE_STATUSES),
        )
    )
    return q2(total)


def assert_within_credit_limit(db: Session, shipper_id: int, additional_amount: Decimal) -> None:
    """
    Raise 402 CREDIT_LIMIT_EXCEEDED when exposure + additional_amount exceeds the shipper's
    credit limit. No-op when the shipper has no limit configured.
    """
    terms = get_credit_terms(db, shipper_id)
    if terms.credit_limit is None:
        return
    exposure = get_shipper_exposure(db, shipper_id)
    if exposure + q2(additional_amount) > q2(terms.credit_limit):
        raise CustomHTTPException(
            status.HTTP_402_PAYMENT_REQUIRED,
            f"Credit limit exceeded: outstanding {exposure} + {q2(additional_amount)} > limit {q2(terms.credit_limit)}",
            code="CREDIT_LIMIT_EXCEEDED",
        )


def _month_bounds(day: date) -> Tuple[date, date]:
    start = day.replace(day=1)
    next_month = (start + timedelta(days=32)).replace(day=1)
    return start, next_month - timedelta(days=1)


def _get_or_create_draft_invoice(db: Session, shipper_id: int, ship_id: int, at: datetime) -> ShipperInvoice:
    # Serialise invoice creation per shipper (two items delivered at once must share one draft)
    db.scalars(select(Organization).where(Organization.id == shipper_id).with_for_update()).one()

    terms = get_credit_terms(db, shipper_id)
    stmt = select(ShipperInvoice).where(
        ShipperInvoice.organization_id == shipper_id,
        ShipperInvoice.deleted.is_(False),
        ShipperInvoice.status == ShipperInvoiceStatusEnum.DRAFT,
        ShipperInvoice.billing_cycle == terms.billing_cycle,
    )
    period_start = period_end = None
    if terms.billing_cycle == BillingCycleEnum.MONTHLY:
        period_start, period_end = _month_bounds(_as_aware(at).date())
        stmt = stmt.where(ShipperInvoice.period_start == period_start)
    else:
        stmt = stmt.where(ShipperInvoice.ship_id == ship_id)

    invoice = db.scalars(stmt.order_by(ShipperInvoice.id).with_for_update()).first()
    if invoice:
        return invoice

    invoice = ShipperInvoice(
        organization_id=shipper_id,
        billing_cycle=terms.billing_cycle,
        ship_id=ship_id if terms.billing_cycle == BillingCycleEnum.PER_SHIP else None,
        period_start=period_start,
        period_end=period_end,
        currency=finance_settings.currency,
        subtotal=ZERO,
        vat=ZERO,
        amount=ZERO,
        status=ShipperInvoiceStatusEnum.DRAFT,
        credit_days=terms.credit_days,
    )
    db.add(invoice)
    db.flush()
    invoice.invoice_number = f"{finance_settings.invoice_number_prefix}-{invoice.id:06d}"
    db.flush()
    return invoice


def _recalc_invoice(db: Session, invoice: ShipperInvoice) -> None:
    db.flush()
    sums = db.execute(
        select(
            func.coalesce(func.sum(ShipperInvoiceLine.amount), 0),
            func.coalesce(func.sum(ShipperInvoiceLine.vat), 0),
        ).where(ShipperInvoiceLine.invoice_id == invoice.id, ShipperInvoiceLine.deleted.is_(False))
    ).one()
    invoice.subtotal = q2(sums[0])
    invoice.vat = q2(sums[1])
    invoice.amount = q2(invoice.subtotal + invoice.vat)
    db.flush()


def _line_exists(db: Session, line_type: InvoiceLineTypeEnum, ship_item_id=None, ship_insurance_id=None) -> bool:
    stmt = select(ShipperInvoiceLine.id).where(
        ShipperInvoiceLine.line_type == line_type, ShipperInvoiceLine.deleted.is_(False)
    )
    if ship_item_id is not None:
        stmt = stmt.where(ShipperInvoiceLine.ship_item_id == ship_item_id)
    if ship_insurance_id is not None:
        stmt = stmt.where(ShipperInvoiceLine.ship_insurance_id == ship_insurance_id)
    return db.scalar(stmt.limit(1)) is not None


def _add_line(
    db: Session,
    invoice: ShipperInvoice,
    line_type: InvoiceLineTypeEnum,
    ship_id: int,
    description: str,
    amount: Decimal,
    vat_rate: Decimal = ZERO,
    ship_item_id: Optional[int] = None,
    ship_insurance_id: Optional[int] = None,
) -> Optional[ShipperInvoiceLine]:
    if _line_exists(db, line_type, ship_item_id=ship_item_id, ship_insurance_id=ship_insurance_id):
        return None
    amount = q2(amount)
    vat = q2(amount * Decimal(str(vat_rate)))
    line = ShipperInvoiceLine(
        invoice_id=invoice.id,
        line_type=line_type,
        ship_id=ship_id,
        ship_item_id=ship_item_id,
        ship_insurance_id=ship_insurance_id,
        description=description[:255],
        amount=amount,
        vat=vat,
        total=q2(amount + vat),
    )
    db.add(line)
    db.flush()
    return line


def issue_invoice(db: Session, invoice: ShipperInvoice, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """DRAFT -> ISSUED with due_date = issue date + shipper credit days. Caller must hold the row lock."""
    if invoice.status != ShipperInvoiceStatusEnum.DRAFT:
        return []
    _recalc_invoice(db, invoice)
    now = now or utcnow()
    terms = get_credit_terms(db, invoice.organization_id)
    invoice.status = ShipperInvoiceStatusEnum.ISSUED
    invoice.issued_at = now
    invoice.credit_days = terms.credit_days
    invoice.due_date = now.date() + timedelta(days=terms.credit_days)
    db.flush()
    return [
        _notify_org(
            EVENT_INVOICE_ISSUED,
            invoice.organization_id,
            {
                "invoice_number": invoice.invoice_number,
                "amount": f"{invoice.amount:.2f}",
                "currency": invoice.currency,
                "due_date": invoice.due_date.isoformat(),
            },
        )
    ]


def issue_invoice_by_id(db: Session, invoice_id: int) -> Tuple[ShipperInvoice, List[Dict[str, Any]]]:
    invoice = _lock(db, ShipperInvoice, invoice_id)
    if invoice is None:
        raise _not_found(f"Invoice {invoice_id} not found", "INVOICE_NOT_FOUND")
    if invoice.status != ShipperInvoiceStatusEnum.DRAFT:
        raise _conflict(f"Invoice {invoice_id} is {invoice.status.value}, not draft", "INVOICE_NOT_DRAFT")
    return invoice, issue_invoice(db, invoice)


def mark_invoice_paid(
    db: Session, invoice_id: int, reference: str, paid_at: Optional[datetime] = None
) -> ShipperInvoice:
    invoice = _lock(db, ShipperInvoice, invoice_id)
    if invoice is None:
        raise _not_found(f"Invoice {invoice_id} not found", "INVOICE_NOT_FOUND")
    if invoice.status == ShipperInvoiceStatusEnum.PAID:
        raise _conflict(f"Invoice {invoice_id} is already paid", "INVOICE_ALREADY_PAID")
    if invoice.status == ShipperInvoiceStatusEnum.DRAFT:
        raise _bad_request("Issue the invoice before marking it paid", "INVOICE_NOT_ISSUED")
    invoice.status = ShipperInvoiceStatusEnum.PAID
    invoice.paid_at = paid_at or utcnow()
    invoice.reference = reference
    db.flush()
    return invoice


def add_insurance_line(db: Session, ship_insurance, ship: Ship) -> Optional[ShipperInvoiceLine]:
    """Bill an ACTIVE ShipInsurance premium to the shipper (idempotent). Insurance carries no VAT."""
    invoice = _get_or_create_draft_invoice(db, ship.shipper_id, ship.id, utcnow())
    line = _add_line(
        db,
        invoice,
        InvoiceLineTypeEnum.INSURANCE,
        ship.id,
        f"Cargo insurance {ship.tracking_number} (declared {q2(ship_insurance.declared_value)})",
        ship_insurance.premium,
        ship_insurance_id=ship_insurance.id,
    )
    _recalc_invoice(db, invoice)
    return line


# ---------------------------------------------------------------------------
# Delivery hook: payable + shipper freight line
# ---------------------------------------------------------------------------
def _disbursed_unattached_advances(db: Session, ship_item_id: int) -> List[FuelAdvance]:
    stmt = (
        select(FuelAdvance)
        .where(
            FuelAdvance.ship_item_id == ship_item_id,
            FuelAdvance.deleted.is_(False),
            FuelAdvance.status == FuelAdvanceStatusEnum.DISBURSED,
            FuelAdvance.payable_id.is_(None),
        )
        .order_by(FuelAdvance.id)
        .with_for_update()
    )
    return list(db.scalars(stmt).all())


def _apply_claim_deductions(db: Session, payable: TransporterPayable) -> Decimal:
    """Stamp approved, unapplied claim deductions of the item onto the payable. Returns the amount added."""
    from src.services import claims_service  # lazy: claims_service imports this module

    if claims_service.pending_claim_deductions(db, payable.ship_item_id) <= 0:
        return ZERO
    total, claim_ids = claims_service.mark_claim_deductions_applied(db, payable.ship_item_id, payable.id)
    if total > 0:
        payable.claim_deducted = q2((payable.claim_deducted or ZERO) + total)
        _log().info(f"payable {payable.id}: claim deduction {total} applied (claims {claim_ids})")
    return q2(total)


def _has_open_claims(db: Session, ship_item_id: int) -> bool:
    from src.services import claims_service  # lazy

    return claims_service.has_open_claims_for_item(db, ship_item_id)


def _log():
    from src.core.app_logging import logger

    return logger


def _apply_advances(db: Session, payable: TransporterPayable) -> None:
    """
    Attach disbursed advances and approved claim deductions of the ship item to the payable and
    recompute net = gross - commission - fuel advances - claim deductions, never below 0 (a shortfall
    is logged as a recovery to collect). Caller holds the payable lock; payable not paid / in a payout.
    """
    if payable.payout_id is None and payable.status != PayableStatusEnum.PAID:
        _apply_claim_deductions(db, payable)
    for adv in _disbursed_unattached_advances(db, payable.ship_item_id):
        adv.payable_id = payable.id
    db.flush()
    deducted = db.scalar(
        select(func.coalesce(func.sum(FuelAdvance.approved_amount), 0)).where(
            FuelAdvance.payable_id == payable.id,
            FuelAdvance.deleted.is_(False),
            FuelAdvance.status.in_((FuelAdvanceStatusEnum.DISBURSED, FuelAdvanceStatusEnum.SETTLED)),
        )
    )
    payable.fuel_advance_deducted = q2(deducted)
    net = q2(payable.gross_amount - payable.commission_deducted - payable.fuel_advance_deducted
             - (payable.claim_deducted or ZERO))
    if net < 0:
        _log().warning(
            f"payable {payable.id}: deductions exceed gross by {-net} {payable.currency}; net capped at 0, "
            f"recovery needed from transporter {payable.organization_id}"
        )
        net = ZERO
    payable.net_amount = net
    db.flush()


def on_ship_item_delivered(
    db_session: Session, ship_item_id: int, delivered_at: Optional[datetime] = None
) -> TransporterPayable:
    """
    Create the TransporterPayable for a delivered ship item and bill the freight (and returning
    fee) to the shipper's invoice. Idempotent: a second call returns the existing payable and
    adds nothing. Only flushes; the caller commits (same transaction as the DELIVERED update).

    For per-ship billing, the ship's invoice is issued once every item of the ship is delivered
    (the item passed in counts as delivered even if its status is not updated yet).
    Returns the payable; pending notifications (invoice issued) are stored on
    `payable._pending_messages` for callers that want to publish them.
    """
    db = db_session
    item: Optional[ShipItem] = _lock(db, ShipItem, ship_item_id)
    if item is None:
        raise _not_found(f"Ship item {ship_item_id} not found", "SHIP_ITEM_NOT_FOUND")

    existing = db.scalars(
        select(TransporterPayable).where(TransporterPayable.ship_item_id == ship_item_id)
    ).one_or_none()
    if existing is not None:
        existing._pending_messages = []
        return existing

    delivered_at = _as_aware(delivered_at or utcnow())
    freight = q2(item.computed_price)
    returning_fee = q2(item.returning_price or 0)
    gross = q2(freight + returning_fee)

    rate, vat_rate = get_commission_rates()
    commission, commission_vat = compute_commission(freight)  # same base as the existing commission bill

    payment: Optional[Payment] = db.get(Payment, item.payment_id) if item.payment_id else None
    prepaid = bool(payment is not None and payment.paid and not payment.deleted)
    commission_deducted = ZERO if prepaid else q2(commission + commission_vat)

    auto = finance_settings.auto_approve_payables
    payable = TransporterPayable(
        organization_id=item.transporter_id,
        ship_item_id=item.id,
        ship_id=item.ship_id,
        currency=item.currency or finance_settings.currency,
        gross_freight=freight,
        returning_fee=returning_fee,
        gross_amount=gross,
        commission_rate=rate,
        commission_vat_rate=vat_rate,
        commission_amount=commission,
        commission_vat=commission_vat,
        commission_prepaid=prepaid,
        commission_payment_id=payment.id if payment is not None else None,
        commission_deducted=commission_deducted,
        fuel_advance_deducted=ZERO,
        claim_deducted=ZERO,
        net_amount=max(q2(gross - commission_deducted), ZERO),
        status=PayableStatusEnum.APPROVED if auto else PayableStatusEnum.PENDING,
        approved_at=delivered_at if auto else None,
        delivered_at=delivered_at,
        due_at=delivered_at + timedelta(hours=finance_settings.payout_sla_hours),
    )
    db.add(payable)
    db.flush()
    # A claim submitted before delivery holds the new payable (lazy import: circular)
    from src.services import claims_service

    claims_service.apply_open_claim_holds(db, payable)
    _apply_advances(db, payable)

    # Shipper side: freight + returning fee lines
    ship: Ship = item.ship
    invoice = _get_or_create_draft_invoice(db, ship.shipper_id, ship.id, delivered_at)
    vat_rate_freight = finance_settings.freight_vat_rate
    _add_line(
        db, invoice, InvoiceLineTypeEnum.FREIGHT, ship.id,
        f"Freight {ship.tracking_number} item #{item.id} ({ship.origin.value} -> {ship.destination.value})",
        freight, vat_rate=vat_rate_freight, ship_item_id=item.id,
    )
    if returning_fee > 0:
        _add_line(
            db, invoice, InvoiceLineTypeEnum.RETURNING_FEE, ship.id,
            f"Empty container return {ship.tracking_number} item #{item.id}",
            returning_fee, vat_rate=vat_rate_freight, ship_item_id=item.id,
        )
    _recalc_invoice(db, invoice)

    messages: List[Dict[str, Any]] = []
    if invoice.billing_cycle == BillingCycleEnum.PER_SHIP:
        siblings = db.scalars(
            select(ShipItem).where(ShipItem.ship_id == ship.id, ShipItem.deleted.is_(False))
        ).all()
        if all(s.id == item.id or s.status == ShipItemStatusEnum.DELIVERED for s in siblings):
            messages.extend(issue_invoice(db, invoice))

    payable._pending_messages = messages
    return payable


# ---------------------------------------------------------------------------
# Payable workflow (CS)
# ---------------------------------------------------------------------------
def _locked_payable(db: Session, payable_id: int) -> TransporterPayable:
    payable = _lock(db, TransporterPayable, payable_id)
    if payable is None:
        raise _not_found(f"Payable {payable_id} not found", "PAYABLE_NOT_FOUND")
    return payable


def approve_payable(db: Session, payable_id: int, user_id: Optional[int]) -> TransporterPayable:
    payable = _locked_payable(db, payable_id)
    if payable.status != PayableStatusEnum.PENDING:
        raise _conflict(f"Payable {payable_id} is {payable.status.value}, not pending", "PAYABLE_NOT_PENDING")
    _apply_advances(db, payable)  # also applies approved claim deductions
    if _has_open_claims(db, payable.ship_item_id):
        raise _conflict(f"Payable {payable_id} has an open claim", "PAYABLE_HAS_OPEN_CLAIM")
    payable.status = PayableStatusEnum.APPROVED
    payable.approved_at = utcnow()
    payable.approved_by_user_id = user_id
    payable.hold_reason = None
    db.flush()
    return payable


def hold_payable(db: Session, payable_id: int, reason: str) -> TransporterPayable:
    payable = _locked_payable(db, payable_id)
    if payable.status not in (PayableStatusEnum.PENDING, PayableStatusEnum.APPROVED):
        raise _conflict(f"Payable {payable_id} is {payable.status.value}", "PAYABLE_NOT_HOLDABLE")
    if payable.payout_id is not None:
        raise _conflict(f"Payable {payable_id} is in payout {payable.payout_id}", "PAYABLE_IN_PAYOUT")
    payable.status = PayableStatusEnum.ON_HOLD
    payable.hold_reason = reason
    db.flush()
    return payable


def release_payable(db: Session, payable_id: int) -> TransporterPayable:
    payable = _locked_payable(db, payable_id)
    if payable.status != PayableStatusEnum.ON_HOLD:
        raise _conflict(f"Payable {payable_id} is not on hold", "PAYABLE_NOT_ON_HOLD")
    payable.status = PayableStatusEnum.PENDING
    payable.hold_reason = None
    _apply_advances(db, payable)  # pick up claim deductions approved while it was on hold
    db.flush()
    return payable


def apply_claim_deductions(db: Session, payable_id: int) -> Tuple[TransporterPayable, bool]:
    """
    Apply approved claim deductions to an unpaid payable and release its claim hold when no claim
    blocks it any more. Returns (payable, released). Flushes only.
    """
    from src.services import claims_service  # lazy

    payable = _locked_payable(db, payable_id)
    if payable.status == PayableStatusEnum.PAID or payable.payout_id is not None:
        raise _conflict(f"Payable {payable_id} is already paid / in a payout", "PAYABLE_IN_PAYOUT")
    _apply_advances(db, payable)
    released = claims_service.release_claim_hold_if_clear(db, payable_id)
    if released:
        payable = _locked_payable(db, payable_id)
    return payable, released


# ---------------------------------------------------------------------------
# Payouts
# ---------------------------------------------------------------------------
def _check_method_allowed(method: PayoutMethodEnum) -> None:
    if method == PayoutMethodEnum.MOCK:
        from src.core.settings.env import Environment
        from src.core.settings.settings import settings

        if settings.env == Environment.PROD:
            raise _bad_request("Mock payouts are disabled in production", "MOCK_PAYOUT_DISABLED")


def _resolve_provider(method: PayoutMethodEnum, provider_name: Optional[str]) -> PayoutProvider:
    try:
        return get_payout_provider(method, provider_name)
    except ProviderConfigurationError as exc:
        raise _bad_request(str(exc), "PAYOUT_PROVIDER_UNAVAILABLE")


@dataclass
class PayoutTarget:
    """Where one payout goes: resolved before any row is written."""

    method: PayoutMethodEnum
    provider: PayoutProvider
    payout_account_id: Optional[int]
    destination: Optional[dict]
    override_note: Optional[str]


def _payout_target(
    db: Session,
    transporter_id: int,
    method: Optional[PayoutMethodEnum],
    provider_name: Optional[str],
    payout_account_id: Optional[int],
    destination: Optional[dict],
    destination_note: Optional[str],
) -> PayoutTarget:
    """
    Default: the transporter's VERIFIED payout account (the default one, or the given
    payout_account_id). CS may instead type a destination, with an audit note. Cash / mock need none.
    """
    note = (destination_note or "").strip() or None
    if method in (PayoutMethodEnum.CASH, PayoutMethodEnum.MOCK):
        _check_method_allowed(method)
        return PayoutTarget(method, _resolve_provider(method, provider_name), None, destination, note)
    if destination:
        if method is None:
            raise _bad_request("method is required with a destination override", "PAYOUT_METHOD_REQUIRED")
        if len(note or "") < finance_settings.payout_destination_override_min_note:
            raise _bad_request(
                f"A destination override needs an audit note of at least "
                f"{finance_settings.payout_destination_override_min_note} characters",
                "DESTINATION_OVERRIDE_NOTE_REQUIRED",
            )
        dest = accounts.override_destination(method, destination)
        return PayoutTarget(method, _resolve_provider(method, provider_name), None, dest, note[:500])
    account = accounts.resolve_payout_account(db, transporter_id, method, payout_account_id)
    return PayoutTarget(account.method, _resolve_provider(account.method, provider_name), account.id,
                        accounts.account_snapshot(account), None)


def _dispatch(db: Session, payout: Payout, provider: PayoutProvider, user_id: Optional[int]) -> List[Dict[str, Any]]:
    """
    Local providers (manual / mock / bank_file) run inside the caller's transaction. Remote providers
    are NOT called here: the payout stays PENDING and the caller submits it after commit with
    payout_rails_service.submit_payouts (PENDING -> PROCESSING committed before the HTTP call).
    """
    payout.provider = provider.name
    db.flush()
    if provider.is_remote:
        return []
    try:
        destination = accounts.destination_for_payout(db, payout)
    except accounts.DestinationUnavailable as exc:
        _finalize_failed(db, payout, str(exc), user_id)
        return []
    result = provider.send(payout, destination)
    if result.provider_status:
        payout.provider_status = result.provider_status[:100]
    if result.status == PayoutStatusEnum.SENT:
        return _finalize_sent(db, payout, result.provider_reference, user_id)
    if result.status == PayoutStatusEnum.FAILED:
        _finalize_failed(db, payout, result.failure_reason or "Provider reported failure", user_id)
        return []
    if result.provider_reference:
        payout.provider_reference = result.provider_reference
    db.flush()
    return []


def needs_remote_submit(payout: Payout) -> bool:
    """True when the endpoint must call payout_rails_service.submit_payouts after commit."""
    if payout.status != PayoutStatusEnum.PENDING:
        return False
    try:
        from src.services.payout_providers import get_provider_by_name

        return get_provider_by_name(payout.provider).is_remote
    except ProviderConfigurationError:
        return False


def create_settlement_payouts(
    db: Session,
    payable_ids: List[int],
    method: Optional[PayoutMethodEnum],
    user_id: Optional[int],
    provider_name: Optional[str] = None,
    destination: Optional[dict] = None,
    destination_note: Optional[str] = None,
    payout_account_id: Optional[int] = None,
) -> Tuple[List[Payout], List[Dict[str, Any]]]:
    """
    Create one PENDING payout per transporter for the given APPROVED payables and hand each to
    the payout provider. Each payout goes to the transporter's VERIFIED payout account (method None =
    the default account's method) unless CS gives a destination override with an audit note.
    Remote providers are submitted by the caller after commit (see needs_remote_submit).
    Returns (payouts, notification messages to publish after commit).
    """
    if method is not None:
        _check_method_allowed(method)
    payables = _lock_many(db, TransporterPayable, payable_ids)
    found = {p.id for p in payables}
    missing = set(payable_ids) - found
    if missing:
        raise _not_found(f"Payables not found: {sorted(missing)}", "PAYABLE_NOT_FOUND")
    for p in payables:
        if p.status != PayableStatusEnum.APPROVED:
            raise _conflict(f"Payable {p.id} is {p.status.value}, not approved", "PAYABLE_NOT_APPROVED")
        if p.payout_id is not None:
            raise _conflict(f"Payable {p.id} is already in payout {p.payout_id}", "PAYABLE_IN_PAYOUT")

    # An approved advance (not disbursed yet) would be missed by the deduction: settle it first
    item_ids = [p.ship_item_id for p in payables]
    open_adv = db.scalars(
        select(FuelAdvance.ship_item_id).where(
            FuelAdvance.ship_item_id.in_(item_ids),
            FuelAdvance.deleted.is_(False),
            FuelAdvance.status.in_((FuelAdvanceStatusEnum.REQUESTED, FuelAdvanceStatusEnum.APPROVED)),
        )
    ).all()
    if open_adv:
        raise _conflict(
            f"Ship items {sorted(set(open_adv))} have fuel advances still requested/approved; "
            "reject or disburse them first",
            "FUEL_ADVANCE_UNSETTLED",
        )

    by_transporter: Dict[int, List[TransporterPayable]] = defaultdict(list)
    for p in payables:
        _apply_advances(db, p)  # pick up any advance / claim deduction since approval
        if _has_open_claims(db, p.ship_item_id):
            raise _conflict(f"Payable {p.id} has an open claim", "PAYABLE_HAS_OPEN_CLAIM")
        by_transporter[p.organization_id].append(p)
    if (destination or payout_account_id) and len(by_transporter) > 1:
        raise _bad_request(
            "A destination / payout account can only be given for payables of a single transporter",
            "DESTINATION_MULTIPLE_TRANSPORTERS",
        )
    targets = {
        tid: _payout_target(db, tid, method, provider_name, payout_account_id, destination, destination_note)
        for tid in sorted(by_transporter)
    }

    batch_reference = f"B{utcnow().strftime('%Y%m%d%H%M%S')}"
    payouts: List[Payout] = []
    messages: List[Dict[str, Any]] = []
    for transporter_id, items in sorted(by_transporter.items()):
        amount = q2(sum((p.net_amount for p in items), ZERO))
        if amount <= 0:
            raise _bad_request(
                f"Payout amount for transporter {transporter_id} is {amount}; nothing to pay",
                "PAYOUT_AMOUNT_NOT_POSITIVE",
            )
        target = targets[transporter_id]
        payout = Payout(
            organization_id=transporter_id,
            batch_reference=batch_reference,
            purpose=PayoutPurposeEnum.SETTLEMENT,
            amount=amount,
            currency=items[0].currency,
            method=target.method,
            provider=target.provider.name,
            destination=target.destination,
            payout_account_id=target.payout_account_id,
            destination_override_note=target.override_note,
            status=PayoutStatusEnum.PENDING,
            created_by_user_id=user_id,
            covered_payable_ids=[p.id for p in items],
        )
        db.add(payout)
        db.flush()
        payout.reference = f"{finance_settings.payout_reference_prefix}-{payout.id:06d}"
        for p in items:
            p.payout_id = payout.id
        db.flush()
        messages.extend(_dispatch(db, payout, target.provider, user_id))
        payouts.append(payout)
    return payouts, messages


def _finalize_sent(db: Session, payout: Payout, provider_reference: Optional[str], user_id: Optional[int]) -> List[Dict[str, Any]]:
    """Caller holds the payout lock and has checked it is PENDING or PROCESSING."""
    now = utcnow()
    payout.status = PayoutStatusEnum.SENT
    payout.sent_at = now
    payout.provider_reference = provider_reference or payout.provider_reference
    payout.confirmed_by_user_id = user_id
    payout.failure_reason = None

    if payout.purpose == PayoutPurposeEnum.SETTLEMENT:
        payables = _lock_many(db, TransporterPayable, payout.covered_payable_ids or [])
        for p in payables:
            if p.payout_id != payout.id:
                continue
            p.status = PayableStatusEnum.PAID
            p.paid_at = now
            advances = db.scalars(
                select(FuelAdvance)
                .where(
                    FuelAdvance.payable_id == p.id,
                    FuelAdvance.status == FuelAdvanceStatusEnum.DISBURSED,
                    FuelAdvance.deleted.is_(False),
                )
                .with_for_update()
            ).all()
            for adv in advances:
                adv.status = FuelAdvanceStatusEnum.SETTLED
                adv.settled_at = now
    elif payout.purpose == PayoutPurposeEnum.FUEL_ADVANCE and payout.fuel_advance_id:
        adv = _lock(db, FuelAdvance, payout.fuel_advance_id)
        if adv is not None and adv.status == FuelAdvanceStatusEnum.APPROVED:
            adv.status = FuelAdvanceStatusEnum.DISBURSED
            adv.disbursed_at = now
            db.flush()
            # Item already delivered and its payable still editable -> deduct now
            payable = db.scalars(
                select(TransporterPayable)
                .where(TransporterPayable.ship_item_id == adv.ship_item_id)
                .with_for_update()
            ).one_or_none()
            if payable is not None and payable.payout_id is None and payable.status != PayableStatusEnum.PAID:
                _apply_advances(db, payable)
    db.flush()

    return [
        build_notification_message(
            NotificationEvent.PAYOUT_SENT,
            [{"organization_id": payout.organization_id}],
            {
                "payout_reference": payout.reference,
                "purpose": payout.purpose.value,
                "amount": f"{payout.amount:.2f}",
                "currency": payout.currency,
                "method": payout.method.value,
                "provider_reference": payout.provider_reference,
                "payable_count": len(payout.covered_payable_ids or []),
            },
        )
    ]


def _finalize_failed(db: Session, payout: Payout, reason: str, user_id: Optional[int]) -> None:
    payout.status = PayoutStatusEnum.FAILED
    payout.failed_at = utcnow()
    payout.failure_reason = reason[:500]
    payout.confirmed_by_user_id = user_id
    if payout.purpose == PayoutPurposeEnum.SETTLEMENT:
        # Release payables so they can go into a new payout (they stay APPROVED)
        for p in _lock_many(db, TransporterPayable, payout.covered_payable_ids or []):
            if p.payout_id == payout.id:
                p.payout_id = None
    elif payout.fuel_advance_id:
        adv = _lock(db, FuelAdvance, payout.fuel_advance_id)
        if adv is not None and adv.payout_id == payout.id:
            adv.payout_id = None  # stays APPROVED; CS can disburse again
    db.flush()


def mark_payout_sent(
    db: Session, payout_id: int, provider_reference: Optional[str], user_id: Optional[int]
) -> Tuple[Payout, List[Dict[str, Any]]]:
    """PENDING / PROCESSING -> SENT (CS confirmation, signed callback or reconciliation). Row-locked."""
    payout = _lock(db, Payout, payout_id)
    if payout is None:
        raise _not_found(f"Payout {payout_id} not found", "PAYOUT_NOT_FOUND")
    if payout.status not in IN_FLIGHT_PAYOUT_STATUSES:
        raise _conflict(f"Payout {payout_id} is {payout.status.value}, not pending/processing", "PAYOUT_NOT_PENDING")
    return payout, _finalize_sent(db, payout, provider_reference, user_id)


def mark_payout_failed(
    db: Session, payout_id: int, reason: str, user_id: Optional[int], confirm_not_paid: bool = False
) -> Payout:
    """
    PENDING -> FAILED, or PROCESSING -> FAILED when the caller confirms no money left (CS checked the
    provider / bank; callbacks and reconciliation pass True on a definite provider failure).
    The covered payables are released so they can be paid by a new payout.
    """
    payout = _lock(db, Payout, payout_id)
    if payout is None:
        raise _not_found(f"Payout {payout_id} not found", "PAYOUT_NOT_FOUND")
    if payout.status == PayoutStatusEnum.PROCESSING and not confirm_not_paid:
        raise _conflict(
            f"Payout {payout_id} is processing at {payout.provider}; confirm with the provider that no money "
            "was sent and retry with confirm_not_paid=true",
            "PAYOUT_PROCESSING",
        )
    if payout.status not in IN_FLIGHT_PAYOUT_STATUSES:
        raise _conflict(f"Payout {payout_id} is {payout.status.value}, not pending/processing", "PAYOUT_NOT_PENDING")
    _finalize_failed(db, payout, reason, user_id)
    return payout


# ---------------------------------------------------------------------------
# Fuel advances
# ---------------------------------------------------------------------------
@dataclass
class FuelAdvanceAllowance:
    ship_item_id: int
    gross_freight: Decimal
    max_pct: Decimal
    max_allowed: Decimal
    already_committed: Decimal
    remaining: Decimal
    eligible: bool
    reason: Optional[str] = None


def get_fuel_advance_allowance(db: Session, item: ShipItem) -> FuelAdvanceAllowance:
    gross = q2(item.computed_price)
    pct = Decimal(str(finance_settings.fuel_advance_max_pct))
    max_allowed = q2(gross * pct)
    committed = db.scalar(
        select(
            func.coalesce(
                func.sum(func.coalesce(FuelAdvance.approved_amount, FuelAdvance.requested_amount)), 0
            )
        ).where(
            FuelAdvance.ship_item_id == item.id,
            FuelAdvance.deleted.is_(False),
            FuelAdvance.status.in_(COUNTED_ADVANCE_STATUSES),
        )
    )
    committed = q2(committed)
    remaining = max(q2(max_allowed - committed), ZERO)

    eligible, reason = True, None
    if item.status not in FUEL_ADVANCE_ITEM_STATUSES:
        eligible, reason = False, f"Ship item is {item.status.value}; advances need started or picked_up"
    elif item.payment is None or not item.payment.paid:
        eligible, reason = False, "Commission for this ship item is not paid"
    elif db.scalar(select(TransporterPayable.id).where(TransporterPayable.ship_item_id == item.id)):
        eligible, reason = False, "Ship item is already settled for delivery"
    elif remaining <= 0:
        eligible, reason = False, "Fuel advance limit reached"
    return FuelAdvanceAllowance(item.id, gross, pct, max_allowed, committed, remaining, eligible, reason)


def _transporter_item(db: Session, ship_item_id: int, transporter_id: int, lock: bool = False) -> ShipItem:
    item = _lock(db, ShipItem, ship_item_id) if lock else db.get(ShipItem, ship_item_id)
    # Same 404 for "missing" and "not yours" so ids of other tenants are not disclosed
    if item is None or item.deleted or item.transporter_id != transporter_id:
        raise _not_found("Ship item not found", "SHIP_ITEM_NOT_FOUND")
    return item


def fuel_advance_allowance_for_transporter(db: Session, ship_item_id: int, transporter_id: int) -> FuelAdvanceAllowance:
    return get_fuel_advance_allowance(db, _transporter_item(db, ship_item_id, transporter_id))


def request_fuel_advance(
    db: Session,
    transporter_id: int,
    ship_item_id: int,
    amount: Decimal,
    reason: Optional[str],
    user_id: Optional[int],
) -> FuelAdvance:
    item = _transporter_item(db, ship_item_id, transporter_id, lock=True)  # serialises requests per item
    allowance = get_fuel_advance_allowance(db, item)
    amount = q2(amount)
    if not allowance.eligible:
        raise _bad_request(allowance.reason or "Not eligible for a fuel advance", "FUEL_ADVANCE_NOT_ELIGIBLE")
    if amount <= 0:
        raise _bad_request("Amount must be positive", "INVALID_AMOUNT")
    if amount > allowance.remaining:
        raise _bad_request(
            f"Requested {amount} exceeds remaining allowance {allowance.remaining} "
            f"({allowance.max_pct * 100:.0f}% of freight)",
            "FUEL_ADVANCE_LIMIT_EXCEEDED",
        )
    adv = FuelAdvance(
        organization_id=transporter_id,
        ship_item_id=item.id,
        ship_id=item.ship_id,
        currency=item.currency or finance_settings.currency,
        requested_amount=amount,
        max_allowed=allowance.max_allowed,
        status=FuelAdvanceStatusEnum.REQUESTED,
        reason=reason,
        requested_by_user_id=user_id,
    )
    db.add(adv)
    db.flush()
    return adv


def approve_fuel_advance(
    db: Session, advance_id: int, user_id: Optional[int], approved_amount: Optional[Decimal] = None
) -> Tuple[FuelAdvance, List[Dict[str, Any]]]:
    adv = _lock(db, FuelAdvance, advance_id)
    if adv is None:
        raise _not_found(f"Fuel advance {advance_id} not found", "FUEL_ADVANCE_NOT_FOUND")
    if adv.status != FuelAdvanceStatusEnum.REQUESTED:
        raise _conflict(f"Fuel advance {advance_id} is {adv.status.value}", "FUEL_ADVANCE_NOT_REQUESTED")
    item = _lock(db, ShipItem, adv.ship_item_id)
    if item is None or item.status not in FUEL_ADVANCE_ITEM_STATUSES:
        raise _bad_request("Ship item is no longer in transit", "FUEL_ADVANCE_NOT_ELIGIBLE")
    amount = q2(approved_amount if approved_amount is not None else adv.requested_amount)
    if amount <= 0 or amount > q2(adv.requested_amount):
        raise _bad_request("Approved amount must be > 0 and <= requested amount", "INVALID_AMOUNT")
    # Allowance excluding this advance itself
    allowance = get_fuel_advance_allowance(db, item)
    remaining_without_self = allowance.remaining + q2(adv.requested_amount)
    if amount > min(remaining_without_self, allowance.max_allowed):
        raise _bad_request(f"Approved amount exceeds allowance {remaining_without_self}", "FUEL_ADVANCE_LIMIT_EXCEEDED")
    adv.status = FuelAdvanceStatusEnum.APPROVED
    adv.approved_amount = amount
    adv.reviewed_by_user_id = user_id
    adv.reviewed_at = utcnow()
    db.flush()
    msg = build_notification_message(
        NotificationEvent.FUEL_ADVANCE_APPROVED,
        [{"organization_id": adv.organization_id}],
        {
            "fuel_advance_id": adv.id,
            "ship_item_id": adv.ship_item_id,
            "amount": f"{amount:.2f}",
            "currency": adv.currency,
        },
    )
    return adv, [msg]


def reject_fuel_advance(db: Session, advance_id: int, user_id: Optional[int], reason: str) -> FuelAdvance:
    adv = _lock(db, FuelAdvance, advance_id)
    if adv is None:
        raise _not_found(f"Fuel advance {advance_id} not found", "FUEL_ADVANCE_NOT_FOUND")
    if adv.status not in (FuelAdvanceStatusEnum.REQUESTED, FuelAdvanceStatusEnum.APPROVED) or adv.payout_id:
        raise _conflict(f"Fuel advance {advance_id} cannot be rejected now", "FUEL_ADVANCE_NOT_REJECTABLE")
    adv.status = FuelAdvanceStatusEnum.REJECTED
    adv.rejection_reason = reason
    adv.reviewed_by_user_id = user_id
    adv.reviewed_at = utcnow()
    db.flush()
    return adv


def disburse_fuel_advance(
    db: Session,
    advance_id: int,
    method: Optional[PayoutMethodEnum],
    user_id: Optional[int],
    provider_name: Optional[str] = None,
    destination: Optional[dict] = None,
    destination_note: Optional[str] = None,
    payout_account_id: Optional[int] = None,
) -> Tuple[FuelAdvance, Payout, List[Dict[str, Any]]]:
    if method is not None:
        _check_method_allowed(method)
    adv = _lock(db, FuelAdvance, advance_id)
    if adv is None:
        raise _not_found(f"Fuel advance {advance_id} not found", "FUEL_ADVANCE_NOT_FOUND")
    if adv.status != FuelAdvanceStatusEnum.APPROVED:
        raise _conflict(f"Fuel advance {advance_id} is {adv.status.value}, not approved", "FUEL_ADVANCE_NOT_APPROVED")
    if adv.payout_id is not None:
        raise _conflict(f"Fuel advance {advance_id} already has payout {adv.payout_id}", "FUEL_ADVANCE_IN_PAYOUT")
    payable = db.scalars(
        select(TransporterPayable).where(TransporterPayable.ship_item_id == adv.ship_item_id).with_for_update()
    ).one_or_none()
    if payable is not None and (payable.payout_id is not None or payable.status == PayableStatusEnum.PAID):
        raise _conflict("The ship item's payable is already being paid; the advance can't be deducted",
                        "PAYABLE_IN_PAYOUT")

    target = _payout_target(db, adv.organization_id, method, provider_name, payout_account_id, destination,
                            destination_note)
    payout = Payout(
        organization_id=adv.organization_id,
        purpose=PayoutPurposeEnum.FUEL_ADVANCE,
        amount=q2(adv.approved_amount),
        currency=adv.currency,
        method=target.method,
        provider=target.provider.name,
        destination=target.destination,
        payout_account_id=target.payout_account_id,
        destination_override_note=target.override_note,
        status=PayoutStatusEnum.PENDING,
        created_by_user_id=user_id,
        fuel_advance_id=adv.id,
        covered_payable_ids=[],
    )
    db.add(payout)
    db.flush()
    payout.reference = f"{finance_settings.payout_reference_prefix}-{payout.id:06d}"
    adv.payout_id = payout.id
    adv.disbursement_method = target.method
    db.flush()
    messages = _dispatch(db, payout, target.provider, user_id)
    return adv, payout, messages


# ---------------------------------------------------------------------------
# Transporter statement
# ---------------------------------------------------------------------------
@dataclass
class TransporterStatement:
    transporter_id: int
    date_from: Optional[datetime]
    date_to: Optional[datetime]
    payables: List[TransporterPayable] = field(default_factory=list)
    fuel_advances: List[FuelAdvance] = field(default_factory=list)
    payouts: List[Payout] = field(default_factory=list)
    totals: Dict[str, Decimal] = field(default_factory=dict)


def build_transporter_statement(
    db: Session, transporter_id: int, date_from: Optional[datetime] = None, date_to: Optional[datetime] = None
) -> TransporterStatement:
    def _range(stmt, col):
        if date_from is not None:
            stmt = stmt.where(col >= date_from)
        if date_to is not None:
            stmt = stmt.where(col <= date_to)
        return stmt

    payables = list(db.scalars(_range(
        select(TransporterPayable).where(
            TransporterPayable.organization_id == transporter_id, TransporterPayable.deleted.is_(False)
        ), TransporterPayable.delivered_at).order_by(TransporterPayable.delivered_at)).all())
    advances = list(db.scalars(_range(
        select(FuelAdvance).where(FuelAdvance.organization_id == transporter_id, FuelAdvance.deleted.is_(False)),
        FuelAdvance.created_at).order_by(FuelAdvance.created_at)).all())
    payouts = list(db.scalars(_range(
        select(Payout).where(Payout.organization_id == transporter_id, Payout.deleted.is_(False)),
        Payout.created_at).order_by(Payout.created_at)).all())

    def _sum(values) -> Decimal:
        return q2(sum((Decimal(str(v)) for v in values), ZERO))

    # Balance is always computed over all time (not the date range)
    outstanding = db.scalar(select(func.coalesce(func.sum(TransporterPayable.net_amount), 0)).where(
        TransporterPayable.organization_id == transporter_id,
        TransporterPayable.deleted.is_(False),
        TransporterPayable.status.in_(UNPAID_PAYABLE_STATUSES),
    ))
    undeducted_adv = db.scalar(select(func.coalesce(func.sum(FuelAdvance.approved_amount), 0)).where(
        FuelAdvance.organization_id == transporter_id,
        FuelAdvance.deleted.is_(False),
        FuelAdvance.status == FuelAdvanceStatusEnum.DISBURSED,
        FuelAdvance.payable_id.is_(None),
    ))
    totals = {
        "gross_earned": _sum(p.gross_amount for p in payables),
        "commission_deducted": _sum(p.commission_deducted for p in payables),
        "fuel_advance_deducted": _sum(p.fuel_advance_deducted for p in payables),
        "claim_deducted": _sum((p.claim_deducted or 0) for p in payables),
        "net_earned": _sum(p.net_amount for p in payables),
        "paid_out": _sum(p.amount for p in payouts if p.status == PayoutStatusEnum.SENT),
        "pending_payouts": _sum(p.amount for p in payouts if p.status in IN_FLIGHT_PAYOUT_STATUSES),
        "outstanding_payables": q2(outstanding),
        "advances_not_yet_deducted": q2(undeducted_adv),
        "balance_due": q2(Decimal(str(outstanding)) - Decimal(str(undeducted_adv))),
    }
    return TransporterStatement(transporter_id, date_from, date_to, payables, advances, payouts, totals)


# ---------------------------------------------------------------------------
# Daily job
# ---------------------------------------------------------------------------
def run_payout_sla_check(db: Session, now: Optional[datetime] = None) -> Tuple[Dict[str, int], List[Dict[str, Any]]]:
    """
    1. Backfill payables for delivered ship items without one (only items updated since
       FINANCE_LEDGER_START_AT; disabled when unset).
    2. Flag unpaid payables past due_at (sla_breached_at) and alert ops + transporter.
    3. Issue monthly draft invoices whose period has ended.
    4. Move ISSUED invoices past due_date to OVERDUE and notify the shipper (+ ops).
    Flushes only; the caller commits. Returns (counts, messages).
    """
    now = now or utcnow()
    today = now.date()
    counts = {"backfilled": 0, "sla_breached": 0, "monthly_issued": 0, "invoices_overdue": 0}
    messages: List[Dict[str, Any]] = []

    if finance_settings.ledger_start_at is not None:
        start = _as_aware(finance_settings.ledger_start_at)
        missing = db.scalars(
            select(ShipItem.id)
            .outerjoin(TransporterPayable, TransporterPayable.ship_item_id == ShipItem.id)
            .where(
                ShipItem.status == ShipItemStatusEnum.DELIVERED,
                ShipItem.deleted.is_(False),
                ShipItem.updated_at >= start,
                TransporterPayable.id.is_(None),
            )
            .limit(500)
        ).all()
        for item_id in missing:
            item = db.get(ShipItem, item_id)
            payable = on_ship_item_delivered(db, item_id, delivered_at=item.updated_at if item else None)
            messages.extend(getattr(payable, "_pending_messages", []))
            counts["backfilled"] += 1

    counts["claim_deductions_applied"] = 0
    try:
        from src.services import claims_service

        held = db.scalars(
            select(TransporterPayable.id).where(
                TransporterPayable.deleted.is_(False),
                TransporterPayable.status == PayableStatusEnum.ON_HOLD,
                TransporterPayable.payout_id.is_(None),
            ).limit(500)
        ).all()
        for pid in held:
            payable = _lock(db, TransporterPayable, pid)
            if payable is None or claims_service.pending_claim_deductions(db, payable.ship_item_id) <= 0:
                continue
            try:
                with db.begin_nested():
                    apply_claim_deductions(db, pid)
                counts["claim_deductions_applied"] += 1
            except Exception as exc:
                _log().error(f"payout_sla_check: payable {pid}: claim deduction failed: {type(exc).__name__}")
    except Exception as exc:  # never block the SLA check on the claims sweep
        _log().error(f"payout_sla_check: claim deduction sweep failed: {type(exc).__name__}: {exc}")

    breached = db.scalars(
        select(TransporterPayable)
        .where(
            TransporterPayable.deleted.is_(False),
            TransporterPayable.status.in_((PayableStatusEnum.PENDING, PayableStatusEnum.APPROVED)),
            TransporterPayable.due_at < now,
            TransporterPayable.sla_breached_at.is_(None),
        )
        .with_for_update(skip_locked=True)
    ).all()
    for p in breached:
        p.sla_breached_at = now
        counts["sla_breached"] += 1
        ctx = {
            "payable_id": p.id,
            "ship_item_id": p.ship_item_id,
            "transporter_id": p.organization_id,
            "net_amount": f"{p.net_amount:.2f}",
            "currency": p.currency,
            "due_at": p.due_at.isoformat(),
            "status": p.status.value,
        }
        ops = _notify_ops(EVENT_PAYOUT_SLA_BREACHED, ctx)
        if ops:
            messages.append(ops)

    monthly = db.scalars(
        select(ShipperInvoice)
        .where(
            ShipperInvoice.deleted.is_(False),
            ShipperInvoice.status == ShipperInvoiceStatusEnum.DRAFT,
            ShipperInvoice.billing_cycle == BillingCycleEnum.MONTHLY,
            ShipperInvoice.period_end < today,
        )
        .with_for_update(skip_locked=True)
    ).all()
    for inv in monthly:
        _recalc_invoice(db, inv)
        if inv.amount <= 0:
            continue
        messages.extend(issue_invoice(db, inv, now))
        counts["monthly_issued"] += 1

    overdue = db.scalars(
        select(ShipperInvoice)
        .where(
            ShipperInvoice.deleted.is_(False),
            ShipperInvoice.status == ShipperInvoiceStatusEnum.ISSUED,
            ShipperInvoice.due_date < today,
        )
        .with_for_update(skip_locked=True)
    ).all()
    for inv in overdue:
        inv.status = ShipperInvoiceStatusEnum.OVERDUE
        inv.overdue_notified_at = now
        counts["invoices_overdue"] += 1
        ctx = {
            "invoice_number": inv.invoice_number,
            "amount": f"{inv.amount:.2f}",
            "currency": inv.currency,
            "due_date": inv.due_date.isoformat() if inv.due_date else None,
            "shipper_id": inv.organization_id,
        }
        messages.append(_notify_org(EVENT_INVOICE_OVERDUE, inv.organization_id, ctx))
        ops = _notify_ops(EVENT_INVOICE_OVERDUE, ctx)
        if ops:
            messages.append(ops)

    db.flush()
    return counts, messages
