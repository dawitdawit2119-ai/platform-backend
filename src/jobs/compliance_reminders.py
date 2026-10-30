"""
Daily compliance jobs.

`compliance_sync`      - mirror document.expired_at and gps_device.expire_date into compliance_item (read-only on sources)
`compliance_reminders` - runs the sync, then sends COMPLIANCE_EXPIRING at 30 / 7 / 1 days before and on expiry.
                         Debounced per item and bucket via compliance_item.last_reminded_at.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict

from src.aws_sqs_client.sqs_client import SQSClient
from src.core.app_logging import logger
from src.core.db.session import SessionLocal
from src.domain.enums.compliance import ComplianceEntityTypeEnum
from src.jobs.base import Job
from src.services import compliance_calendar_service as svc
from src.services.compliance_notify import safe_publish
from src.services.notifications import NotificationEvent


def _run_sync() -> Dict[str, Any]:
    db = SessionLocal()
    try:
        return svc.sync_from_sources(db)
    finally:
        db.close()


class ComplianceSync(Job):

    async def run(self, payload: Dict[str, Any]) -> None:
        logger.info(f"Running compliance_sync job -> {payload}")
        stats = await asyncio.to_thread(_run_sync)
        logger.info(f"compliance_sync completed: {stats}")


def _collect():
    db = SessionLocal()
    try:
        reminders = svc.find_due_reminders(db)
        labels = svc.labels_for(db, [r.item for r in reminders])
        prepared = []
        for r in reminders:
            recipients = [{"organization_id": r.item.organization_id}]
            if r.item.entity_type == ComplianceEntityTypeEnum.DRIVER and r.item.item_type.value == "driver_license":
                recipients.append({"driver_id": r.item.entity_id})
            context = svc.reminder_context(r, labels.get((r.item.entity_type, r.item.entity_id)))
            prepared.append((r, recipients, context))
        return db, prepared
    except Exception:
        db.close()
        raise


class ComplianceReminders(Job):

    async def run(self, payload: Dict[str, Any]) -> None:
        logger.info(f"Running compliance_reminders job -> {payload}")
        if not (payload or {}).get("skip_sync"):
            stats = await asyncio.to_thread(_run_sync)
            logger.info(f"compliance sync: {stats}")

        db, prepared = await asyncio.to_thread(_collect)
        sent = 0
        try:
            if prepared:
                async with SQSClient() as sqs:
                    for r, recipients, context in prepared:
                        if await safe_publish(sqs, NotificationEvent.COMPLIANCE_EXPIRING, recipients, context):
                            svc.mark_reminded(r)
                            sent += 1
            await asyncio.to_thread(db.commit)
        except Exception:
            await asyncio.to_thread(db.rollback)
            raise
        finally:
            await asyncio.to_thread(db.close)
        logger.info(f"compliance_reminders completed: {len(prepared)} due, {sent} sent")
