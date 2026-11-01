"""
`run_document_checks` job (enqueued on every upload / re-upload and by CS recheck).

payload: {"verification_id": int, "notify": bool = true, "allow_auto_approve": bool = true}

1. reads the record and the inputs of the external lookups (thread)
2. runs the external lookups (bank receipt / carrier BL; providers default "none" -> skipped)
3. re-runs the local checks, merges, applies the rules and auto-approves in "auto" mode (thread)
4. after commit: verification_failed_checks / verification_decided notifications, payment emails

Idempotent: superseded records are skipped; the failed-checks notification is only sent on the
first full run of a record (and deduplicated by verification id).
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from src.core.app_logging import logger
from src.core.db.session import SessionLocal
from src.jobs.base import Job


def _prepare(db, verification_id: int) -> Optional[Dict[str, Any]]:
    from src.domain.enums.verification import VerificationStatusEnum
    from src.models.verification import DocumentVerification
    from src.services.verification import service as svc

    v = db.get(DocumentVerification, verification_id)
    if v is None or v.deleted or v.status == VerificationStatusEnum.SUPERSEDED:
        return None
    inputs = svc.external_inputs(db, v)
    db.rollback()  # end the read transaction before the (slow) lookups
    return inputs


class RunDocumentChecks(Job):

    async def run(self, payload: Dict[str, Any]) -> None:
        from src.services.verification import service as svc

        try:
            verification_id = int(payload.get("verification_id"))
        except (TypeError, ValueError):
            logger.error(f"run_document_checks: bad payload {payload}")
            return
        notify = bool(payload.get("notify", True))
        allow_auto = bool(payload.get("allow_auto_approve", True))

        db = SessionLocal()
        try:
            inputs = await asyncio.to_thread(_prepare, db, verification_id)
            if inputs is None:
                logger.info(f"run_document_checks: verification {verification_id} not found or superseded")
                return
            external = await svc.run_external_lookups(inputs)
            result = await asyncio.to_thread(svc.run_full_checks_finish, db, verification_id, external,
                                             notify, allow_auto)
            if not result.skipped:
                await svc.run_post_commit(db, result.post)
            logger.info(f"run_document_checks: verification {verification_id} done (skipped={result.skipped})")
        except Exception:
            await asyncio.to_thread(db.rollback)
            logger.exception(f"run_document_checks failed for verification {verification_id}")
            raise
        finally:
            await asyncio.to_thread(db.close)
