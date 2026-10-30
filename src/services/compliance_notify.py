"""Best-effort notification publishing for compliance features (never fails the caller)."""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from src.core.app_logging import logger
from src.services.notifications import build_notification_message


async def safe_publish(
    sqs_client,
    event: str,
    recipients: Iterable[Dict[str, Any]],
    context: Dict[str, Any],
    channels: Optional[List[str]] = None,
) -> bool:
    """Publish after the DB commit. A failed publish is logged, not raised (the state change already happened)."""
    recipients = [r for r in recipients if r]
    if not recipients or sqs_client is None:
        return False
    try:
        await sqs_client.publish_message(
            message_body=build_notification_message(event, recipients, context, channels)
        )
        return True
    except Exception:  # noqa: BLE001
        logger.exception("Failed to publish %s notification", event, extra={"context": context})
        return False
