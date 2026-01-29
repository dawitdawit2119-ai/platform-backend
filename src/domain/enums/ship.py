from __future__ import annotations
from enum import Enum

class ShipStatusEnum(Enum):
    CREATED = "created" # When Shipper Create it
    PRICE_REQUESTED = "price_requested" # When Shipper assign container and request for price
    PRICED = "priced" # When CS set price for all containers and create ship items
    ACCEPTED_BY_SHIPPER = "accepted_by_shipper" # When Shipper select ship items and confirm
    REJECTED_BY_SHIPPER = "rejected_by_shipper"
    ALLOCATED = "allocated" 
    READY_FOR_PICKUP = "ready_for_pickup"
    IN_TRANSIT = "in_transit"
    DELIVERED = "delivered"
    COMPLETED = "completed" # When all ship items delivered