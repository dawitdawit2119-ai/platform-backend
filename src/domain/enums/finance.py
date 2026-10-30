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
    """
    pending -> processing -> sent | failed   (pending -> sent/failed directly for manual / mock)

    PROCESSING means the payout has been handed to a provider (API request sent, or included in a
    bank batch file) and the outcome is not known yet. A PROCESSING or SENT payout is never
    submitted again; only reconciliation, a signed callback or CS can resolve it.
    """

    PENDING = "pending"
    PROCESSING = "processing"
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


class PayoutAccountStatusEnum(Enum):
    PENDING_VERIFICATION = "pending_verification"
    VERIFIED = "verified"
    DISABLED = "disabled"


# Methods a saved payout account can have (cash / mock need no account)
PAYOUT_ACCOUNT_METHODS = (PayoutMethodEnum.BANK_TRANSFER, PayoutMethodEnum.TELEBIRR, PayoutMethodEnum.CBE_BIRR)


class EthiopianBankEnum(Enum):
    """
    Internal bank codes (stable identifiers stored in payout_account.bank_code).
    They are NOT SWIFT / EthSwitch participant codes: map them in the bank file layout once the
    debit bank confirms which beneficiary bank identifier its corporate portal expects.
    """

    CBE = "CBE"
    AWASH = "AWASH"
    DASHEN = "DASHEN"
    ABYSSINIA = "ABYSSINIA"
    WEGAGEN = "WEGAGEN"
    NIB = "NIB"
    HIBRET = "HIBRET"
    ZEMEN = "ZEMEN"
    BUNNA = "BUNNA"
    OROMIA = "OROMIA"
    COOP_OROMIA = "COOP_OROMIA"
    ABAY = "ABAY"
    ENAT = "ENAT"
    BERHAN = "BERHAN"
    GLOBAL = "GLOBAL"
    LION = "LION"
    ADDIS_INTERNATIONAL = "ADDIS_INTERNATIONAL"
    DEBUB_GLOBAL = "DEBUB_GLOBAL"
    AMHARA = "AMHARA"
    TSEHAY = "TSEHAY"
    SIINQEE = "SIINQEE"
    GADAA = "GADAA"
    AHADU = "AHADU"
    HIJRA = "HIJRA"
    GOH_BETOCH = "GOH_BETOCH"
    ZAMZAM = "ZAMZAM"


ETHIOPIAN_BANK_NAMES = {
    EthiopianBankEnum.CBE: "Commercial Bank of Ethiopia",
    EthiopianBankEnum.AWASH: "Awash Bank",
    EthiopianBankEnum.DASHEN: "Dashen Bank",
    EthiopianBankEnum.ABYSSINIA: "Bank of Abyssinia",
    EthiopianBankEnum.WEGAGEN: "Wegagen Bank",
    EthiopianBankEnum.NIB: "Nib International Bank",
    EthiopianBankEnum.HIBRET: "Hibret Bank (formerly United Bank)",
    EthiopianBankEnum.ZEMEN: "Zemen Bank",
    EthiopianBankEnum.BUNNA: "Bunna Bank",
    EthiopianBankEnum.OROMIA: "Oromia Bank",
    EthiopianBankEnum.COOP_OROMIA: "Cooperative Bank of Oromia",
    EthiopianBankEnum.ABAY: "Abay Bank",
    EthiopianBankEnum.ENAT: "Enat Bank",
    EthiopianBankEnum.BERHAN: "Berhan Bank",
    EthiopianBankEnum.GLOBAL: "Global Bank Ethiopia",
    EthiopianBankEnum.LION: "Lion International Bank",
    EthiopianBankEnum.ADDIS_INTERNATIONAL: "Addis International Bank",
    EthiopianBankEnum.DEBUB_GLOBAL: "Debub Global Bank",
    EthiopianBankEnum.AMHARA: "Amhara Bank",
    EthiopianBankEnum.TSEHAY: "Tsehay Bank",
    EthiopianBankEnum.SIINQEE: "Siinqee Bank",
    EthiopianBankEnum.GADAA: "Gadaa Bank",
    EthiopianBankEnum.AHADU: "Ahadu Bank",
    EthiopianBankEnum.HIJRA: "Hijra Bank",
    EthiopianBankEnum.GOH_BETOCH: "Goh Betoch Bank",
    EthiopianBankEnum.ZAMZAM: "ZamZam Bank",
}


class BankBatchFormatEnum(Enum):
    CSV = "csv"
    FIXED_WIDTH = "fixed_width"


class ProviderEventResultEnum(Enum):
    """Outcome of one provider callback (payout_provider_event.result)."""

    APPLIED = "applied"        # payout moved to sent / failed
    NO_CHANGE = "no_change"    # payout already in that state, or provider says still processing
    CONFLICT = "conflict"      # callback contradicts a final state (ops alerted, nothing changed)
    UNKNOWN_PAYOUT = "unknown_payout"
