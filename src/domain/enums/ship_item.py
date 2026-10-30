from __future__ import annotations
from enum import Enum

class ShipItemDocumentTypeEnum(Enum):
    PROOF_OF_DELIVERY = "proof_of_delivery"
    CONTAINER_INTERCHANGE_DOCUMENT = "container_interchange_document"
    PROOF_OF_DELIVERY_OF_DOCUMENT = "proof_of_delivery_of_document"




class ShipItemStatusEnum(Enum):
    CREATED = "created"
    PRICED = "priced"
    ACCEPTED_BY_SHIPPER = "accepted_by_shipper"
    REJECTED_BY_SHIPPER = "rejected_by_shipper"
    STARTED = "started" # WHEN Transporter pay comission for assigned ship items
    PICKED_UP = "picked_up" # WHEN Transporter confirms the truck has loaded the container(s)
    DELIVERED = "delivered"


