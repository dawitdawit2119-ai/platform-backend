
from __future__ import annotations
from enum import Enum


class DocumentTypeEnum(Enum):
    TRADE_LICENCE = "trade_licence"
    ID = "id"
    OTHER = "other"


class ShipDocumentTypeEnum(str, Enum):
    BILL_OF_LADING = "BILL_OF_LADING"
    COMMERCIAL_INVOICE = "COMMERCIAL_INVOICE"
    PACKING_LIST = "PACKING_LIST"
    DELIVERY_NOTE = "DELIVERY_NOTE"
    INSURANCE_CERTIFICATE = "INSURANCE_CERTIFICATE"
    CUSTOMS_DECLARATION = "CUSTOMS_DECLARATION"
    # Compliance / Legal
    LICENSE = "LICENSE"
    PERMIT = "PERMIT"
    # Misc / fallback
    OTHER = "OTHER"


class DocumentStatusEnum(Enum):
    APPROVED = "approved"
    PENDING = "pending"
    IN_ACTIVE = "in_active"


class DocumentEntityType(Enum):
    ORGANIZATION = "organization"
    DRIVER = "driver"
    TRUCK = "truck"