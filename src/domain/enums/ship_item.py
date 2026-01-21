from __future__ import annotations
from enum import Enum

class ShipItemDocumentTypeEnum(Enum):
    PROOF_OF_DELIVERY = "proof_of_delivery"
    CONTAINER_INTERCHANGE_DOCUMENT = "container_interchange_document"



class ShipItemStatusEnum(Enum):
    CREATED = "created"
    PRICED = "priced"
    ACCEPTED_BY_SHIPPER = "accepted_by_shipper"
    REJECTED_BY_SHIPPER = "rejected_by_shipper"

