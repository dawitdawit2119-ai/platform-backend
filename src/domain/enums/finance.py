"""Enums for settlement, payouts, fuel advances, insurance and quote acceptance."""
from __future__ import annotations

from enum import Enum


class BillingCycleEnum(Enum):
    PER_SHIP = "per_ship"   # one invoice per shipment, issued when every item is delivered
    MONTHLY = "monthly"     # one invoice per calendar month, issued by the daily job after month end


class ShipperInvoiceStatusEnum(Enum):
    DRAFT = "draft"
    ISSUED = "issued"
    PAID = "paid"
    OVERDUE = "overdue"


class InvoiceLineTypeEnum(Enum):
    FREIGHT = "freight"
    RETURNING_FEE = "returning_fee"
    INSURANCE = "insurance"


class PayableStatusEnum(Enum):
    PENDING = "pending"
    APPROVED = "approved"
    PAID = "paid"
    ON_HOLD = "on_hold"


class PayoutStatusEnum(Enum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"


class PayoutMethodEnum(Enum):
    BANK_TRANSFER = "bank_transfer"
    TELEBIRR = "telebirr"
    CBE_BIRR = "cbe_birr"
    CASH = "cash"
    MOCK = "mock"


class PayoutPurposeEnum(Enum):
    SETTLEMENT = "settlement"       # pays approved TransporterPayables
    FUEL_ADVANCE = "fuel_advance"   # disburses one FuelAdvance


class FuelAdvanceStatusEnum(Enum):
    REQUESTED = "requested"
    APPROVED = "approved"
    REJECTED = "rejected"
    DISBURSED = "disbursed"
    SETTLED = "settled"


class ShipInsuranceStatusEnum(Enum):
    QUOTED = "quoted"
    ACTIVE = "active"
    CLAIMED = "claimed"
    CANCELLED = "cancelled"
