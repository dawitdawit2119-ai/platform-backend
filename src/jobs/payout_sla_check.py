from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Tuple

from src.core.app_logging import logger
from src.jobs.base import Job


def _run_check() -> Tuple[Dict[str, int], List[Dict[str, Any]]]:
    from src.core.db.session import SessionLocal
    from src.services.settlement_service import run_payout_sla_check

    db = SessionLocal()
    try:
        counts, messages = run_payout_sla_check(db)
        db.commit()
        return counts, messages
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


class PayoutSlaCheck(Job):
    """
    Daily settlement health check (see settlement_service.run_payout_sla_check):
    backfill missing payables, flag payables past their payout SLA, issue monthly invoices,
    mark overdue shipper invoices and notify. Safe to run more than once a day.
    """

    async def run(self, payload: Dict[str, Any]) -> None:
        from src.aws_sqs_client.sqs_client import SQSClient

        logger.info(f"payout_sla_check: starting -> {payload}")
        counts, messages = await asyncio.to_thread(_run_check)
        logger.info(f"payout_sla_check: done {counts}; {len(messages)} notification(s)")

        if messages:
            async with SQSClient() as sqs_client:
                for message in messages:
                    try:
                        await sqs_client.publish_message(message_body=message)
                    except Exception as exc:  # one failed publish must not hide the rest
                        logger.error(f"payout_sla_check: failed to publish notification: {exc}")
