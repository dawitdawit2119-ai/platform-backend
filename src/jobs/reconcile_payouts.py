from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Tuple

from src.core.app_logging import logger
from src.jobs.base import Job


def _run() -> Tuple[Dict[str, int], List[Dict[str, Any]]]:
    from src.core.db.session import SessionLocal
    from src.services.payout_rails_service import run_payout_reconciliation

    db = SessionLocal()
    try:
        return run_payout_reconciliation(db)  # commits per payout
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


class ReconcilePayouts(Job):
    """
    Every 15 minutes (see payout_rails_service.run_payout_reconciliation): submit remote payouts that
    were never handed over, query providers for payouts stuck in PROCESSING and resolve them, alert ops
    once for payouts processing too long. Safe to run concurrently / more often (row locks + state checks).
    """

    async def run(self, payload: Dict[str, Any]) -> None:
        from src.aws_sqs_client.sqs_client import SQSClient

        logger.info("reconcile_payouts: starting")
        counts, messages = await asyncio.to_thread(_run)
        logger.info(f"reconcile_payouts: done {counts}; {len(messages)} notification(s)")
        if messages:
            async with SQSClient() as sqs_client:
                for message in messages:
                    try:
                        await sqs_client.publish_message(message_body=message)
                    except Exception as exc:
                        logger.error(f"reconcile_payouts: failed to publish notification: {exc}")
