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
