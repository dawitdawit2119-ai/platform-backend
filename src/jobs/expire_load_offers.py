from __future__ import annotations

import asyncio
from typing import Any, Dict

from src.aws_sqs_client.sqs_client import SQSClient
from src.core.app_logging import logger
from src.core.db.session import SessionLocal
from src.jobs.base import Job
from src.services.load_matching_service import expire_offers


def _expire_and_cascade():
    db = SessionLocal()
    try:
        return expire_offers(db)
    finally:
        db.close()


class ExpireLoadOffers(Job):
    """
    Marks OFFERED load offers past their deadline as EXPIRED and, when
    PRICING_OFFER_AUTO_CASCADE is on, offers the load to the next-ranked transporters.
    Schedule: every 5 minutes (offers live 30 minutes by default).
    """

    async def run(self, payload: Dict[str, Any]) -> None:
        expired, messages = await asyncio.to_thread(_expire_and_cascade)
        logger.info(f"expire_load_offers: {expired} offers expired, {len(messages)} new offers sent")
        if not messages:
            return
        async with SQSClient() as sqs_client:
            for message in messages:
                try:
                    await sqs_client.publish_message(message_body=message)
                except Exception as exc:  # noqa: BLE001
                    logger.error(f"expire_load_offers: failed to publish notification: {exc}")
