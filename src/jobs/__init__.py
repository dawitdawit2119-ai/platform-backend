from __future__ import annotations

from typing import Dict
from typing import Type

from src.jobs.base import Job
from src.jobs.dispatch_shipment import DispatchShipment
from src.jobs.shipment_gps_tracker import ShipmentGpsTracker
from src.jobs.validate_quote_validity import ValidateQuoteValidity
from src.jobs.send_shipment_created_email import SendShipmentCreatedEmail
from src.jobs.send_price_requested_email import SendPriceRequestedEmail
from src.jobs.send_price_confirmed_email import SendPriceConfirmedEmail
from src.jobs.send_ship_accepted_email import SendShipAcceptedEmailToShipper
from src.jobs.send_commission_email import SendCommissionEmailToTransporter
from src.jobs.send_commission_paid_email import SendCommissionPaidEmail
from src.jobs.send_transporter_moving_email import SendTransporterMovingEmail
from src.jobs.send_ship_completed_email import SendShipCompletedEmail




# Registry mapping job names to job classes
JOB_REGISTRY: Dict[str, Type[Job]] = {
    "dispatch_shipment": DispatchShipment,
    "shipment_gps_tracker": ShipmentGpsTracker,
    "validate_quote_validity": ValidateQuoteValidity,
    "send_shipment_created_email": SendShipmentCreatedEmail,
    "send_price_requested_email": SendPriceRequestedEmail,
    "send_price_confirmed_email": SendPriceConfirmedEmail,
    "send_ship_accepted_email": SendShipAcceptedEmailToShipper,
    "send_commission_email": SendCommissionEmailToTransporter,
    "send_commission_paid_email": SendCommissionPaidEmail,
    "send_transporter_moving_email": SendTransporterMovingEmail,
    "send_ship_completed_email": SendShipCompletedEmail,

}

__all__ = [
    "DispatchShipment",
    "Job",
    "JOB_REGISTRY",
    "ShipmentGpsTracker",
    "ValidateQuoteValidity",
    "SendShipmentCreatedEmail",
    "SendPriceRequestedEmail",
    "SendPriceConfirmedEmail",
    "SendShipAcceptedEmailToShipper",
    "SendCommissionEmailToTransporter",
    "SendCommissionPaidEmail",
    "SendTransporterMovingEmail",
    "SendShipCompletedEmail"
]
