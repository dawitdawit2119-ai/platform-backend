"""
Background job worker for QUEUE_BACKEND=postgres:  python -m src.worker

Claims due rows from job_queue with FOR UPDATE SKIP LOCKED (any number of worker processes can
run side by side), runs them through JOB_REGISTRY like src/job_handler.py does for SQS, retries
failures with exponential backoff and dead-letters a job (status 'failed') after max_attempts.
SIGTERM / SIGINT stop claiming new jobs and let running ones finish.
"""
from __future__ import annotations

import src.load_secrets  # noqa: F401  # must run before settings are created

import asyncio
import os
import signal
import socket
import time
import traceback
from typing import Optional

from src.core.app_logging import logger
from src.core.settings.settings import settings
from src.job_queue import postgres_queue as queue
from src.job_queue.postgres_queue import ClaimedJob

HOUSEKEEPING_INTERVAL_SECONDS = 300
SHUTDOWN_GRACE_SECONDS = 60


class UnknownJobType(Exception):
    pass


async def run_job(job: ClaimedJob) -> None:
    """Dispatch one job exactly like the SQS job handler."""
    from src.jobs import JOB_REGISTRY

    job_cls = JOB_REGISTRY.get(job.job_type)
    if not job_cls:
        raise UnknownJobType(f"Unknown job type: {job.job_type!r}")
    await job_cls().run(job.payload or {})


async def process_job(job: ClaimedJob) -> str:
    """Run a claimed job and record the outcome. Returns the job's new status."""
    started = time.monotonic()
    try:
        await run_job(job)
    except UnknownJobType as exc:
        # Retrying can't help; dead-letter right away
        job.attempts = job.max_attempts
        status = await asyncio.to_thread(queue.mark_failed_attempt, job, str(exc), _elapsed_ms(started))
        logger.error("Job %s dead-lettered: %s", job.id, exc)
        return status
    except Exception as exc:  # noqa: BLE001 - any job failure is retried
        error = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
        status = await asyncio.to_thread(queue.mark_failed_attempt, job, error, _elapsed_ms(started))
        log = logger.error if status == "failed" else logger.warning
        log("Job %s (%s) failed on attempt %s/%s -> %s: %s",
            job.id, job.job_type, job.attempts, job.max_attempts, status, exc)
        return status
    await asyncio.to_thread(queue.mark_done, job.id, _elapsed_ms(started))
    return "done"


def _elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


class Worker:
    def __init__(self, concurrency: Optional[int] = None, poll_seconds: Optional[float] = None,
                 worker_id: Optional[str] = None):
        self.concurrency = max(int(concurrency or settings.job_worker_concurrency), 1)
        self.poll_seconds = float(poll_seconds if poll_seconds is not None else settings.job_worker_poll_seconds)
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
        self._stopping = asyncio.Event()
        self._running: set = set()
        self._last_housekeeping = 0.0

    def stop(self) -> None:
        if not self._stopping.is_set():
            logger.info("Worker %s stopping: finishing %s running job(s)", self.worker_id, len(self._running))
        self._stopping.set()

    async def run_once(self) -> int:
        """Claim and start as many jobs as there are free slots. Returns how many were started."""
        free = self.concurrency - len(self._running)
        if free <= 0:
            return 0
        jobs = await asyncio.to_thread(queue.claim_jobs, self.worker_id, free)
        for job in jobs:
            task = asyncio.create_task(process_job(job))
            self._running.add(task)
            task.add_done_callback(self._running.discard)
        return len(jobs)

    async def housekeeping(self) -> None:
        released = await asyncio.to_thread(queue.release_stale_jobs, settings.job_lock_timeout_seconds)
        purged = await asyncio.to_thread(queue.purge_finished_jobs, settings.job_retention_days)
        if released or purged:
            logger.info("Job queue housekeeping: %s stale job(s) requeued, %s old job(s) deleted", released, purged)

    async def run(self) -> None:
        logger.info("Job worker %s started (concurrency=%s)", self.worker_id, self.concurrency)
        while not self._stopping.is_set():
            try:
                if time.monotonic() - self._last_housekeeping > HOUSEKEEPING_INTERVAL_SECONDS:
                    self._last_housekeeping = time.monotonic()
                    await self.housekeeping()
                started = await self.run_once()
            except Exception:  # DB briefly unavailable etc.: keep the worker alive
                logger.exception("Job worker loop error")
                started = 0
            if started == 0 or len(self._running) >= self.concurrency:
                try:
                    await asyncio.wait_for(self._stopping.wait(), timeout=self.poll_seconds)
                except asyncio.TimeoutError:
                    pass
        if self._running:
            done, pending = await asyncio.wait(self._running, timeout=SHUTDOWN_GRACE_SECONDS)
            if pending:
                # Left as 'running'; release_stale_jobs requeues them after JOB_LOCK_TIMEOUT_SECONDS
                logger.warning("Worker %s exiting with %s unfinished job(s)", self.worker_id, len(pending))
        logger.info("Job worker %s stopped", self.worker_id)


def install_signal_handlers(loop: asyncio.AbstractEventLoop, stop) -> None:
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop)
        except (NotImplementedError, RuntimeError):  # Windows
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop))


async def main() -> None:
    if settings.queue_backend != "postgres":
        raise SystemExit("src.worker only runs with QUEUE_BACKEND=postgres (SQS is consumed by the job Lambda)")
    worker = Worker()
    install_signal_handlers(asyncio.get_running_loop(), worker.stop)
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
