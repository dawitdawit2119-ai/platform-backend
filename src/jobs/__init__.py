from __future__ import annotations

from typing import Dict
from typing import Type

from src.jobs.base import Job
from src.jobs.dispatch_shipment import DispatchShipment
from src.jobs.shipment_gps_tracker import ShipmentGpsTracker
from src.jobs.validate_quote_validity import ValidateQuoteValidity


# Registry mapping job names to job classes
JOB_REGISTRY: Dict[str, Type[Job]] = {
    "dispatch_shipment": DispatchShipment,
    "shipment_gps_tracker": ShipmentGpsTracker,
    "validate_quote_validity": ValidateQuoteValidity,


}

__all__ = [
    "DispatchShipment",
    "Job",
    "JOB_REGISTRY",
    "ShipmentGpsTracker",
    "ValidateQuoteValidity",
]
