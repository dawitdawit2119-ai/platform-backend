from __future__ import annotations
from enum import Enum

class PaymentTypeEnum(Enum):
    COMMISSION = "commission"

class PaymentMethodEnum(Enum):
    TELE_BIRR = "tele_birr"


from enum import Enum

class ConfirmationMethodEnum(str, Enum):
    MANUAL = "manual"     # Staff/admin manually marks as paid (e.g., after cash/bank transfer)
    SYSTEM = "system"     # Automatically confirmed via gateway callback (TeleBirr, etc.)
    # Future options: PENDING = "PENDING", FAILED = "FAILED", REFUNDED = "REFUNDED", etc.