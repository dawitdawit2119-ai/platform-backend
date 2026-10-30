from __future__ import annotations

import asyncio
import uuid
from typing import Any
from typing import Dict

from src.core.app_logging import logger
from src.jobs.base import Job


class DispatchShipment(Job):
    """
    Telebirr payment confirmation.

    Payload: {"shipment_id": "<payment.payment_id UUID>"} (the name is historical: it is the
    commission payment's public id, not a ship id).

    Marks the payment paid and starts its ship items in one transaction (idempotent: an SQS
    redelivery or a second confirmation is a no-op), then publishes the same emails as the CS
    manual confirmation and the SHIP_STATUS_CHANGED notifications (ACCEPTED_BY_SHIPPER ->
    ALLOCATED / READY_FOR_PICKUP), only when this run actually transitioned the payment.
    Emails SQS rejects go to the outbox (dispatch_outbox job).
    """

    async def run(self, payload: Dict[str, Any]) -> None:
        # Lazy imports keep `import src.jobs` light and avoid import cycles
        from src.aws_sqs_client.sqs_client import SQSClient
        from src.notifications.hooks import on_ship_status_changes
        from src.notifications.outbox import publish_many_or_enqueue
        from src.services.payment_fulfillment_service import fulfill_payment_by_payment_id_detailed

        payment_id_str = (payload or {}).get("shipment_id")
        try:
            payment_id = uuid.UUID(str(payment_id_str))
        except (TypeError, ValueError):
            logger.error(f"dispatch_shipment: invalid payment id {payment_id_str!r}; skipping")
            return

        # DB work is synchronous; run it off the event loop
        outcome = await asyncio.to_thread(fulfill_payment_by_payment_id_detailed, payment_id)

        if not outcome.transitioned:
            logger.info(f"dispatch_shipment: payment {payment_id} already paid or not found; nothing to do")
            return

        logger.info(f"dispatch_shipment: payment {payment_id} marked paid; ship items started")

        sqs_client = None
        try:
            sqs_client = await SQSClient().__aenter__()
        except Exception as exc:  # SQS unreachable: emails go to the outbox, hooks retry their own client
            logger.error(f"dispatch_shipment: SQS client unavailable ({type(exc).__name__}); using the outbox")
            sqs_client = None
        try:
            # Post-commit side effects; neither call raises
            await publish_many_or_enqueue(sqs_client, None, outcome.email_messages)
            await on_ship_status_changes(outcome.status_changes, sqs_client=sqs_client)
        finally:
            if sqs_client is not None:
                try:
                    await sqs_client.close()
                except Exception:
                    pass
