"""
Periodic job scheduler for self-hosting (replaces EventBridge):  python -m src.scheduler

Every tick it enqueues the jobs whose slot is due into the job queue. Each slot gets a dedupe
key ("<schedule>:<slot>") with a unique index, so a slot is enqueued once even if two scheduler
processes run or the scheduler restarts. Daily jobs missed while the scheduler was down run once
when it comes back the same day; interval jobs are skipped while a previous run is still waiting,
so a stopped worker doesn't pile up hundreds of GPS polls.

Times are Addis Ababa (UTC+3, no DST). Override any schedule with an environment variable:
    SCHEDULE_DEMURRAGE_CHECK=daily@07:15     SCHEDULE_SHIPMENT_GPS_TRACKER=every:120
    SCHEDULE_COMPLIANCE_SYNC=off
"""
from __future__ import annotations

import src.load_secrets  # noqa: F401  # must run before settings are created

import asyncio
import os
import signal
from dataclasses import dataclass
from datetime import datetime, time as dtime, timedelta, timezone
from typing import Dict, List, Optional

from sqlalchemy import text

from src.core.app_logging import logger
from src.core.settings.settings import settings
from src.job_queue import postgres_queue as queue
from src.models.job_queue import JOB_STATUS_QUEUED, JOB_STATUS_RUNNING

ADDIS_ABABA = timezone(timedelta(hours=3), "EAT")
TICK_SECONDS = 15

# job_type -> schedule ("every:<seconds>" or "daily@HH:MM" Addis time). See src/jobs/__init__.py.
DEFAULT_SCHEDULES: Dict[str, str] = {
    "dispatch_outbox": "every:60",
    "shipment_gps_tracker": "every:60",
    "expire_load_offers": "every:300",
    "reconcile_payouts": "every:900",
    "flush_deferred_notifications": "every:900",
    "compliance_sync": "every:3600",
    "validate_quote_validity": "daily@00:30",
    "expire_contract_rates": "daily@00:45",
    "driver_scorecard_backfill": "daily@01:00",
    "payout_sla_check": "daily@06:00",
    "demurrage_check": "daily@06:00",
    "compliance_reminders": "daily@06:30",
}


@dataclass(frozen=True)
class Schedule:
    job_type: str
    every_seconds: Optional[int] = None
    daily_at: Optional[dtime] = None

    def due_slot(self, now: datetime) -> Optional[str]:
        """Slot id that should be enqueued at `now`, or None when nothing is due yet."""
        if self.every_seconds:
            return f"i{int(now.timestamp()) // self.every_seconds}"
        local = now.astimezone(ADDIS_ABABA)
        if local.time() < self.daily_at:
            return None
        return f"d{local.date().isoformat()}"

    def dedupe_key(self, slot: str) -> str:
        return f"schedule:{self.job_type}:{slot}"


def parse_schedule(job_type: str, spec: str) -> Optional[Schedule]:
    spec = (spec or "").strip().lower()
    if spec in ("", "off", "none", "disabled"):
        return None
    if spec.startswith("every:"):
        seconds = int(spec.split(":", 1)[1])
        if seconds < 10:
            raise ValueError(f"{job_type}: interval must be at least 10 seconds")
        return Schedule(job_type, every_seconds=seconds)
    if spec.startswith("daily@"):
        hour, minute = spec.split("@", 1)[1].split(":")
        return Schedule(job_type, daily_at=dtime(int(hour), int(minute)))
    raise ValueError(f"{job_type}: invalid schedule {spec!r} (use every:<seconds>, daily@HH:MM or off)")


def load_schedules(env: Optional[Dict[str, str]] = None) -> List[Schedule]:
    env = os.environ if env is None else env
    schedules = []
    for job_type, default in DEFAULT_SCHEDULES.items():
        spec = env.get(f"SCHEDULE_{job_type.upper()}", default)
        schedule = parse_schedule(job_type, spec)
        if schedule:
            schedules.append(schedule)
    return schedules


def enqueue_due(schedules: List[Schedule], now: Optional[datetime] = None) -> List[str]:
    """Enqueue every due slot that isn't enqueued yet. Returns the job types enqueued."""
    now = now or datetime.now(timezone.utc)
    enqueued = []
    with queue._engine().begin() as conn:
        for schedule in schedules:
            slot = schedule.due_slot(now)
            if slot is None:
                continue
            if schedule.every_seconds:
                waiting = conn.execute(
                    text("SELECT 1 FROM job_queue WHERE job_type = :t AND status IN (:q, :r) "
                         "AND dedupe_key LIKE :prefix LIMIT 1"),
                    {"t": schedule.job_type, "q": JOB_STATUS_QUEUED, "r": JOB_STATUS_RUNNING,
                     "prefix": f"schedule:{schedule.job_type}:%"},
                ).first()
                if waiting:
                    continue
            # Periodic jobs aren't retried: the next slot runs them again anyway
            job_id = queue.enqueue_sync(schedule.job_type, {}, max_attempts=1,
                                        dedupe_key=schedule.dedupe_key(slot), conn=conn)
            if job_id is not None:
                enqueued.append(schedule.job_type)
    return enqueued


async def main() -> None:
    if settings.queue_backend != "postgres":
        raise SystemExit("src.scheduler only runs with QUEUE_BACKEND=postgres (use EventBridge with SQS)")
    schedules = load_schedules()
    logger.info("Scheduler started: %s", ", ".join(
        f"{s.job_type}={'every %ss' % s.every_seconds if s.every_seconds else 'daily %s' % s.daily_at.strftime('%H:%M')}"
        for s in schedules))
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stopping.set)
        except (NotImplementedError, RuntimeError):  # Windows
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stopping.set))
    while not stopping.is_set():
        try:
            enqueued = await asyncio.to_thread(enqueue_due, schedules)
            if enqueued:
                logger.info("Scheduled: %s", ", ".join(enqueued))
        except Exception:
            logger.exception("Scheduler tick failed")
        try:
            await asyncio.wait_for(stopping.wait(), timeout=TICK_SECONDS)
        except asyncio.TimeoutError:
            pass
    logger.info("Scheduler stopped")


if __name__ == "__main__":
    asyncio.run(main())
