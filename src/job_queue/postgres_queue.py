"""PostgreSQL-backed job queue (QUEUE_BACKEND=postgres).

Publishers use the same interface as the SQS client (publish_message / publish_batch, async
context manager); src/worker.py claims rows with FOR UPDATE SKIP LOCKED and runs them through
JOB_REGISTRY. Message bodies keep the SQS shape: {"job_type": "...", "payload": {...}}.

All timestamps come from the database clock (now()), so app/DB clock drift doesn't matter.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy import text

from src.core.settings.settings import settings
from src.models.job_queue import (
    JOB_STATUS_DONE,
    JOB_STATUS_FAILED,
    JOB_STATUS_QUEUED,
    JOB_STATUS_RUNNING,
)

MAX_ERROR_LENGTH = 4000
RETRY_BASE_SECONDS = 30
RETRY_MAX_SECONDS = 3600


@dataclass
class ClaimedJob:
    id: int
    job_type: str
    payload: Dict[str, Any]
    attempts: int
    max_attempts: int


def _json_default(value: Any) -> Any:
    # SQS bodies went through json.dumps; keep Decimals / dates / UUIDs as strings like before
    if isinstance(value, (Decimal, UUID)):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _split_message(message_body: Any) -> tuple:
    """(job_type, payload) from an SQS-style body; legacy publishers double-encoded it."""
    body = message_body
    for _ in range(2):
        if isinstance(body, (str, bytes)):
            body = json.loads(body)
    if not isinstance(body, dict):
        return "", {"raw_body": body}
    payload = body.get("payload")
    if payload is None:
        payload = {}
    return str(body.get("job_type") or ""), payload


def retry_delay_seconds(attempts: int) -> int:
    """Exponential backoff: 30 s, 60 s, 120 s, ... capped at one hour."""
    return min(RETRY_BASE_SECONDS * (2 ** max(attempts - 1, 0)), RETRY_MAX_SECONDS)


def _engine():
    from src.core.db.session import get_engine
    return get_engine()


def enqueue_sync(
    job_type: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    delay_seconds: int = 0,
    max_attempts: Optional[int] = None,
    dedupe_key: Optional[str] = None,
    conn=None,
) -> Optional[int]:
    """
    Insert one job. Returns its id, or None when dedupe_key already exists.
    Runs in its own transaction unless a connection is passed.
    """
    stmt = text(
        """
        INSERT INTO job_queue (job_type, payload, max_attempts, run_at, dedupe_key)
        VALUES (:job_type, CAST(:payload AS jsonb), :max_attempts,
                now() + make_interval(secs => :delay), :dedupe_key)
        ON CONFLICT (dedupe_key) DO NOTHING
        RETURNING id
        """
    )
    params = {
        "job_type": job_type,
        "payload": json.dumps(payload or {}, default=_json_default),
        "max_attempts": max_attempts or settings.job_max_attempts,
        "delay": max(int(delay_seconds or 0), 0),
        "dedupe_key": dedupe_key,
    }
    if conn is not None:
        return conn.execute(stmt, params).scalar()
    with _engine().begin() as own_conn:
        return own_conn.execute(stmt, params).scalar()


def claim_jobs(worker_id: str, limit: int) -> List[ClaimedJob]:
    """Lock up to `limit` due jobs for this worker; concurrent workers skip each other's rows."""
    stmt = text(
        """
        UPDATE job_queue AS j
           SET status = :running, locked_at = now(), locked_by = :worker, attempts = j.attempts + 1
         WHERE j.id IN (
                SELECT id FROM job_queue
                 WHERE status = :queued AND run_at <= now()
                 ORDER BY run_at, id
                 LIMIT :limit
                 FOR UPDATE SKIP LOCKED)
        RETURNING j.id, j.job_type, j.payload, j.attempts, j.max_attempts
        """
    )
    with _engine().begin() as conn:
        rows = conn.execute(
            stmt,
            {"running": JOB_STATUS_RUNNING, "queued": JOB_STATUS_QUEUED, "worker": worker_id, "limit": limit},
        ).all()
    jobs = [ClaimedJob(id=r.id, job_type=r.job_type, payload=r.payload or {}, attempts=r.attempts,
                       max_attempts=r.max_attempts) for r in rows]
    jobs.sort(key=lambda j: j.id)
    return jobs


def mark_done(job_id: int, duration_ms: int) -> None:
    with _engine().begin() as conn:
        conn.execute(
            text(
                "UPDATE job_queue SET status = :done, finished_at = now(), duration_ms = :ms, "
                "locked_at = NULL, last_error = NULL WHERE id = :id"
            ),
            {"done": JOB_STATUS_DONE, "ms": duration_ms, "id": job_id},
        )


def mark_failed_attempt(job: ClaimedJob, error: str, duration_ms: int) -> str:
    """Schedule a retry with backoff, or dead-letter the job (status 'failed'). Returns the new status."""
    final = job.attempts >= job.max_attempts
    status = JOB_STATUS_FAILED if final else JOB_STATUS_QUEUED
    with _engine().begin() as conn:
        conn.execute(
            text(
                """
                UPDATE job_queue
                   SET status = :status, last_error = :error, duration_ms = :ms, locked_at = NULL,
                       run_at = CASE WHEN :final THEN run_at ELSE now() + make_interval(secs => :delay) END,
                       finished_at = CASE WHEN :final THEN now() ELSE NULL END
                 WHERE id = :id
                """
            ),
            {
                "status": status,
                "error": (error or "")[:MAX_ERROR_LENGTH],
                "ms": duration_ms,
                "final": final,
                "delay": retry_delay_seconds(job.attempts),
                "id": job.id,
            },
        )
    return status


def release_stale_jobs(lock_timeout_seconds: int) -> int:
    """Requeue (or fail, when out of attempts) jobs whose worker died while running them."""
    with _engine().begin() as conn:
        result = conn.execute(
            text(
                """
                UPDATE job_queue
                   SET status = CASE WHEN attempts >= max_attempts THEN :failed ELSE :queued END,
                       finished_at = CASE WHEN attempts >= max_attempts THEN now() ELSE NULL END,
                       last_error = COALESCE(last_error || E'\\n', '') || 'worker stopped while running the job',
                       locked_at = NULL, run_at = now()
                 WHERE status = :running AND locked_at < now() - make_interval(secs => :timeout)
                """
            ),
            {"failed": JOB_STATUS_FAILED, "queued": JOB_STATUS_QUEUED, "running": JOB_STATUS_RUNNING,
             "timeout": lock_timeout_seconds},
        )
        return result.rowcount or 0


def purge_finished_jobs(retention_days: int) -> int:
    """Delete done/failed jobs older than the retention window."""
    with _engine().begin() as conn:
        result = conn.execute(
            text(
                "DELETE FROM job_queue WHERE status IN (:done, :failed) "
                "AND finished_at < now() - make_interval(days => :days)"
            ),
            {"done": JOB_STATUS_DONE, "failed": JOB_STATUS_FAILED, "days": retention_days},
        )
        return result.rowcount or 0


class PostgresQueueClient:
    """Drop-in for the SQS client's publishing side."""

    async def __aenter__(self):
        await self.connect()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()

    async def connect(self):
        pass

    async def close(self):
        pass

    async def publish_message(
        self,
        message_body: Dict[str, Any],
        message_attributes: Optional[Dict[str, Any]] = None,
        delay_seconds: int = 0,
    ) -> Dict[str, Any]:
        job_type, payload = _split_message(message_body)
        job_id = await asyncio.to_thread(enqueue_sync, job_type, payload, delay_seconds=delay_seconds)
        return {"message_id": str(job_id), "md5_of_message_body": "", "success": True}

    async def publish_batch(
        self,
        messages: List[Dict[str, Any]],
        message_attributes: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        def insert_all() -> List[Optional[int]]:
            with _engine().begin() as conn:
                return [enqueue_sync(*_split_message(m), conn=conn) for m in messages]

        ids = await asyncio.to_thread(insert_all)
        return {
            "successful": [{"Id": str(i), "MessageId": str(job_id)} for i, job_id in enumerate(ids)],
            "failed": [],
            "total_sent": len(messages),
        }

    # Consuming is done by src/worker.py, not through this client
    async def receive_messages(self, *args, **kwargs):
        raise NotImplementedError("QUEUE_BACKEND=postgres: jobs are consumed by `python -m src.worker`")

    async def delete_message(self, receipt_handle: str) -> bool:
        raise NotImplementedError("QUEUE_BACKEND=postgres: jobs are consumed by `python -m src.worker`")

    async def change_visibility(self, receipt_handle: str, visibility_timeout: int) -> bool:
        raise NotImplementedError("QUEUE_BACKEND=postgres: jobs are consumed by `python -m src.worker`")
