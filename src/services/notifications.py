"""
Single entry point for user notifications (SMS, Telegram, email).

Features never talk to SMS/Telegram providers directly. They build a message with
`build_notification_message` and publish it to SQS; the `send_notification` job
resolves recipients to phone / Telegram chat / email and delivers on each channel.

Recipient forms (any mix):
    {"organization_id": 12}             -> the organization's contact + its users
    {"user_id": 5}
    {"driver_id": 7}
    {"phone": "+2519...", "email": "...", "telegram_chat_id": "..."}  (raw contact)
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

SEND_NOTIFICATION_JOB = "send_notification"


class NotificationEvent:
    # Shipment lifecycle
    SHIP_STATUS_CHANGED = "ship_status_changed"
    SHIP_MILESTONE = "ship_milestone"
    SHIP_LATE = "ship_late"
    TRACKING_LINK = "tracking_link"
    # Marketplace
    LOAD_OFFERED = "load_offered"
    LOAD_OFFER_ACCEPTED = "load_offer_accepted"
    # Money
    PAYOUT_SENT = "payout_sent"
    FUEL_ADVANCE_APPROVED = "fuel_advance_approved"
    # Safety / compliance
    ROUTE_DEVIATION = "route_deviation"
    UNUSUAL_STOP = "unusual_stop"
    COMPLIANCE_EXPIRING = "compliance_expiring"
    DEMURRAGE_WARNING = "demurrage_warning"
    CUSTOMS_STATUS_CHANGED = "customs_status_changed"
    # Finance (added for the finance agent)
    INVOICE_ISSUED = "invoice_issued"
    INVOICE_OVERDUE = "invoice_overdue"
    PAYOUT_SLA_BREACHED = "payout_sla_breached"
    # Tracking (added for GPS offline alerts)
    GPS_OFFLINE = "gps_offline"
    # Incidents & claims
    INCIDENT_REPORTED = "incident_reported"
    INCIDENT_UPDATED = "incident_updated"
    CLAIM_SUBMITTED = "claim_submitted"
    CLAIM_DECIDED = "claim_decided"
    CLAIM_SETTLED = "claim_settled"
    # Driver app (DRIVER_LOGIN_CODE: SMS only, urgent, not deduplicated, code masked in logs)
    DRIVER_LOGIN_CODE = "driver_login_code"
    DRIVER_APP_INVITE = "driver_app_invite"
    # Onboarding
    ONBOARDING_APPROVED = "onboarding_approved"
    ONBOARDING_REJECTED = "onboarding_rejected"
    ONBOARDING_CHANGES_REQUESTED = "onboarding_changes_requested"
    # Phone verification OTP (sent directly by src/notifications/phone_verification.py; listed so
    # it is treated like DRIVER_LOGIN_CODE if ever published through send_notification)
    PHONE_VERIFICATION_CODE = "phone_verification_code"
    # Proof of payment (shipper pays the transporter directly): uploaded -> transporter org,
    # reviewed (approved / rejected) -> shipper org
    POP_UPLOADED = "pop_uploaded"
    POP_REVIEWED = "pop_reviewed"
    # Document verification: a hard check failed on an upload (uploader fixes it before CS looks);
    # a verification was approved / auto-approved / rejected (uploader)
    VERIFICATION_FAILED_CHECKS = "verification_failed_checks"
    VERIFICATION_DECIDED = "verification_decided"


def build_notification_message(
    event: str,
    recipients: Iterable[Dict[str, Any]],
    context: Dict[str, Any],
    channels: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Build the SQS body for a notification.
    `channels` limits delivery (e.g. ["sms"]); None means every channel the recipient has.
    `context` must be JSON-serialisable; templates are keyed by `event`.
    """
    return {
        "job_type": SEND_NOTIFICATION_JOB,
        "payload": {
            "event": event,
            "recipients": list(recipients),
            "context": context,
            "channels": channels,
        },
    }


async def publish_notification(sqs_client, event: str, recipients, context, channels=None) -> None:
    """Convenience wrapper for async code that already has an SQSClient."""
    await sqs_client.publish_message(
        message_body=build_notification_message(event, recipients, context, channels)
    )


# --- Added by the notifications delivery side (additive only) -------------------------
class NotificationChannel:
    """Values accepted in `channels` of build_notification_message."""
    SMS = "sms"
    TELEGRAM = "telegram"
    EMAIL = "email"
    ALL = (SMS, TELEGRAM, EMAIL)


def all_notification_events() -> List[str]:
    """Every NotificationEvent value (each one has an Amharic + English template)."""
    return [v for k, v in vars(NotificationEvent).items() if k.isupper() and isinstance(v, str)]


async def publish_notification_or_enqueue(sqs_client, db_session, event: str, recipients, context,
                                          channels=None) -> bool:
    """Like publish_notification, but falls back to the SQS outbox (see src.notifications.outbox)."""
    from src.notifications.outbox import publish_or_enqueue

    return await publish_or_enqueue(
        sqs_client, db_session, build_notification_message(event, recipients, context, channels)
    )
