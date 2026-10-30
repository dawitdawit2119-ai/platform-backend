"""
Daily `demurrage_check` job.

Sends DEMURRAGE_WARNING to the shipper (and the assigned clearing agent) when the active clock
(port demurrage, then detention for returning containers) has 3 / 1 free days left, and every day
once charges accrue. Debounced: at most one warning per container per local day.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Tuple

from src.aws_sqs_client.sqs_client import SQSClient
from src.core.app_logging import logger
from src.core.db.session import SessionLocal
from src.jobs.base import Job
from src.services import demurrage_service
from src.services.compliance_notify import safe_publish
from src.services.notifications import NotificationEvent
from src.services.ship_access import get_active_clearing_agent_org_id


def _collect() -> Tuple[Any, list, Any]:
    db = SessionLocal()
    today = demurrage_service.local_today()
    try:
        warnings = demurrage_service.find_demurrage_warnings(db, today)
        prepared = []
        for w in warnings:
            recipients: List[Dict[str, Any]] = [{"organization_id": w.ship.shipper_id}]
            agent_org = get_active_clearing_agent_org_id(db, w.ship.id)
            if agent_org:
                recipients.append({"organization_id": agent_org})
            prepared.append((w, recipients, demurrage_service.warning_context(w)))
        return db, prepared, today
    except Exception:
        db.close()
        raise


class DemurrageCheck(Job):

    async def run(self, payload: Dict[str, Any]) -> None:
        logger.info(f"Running demurrage_check job -> {payload}")
        db, prepared, today = await asyncio.to_thread(_collect)
        sent = 0
        try:
            if prepared:
                async with SQSClient() as sqs:
                    for w, recipients, context in prepared:
                        if await safe_publish(sqs, NotificationEvent.DEMURRAGE_WARNING, recipients, context):
                            demurrage_service.mark_warned(w, today)
                            sent += 1
            await asyncio.to_thread(db.commit)
        except Exception:
            await asyncio.to_thread(db.rollback)
            raise
        finally:
            await asyncio.to_thread(db.close)
        logger.info(f"demurrage_check completed: {len(prepared)} due, {sent} warnings sent")
