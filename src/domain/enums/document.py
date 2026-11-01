
from __future__ import annotations
from enum import Enum


class DocumentTypeEnum(Enum):
    TRADE_LICENCE = "trade_licence"
    AUTHORISED_CONTACT_PERSON_COMPANY_ID = "authorised_contact_person_company_id"
    LIBRE = "libre"
    DRIVER_ID = "driver_id"
    DRIVER_LICENSE = "driver_license"
    OTHER = "other"


class ShipDocumentTypeEnum(str, Enum):
    BILL_OF_LADING = "BILL_OF_LADING"
    PACKING_LIST = "PACKING_LIST"
    OTHER = "OTHER"


class DocumentStatusEnum(Enum):
    APPROVED = "approved"
    PENDING = "pending"
    IN_ACTIVE = "in_active"
    # Explicit rejection (used by the proof-of-payment review; stored as "REJECTED", fits length 50)
    REJECTED = "rejected"

# FIXME add eum
class DocumentEntityType(Enum):
    ORGANIZATION = "organization"
    DRIVER = "driver"
    TRUCK = "truck"