from __future__ import annotations
from enum import Enum

class ShipStatusEnum(Enum):
    CREATED = "created"
    PRICE_REQUESTED = "price_requested"
    PRICED = "priced"
    ACCEPTED_BY_SHIPPER = "accepted_by_shipper"
    REJECTED_BY_SHIPPER = "rejected_by_shipper"
    ALLOCATED = "allocated"
    READY_FOR_PICKUP = "ready_for_pickup"
    IN_TRANSIT = "in_transit"
    DELIVERED = "delivered"
    COMPLETED = "completed"