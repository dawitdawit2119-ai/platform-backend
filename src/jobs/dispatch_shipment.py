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
    manual confirmation, only when this run actually transitioned the payment.
    """

    async def run(self, payload: Dict[str, Any]) -> None:
        # Lazy imports keep `import src.jobs` light and avoid import cycles
        from src.aws_sqs_client.sqs_client import SQSClient
        from src.services.payment_fulfillment_service import fulfill_payment_by_payment_id

        payment_id_str = (payload or {}).get("shipment_id")
        try:
            payment_id = uuid.UUID(str(payment_id_str))
        except (TypeError, ValueError):
            logger.error(f"dispatch_shipment: invalid payment id {payment_id_str!r}; skipping")
            return

        # DB work is synchronous; run it off the event loop
        transitioned, messages = await asyncio.to_thread(fulfill_payment_by_payment_id, payment_id)

        if not transitioned:
            logger.info(f"dispatch_shipment: payment {payment_id} already paid or not found; nothing to do")
            return

        logger.info(f"dispatch_shipment: payment {payment_id} marked paid; ship items started")

        if messages:
            async with SQSClient() as sqs_client:
                for message in messages:
                    await sqs_client.publish_message(message_body=message)
