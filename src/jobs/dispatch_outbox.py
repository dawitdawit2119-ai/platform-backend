from __future__ import annotations

from typing import Any, Dict

from src.jobs.base import Job


class DispatchOutbox(Job):
    """
    Publish due rows of the SQS outbox (src/notifications/outbox.py).
    Schedule: every minute. Payload (optional): {"limit": 100}.
    Several runs can overlap safely (rows are claimed with FOR UPDATE SKIP LOCKED).
    """

    async def run(self, payload: Dict[str, Any]) -> None:
        from src.aws_sqs_client.sqs_client import SQSClient
        from src.core.app_logging import logger
        from src.notifications.outbox import dispatch_outbox

        limit = (payload or {}).get("limit")
        async with SQSClient() as sqs_client:
            counts = await dispatch_outbox(sqs_client, limit)
        if counts["claimed"]:
            logger.info(f"dispatch_outbox: {counts}")
