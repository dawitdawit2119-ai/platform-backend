from __future__ import annotations
from enum import Enum


class LoadOfferStatusEnum(Enum):
    OFFERED = "offered"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class LoadOfferPriceSourceEnum(Enum):
    QUOTE = "quote"          # transporter's own active price quote
    CONTRACT = "contract"    # shipper contract rate


class ContractRateStatusEnum(Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    INACTIVE = "inactive"
    EXPIRED = "expired"


class ContractPriceUnitEnum(Enum):
    PER_LOAD = "per_load"            # one truck (ship item)
    PER_CONTAINER = "per_container"


class EstimateConfidenceEnum(Enum):
    CONTRACT = "contract"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    NONE = "none"
