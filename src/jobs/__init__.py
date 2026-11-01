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
from src.jobs.send_notification import SendNotification
from src.jobs.expire_load_offers import ExpireLoadOffers
from src.jobs.expire_contract_rates import ExpireContractRates
from src.jobs.payout_sla_check import PayoutSlaCheck
from src.jobs.driver_scorecard_backfill import DriverScorecardBackfill
from src.jobs.demurrage_check import DemurrageCheck
from src.jobs.compliance_reminders import ComplianceReminders, ComplianceSync
from src.jobs.reconcile_payouts import ReconcilePayouts
from src.jobs.dispatch_outbox import DispatchOutbox
from src.jobs.flush_deferred_notifications import FlushDeferredNotifications
from src.jobs.run_document_checks import RunDocumentChecks
from src.jobs.verification_backfill import VerificationBackfill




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
    "send_notification": SendNotification,
    "expire_load_offers": ExpireLoadOffers,           # every 5 min
    "expire_contract_rates": ExpireContractRates,     # daily
    "payout_sla_check": PayoutSlaCheck,               # daily ~06:00 Addis
    "driver_scorecard_backfill": DriverScorecardBackfill,  # daily 01:00 Addis
    "demurrage_check": DemurrageCheck,                # daily 06:00 Addis
    "compliance_reminders": ComplianceReminders,      # daily 06:30 Addis
    "compliance_sync": ComplianceSync,                # hourly (optional)
    "reconcile_payouts": ReconcilePayouts,            # every 15 min
    "dispatch_outbox": DispatchOutbox,                # every minute
    "flush_deferred_notifications": FlushDeferredNotifications,  # every 15 min
    "run_document_checks": RunDocumentChecks,         # on demand (enqueued by uploads / CS recheck)
    "verification_backfill": VerificationBackfill,    # one-off after the migration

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
