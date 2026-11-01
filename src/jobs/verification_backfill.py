"""
One-off `verification_backfill` job: creates verification records for documents that are waiting
for CS review today, so they show up in the new queue.

Covers
    org_document   - document rows with status pending (trade licence, contact ID, libre, driver ID / licence)
    ship_document  - ship_document rows with status pending (bill of lading, packing list, other)
    manual_payment - unpaid payments with confirmation_method manual (receipt submitted)

Records start as pending_review with no declared fields (checks that need them are `skipped`), no file
fingerprint, and a rules proposal (never auto-approved here). Subjects that already have an active
record are left alone, so the job can be re-run safely.

payload: {"limit": int = 5000, "dry_run": bool = false}
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Tuple

from src.core.app_logging import logger
from src.core.db.session import SessionLocal
from src.jobs.base import Job


def _candidates(db, limit: int) -> List[Tuple[Any, Any]]:
    from sqlalchemy import select

    from src.domain.enums.document import DocumentStatusEnum
    from src.domain.enums.payment import ConfirmationMethodEnum
    from src.models.models import Document, Payment, Ship, ShipDocument
    from src.services.verification import service as svc

    out: List[Tuple[Any, Any]] = []
    docs = db.scalars(select(Document).where(
        Document.status == DocumentStatusEnum.PENDING, Document.deleted.is_(False),
        Document.document_type.in_(list(svc.VERIFIED_ORG_DOC_TYPES)),
    ).order_by(Document.id).limit(limit)).all()
    out.extend((svc.ST.ORG_DOCUMENT, svc.subject_from_document(d)) for d in docs)

    rows = db.execute(select(ShipDocument, Ship).join(Ship, Ship.id == ShipDocument.ship_id).where(
        ShipDocument.status == DocumentStatusEnum.PENDING, ShipDocument.deleted.is_(False), Ship.deleted.is_(False),
    ).order_by(ShipDocument.id).limit(limit)).all()
    out.extend((svc.ST.SHIP_DOCUMENT, svc.subject_from_ship_document(d, s)) for d, s in rows)

    payments = db.scalars(select(Payment).where(
        Payment.paid.is_(False), Payment.deleted.is_(False),
        Payment.confirmation_method == ConfirmationMethodEnum.MANUAL,
    ).order_by(Payment.id).limit(limit)).all()
    out.extend((svc.ST.MANUAL_PAYMENT, svc.subject_from_payment(p, svc._payment_ship(db, p.id))) for p in payments)
    return out[:limit]


def _backfill(limit: int, dry_run: bool) -> Dict[str, int]:
    from src.core.settings.verification_settings import verification_settings as cfg
    from src.services.verification import service as svc

    db = SessionLocal()
    stats = {"candidates": 0, "created": 0, "existing": 0, "errors": 0}
    try:
        candidates = _candidates(db, limit)
        stats["candidates"] = len(candidates)
        pending_in_batch = 0
        for subject_type, subject in candidates:
            if svc.get_active(db, subject_type, subject.subject_id) is not None:
                stats["existing"] += 1
                continue
            if dry_run:
                stats["created"] += 1
                continue
            try:
                with db.begin_nested():
                    v = svc.create_or_supersede(
                        db, subject_type=subject_type, subject_id=subject.subject_id, doc_type=subject.doc_type,
                        organization_id=subject.organization_id, declared_fields=None, file_sha256=None,
                    )
                    # Lookups are not run for old documents; show them as skipped, not pending
                    v.checks = [
                        svc.C.skipped(c["code"], "Not run for documents uploaded before verification existed")
                        if (c.get("details") or {}).get("pending") else c
                        for c in (v.checks or [])
                    ]
                    svc.set_checks(v, v.checks)
                    svc.apply_rules(db, v, allow_auto_approve=False)
                    # Keep the original upload time as the SLA reference
                    created = getattr(subject.obj, "updated_at", None) or getattr(subject.obj, "created_at", None)
                    if created is not None:
                        from datetime import timedelta

                        v.due_at = svc._aware(created) + timedelta(hours=svc.get_setting(db, v.doc_type).sla_hours)
                stats["created"] += 1
                pending_in_batch += 1
            except Exception:  # noqa: BLE001
                stats["errors"] += 1
                logger.exception(f"verification_backfill: failed for {subject_type.value}:{subject.subject_id}")
            if pending_in_batch >= cfg.backfill_batch_size:
                db.commit()
                pending_in_batch = 0
        if dry_run:
            db.rollback()
        else:
            db.commit()
        return stats
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


class VerificationBackfill(Job):

    async def run(self, payload: Dict[str, Any]) -> None:
        payload = payload or {}
        limit = int(payload.get("limit") or 5000)
        dry_run = bool(payload.get("dry_run", False))
        logger.info(f"Running verification_backfill job -> limit={limit} dry_run={dry_run}")
        stats = await asyncio.to_thread(_backfill, limit, dry_run)
        logger.info(f"verification_backfill completed: {stats}")
