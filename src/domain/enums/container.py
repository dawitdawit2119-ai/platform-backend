from __future__ import annotations
from enum import Enum


#1 truck can load 2 - 20ft. container
#  
class ContainerSizeEnum(Enum):
    TWENTY_FEET = "twenty_feet"
    FORTY_FEET  = "forty_feet"


class ContainerTypeEnum(Enum):
    DRY = "dry"
    REEFER = "reefer"
    OPEN_TOP = "open_top"
    TANK = "tank"

class ContainerWeightUnitEnum(Enum):
    KG = "kg"
    TONS = "tons"
    LBS = "lbs"

class ContainerStatusEnum(Enum):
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