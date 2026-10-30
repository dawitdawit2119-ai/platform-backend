

from src.core.exceptions import CustomHTTPException
from src.core.tracking_utils import is_valid_tracking_number

from fastapi import status

from src.domain.enums.ship import ShipStatusEnum
from src.domain.ship_status import TRACKABLE_SHIP_STATUSES

def validate_tracking_number(tracking_number: str):
    if not is_valid_tracking_number(tracking_number):
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Invalid tracking number format: {tracking_number}. ",
            code="INVALID_TRACKING_NUMBER"
        )
    

def validate_tracking_ship_status(status: ShipStatusEnum):
    if status not in TRACKABLE_SHIP_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "This shipment is either not started yet or has already been completed. "
            "Tracking is not available for this shipment.",
            code="SHIP_NOT_TRACKABLE",
        )