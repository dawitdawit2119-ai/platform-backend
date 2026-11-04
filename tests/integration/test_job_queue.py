"""PostgreSQL job queue, worker and scheduler (QUEUE_BACKEND=postgres)."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from src.core.db.session import engine
from src.job_queue import postgres_queue as queue
from src.job_queue.postgres_queue import PostgresQueueClient, retry_delay_seconds
from src.jobs import JOB_REGISTRY
from src.jobs.base import Job
from src import scheduler, worker


@pytest.fixture(autouse=True)
def empty_queue():
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM job_queue"))
    yield
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM job_queue"))


def rows():
    with engine.connect() as conn:
        return conn.execute(text("SELECT * FROM job_queue ORDER BY id")).mappings().all()


class RecordingJob(Job):
    calls: list = []
    fail_with = None

    async def run(self, payload):
        RecordingJob.calls.append(payload)
        if RecordingJob.fail_with:
            raise RecordingJob.fail_with


@pytest.fixture
def recording_job(monkeypatch):
    RecordingJob.calls = []
    RecordingJob.fail_with = None
    monkeypatch.setitem(JOB_REGISTRY, "test_recording_job", RecordingJob)
    return RecordingJob


def test_publish_message_stores_sqs_shaped_body():
    client = PostgresQueueClient()
    result = asyncio.run(client.publish_message({"job_type": "send_notification", "payload": {"a": 1}}))
    [row] = rows()
    assert result["success"] is True and result["message_id"] == str(row["id"])
    assert row["job_type"] == "send_notification"
    assert row["payload"] == {"a": 1}
    assert row["status"] == "queued" and row["attempts"] == 0


def test_double_encoded_body_and_decimal_payload():
    import json
    from decimal import Decimal
    client = PostgresQueueClient()
    asyncio.run(client.publish_message(json.dumps({"job_type": "x", "payload": {"n": 1}})))
    asyncio.run(client.publish_message({"job_type": "y", "payload": {"amount": Decimal("12.50")}}))
    first, second = rows()
    assert first["job_type"] == "x" and first["payload"] == {"n": 1}
    assert second["payload"] == {"amount": "12.50"}


def test_publish_batch_and_delay():
    client = PostgresQueueClient()
    result = asyncio.run(client.publish_batch([{"job_type": "a", "payload": {}}, {"job_type": "b", "payload": {}}]))
    assert result["total_sent"] == 2 and len(result["successful"]) == 2
    asyncio.run(client.publish_message({"job_type": "later", "payload": {}}, delay_seconds=600))
    claimed = queue.claim_jobs("w1", 10)
    assert sorted(j.job_type for j in claimed) == ["a", "b"]  # the delayed job is not due yet


def test_claim_skips_rows_locked_by_another_worker():
    for i in range(3):
        queue.enqueue_sync("t", {"i": i})
    with engine.connect() as other:
        tx = other.begin()
        locked_id = other.execute(text("SELECT id FROM job_queue ORDER BY id LIMIT 1 FOR UPDATE")).scalar()
        claimed = queue.claim_jobs("w2", 10)
        tx.rollback()
    assert locked_id not in [j.id for j in claimed]
    assert len(claimed) == 2
    assert all(r["status"] == "running" and r["locked_by"] == "w2" for r in rows() if r["id"] != locked_id)
    # Nothing left for a second worker
    assert [j.id for j in queue.claim_jobs("w3", 10)] == [locked_id]


def test_process_job_success(recording_job):
    queue.enqueue_sync("test_recording_job", {"x": 1})
    [job] = queue.claim_jobs("w", 1)
    assert asyncio.run(worker.process_job(job)) == "done"
    [row] = rows()
    assert row["status"] == "done" and row["finished_at"] is not None and row["attempts"] == 1
    assert recording_job.calls == [{"x": 1}]


def test_process_job_retries_with_backoff_then_dead_letters(recording_job):
    recording_job.fail_with = RuntimeError("boom")
    queue.enqueue_sync("test_recording_job", {}, max_attempts=2)
    [job] = queue.claim_jobs("w", 1)
    assert asyncio.run(worker.process_job(job)) == "queued"
    [row] = rows()
    assert "boom" in row["last_error"] and row["locked_at"] is None
    with engine.connect() as conn:
        wait = conn.execute(text("SELECT extract(epoch FROM run_at - now()) FROM job_queue")).scalar()
    assert 0 < wait <= retry_delay_seconds(1)
    assert queue.claim_jobs("w", 1) == []  # not due yet

    with engine.begin() as conn:
        conn.execute(text("UPDATE job_queue SET run_at = now()"))
    [job] = queue.claim_jobs("w", 1)
    assert job.attempts == 2
    assert asyncio.run(worker.process_job(job)) == "failed"
    [row] = rows()
    assert row["status"] == "failed" and row["finished_at"] is not None


def test_unknown_job_type_fails_without_retry():
    queue.enqueue_sync("no_such_job", {})
    [job] = queue.claim_jobs("w", 1)
    assert asyncio.run(worker.process_job(job)) == "failed"
    assert "Unknown job type" in rows()[0]["last_error"]


def test_retry_delay_grows_and_is_capped():
    assert [retry_delay_seconds(n) for n in (1, 2, 3)] == [30, 60, 120]
    assert retry_delay_seconds(20) == 3600


def test_stale_running_job_is_requeued():
    queue.enqueue_sync("t", {})
    queue.claim_jobs("dead-worker", 1)
    with engine.begin() as conn:
        conn.execute(text("UPDATE job_queue SET locked_at = now() - interval '2 hours'"))
    assert queue.release_stale_jobs(900) == 1
    [row] = rows()
    assert row["status"] == "queued" and "worker stopped" in row["last_error"]


def test_purge_finished_jobs():
    queue.enqueue_sync("old", {})
    queue.enqueue_sync("new", {})
    with engine.begin() as conn:
        conn.execute(text("UPDATE job_queue SET status = 'done', finished_at = now() - interval '30 days' "
                          "WHERE job_type = 'old'"))
    assert queue.purge_finished_jobs(14) == 1
    assert [r["job_type"] for r in rows()] == ["new"]


def test_worker_run_once_dispatches_and_stops(recording_job):
    for i in range(3):
        queue.enqueue_sync("test_recording_job", {"i": i})

    async def go():
        w = worker.Worker(concurrency=2, poll_seconds=0.05, worker_id="t")
        task = asyncio.create_task(w.run())
        for _ in range(100):
            await asyncio.sleep(0.05)
            if len(recording_job.calls) == 3 and not w._running:
                break
        w.stop()
        await asyncio.wait_for(task, timeout=10)

    asyncio.run(go())
    assert sorted(c["i"] for c in recording_job.calls) == [0, 1, 2]
    assert {r["status"] for r in rows()} == {"done"}


def test_sqs_client_facade_uses_postgres_backend(monkeypatch):
    from src.aws_sqs_client.sqs_client import AwsSQSClient, SQSClient
    from src.core.settings.settings import settings
    assert isinstance(SQSClient()._backend, PostgresQueueClient)
    monkeypatch.setattr(settings, "queue_backend", "sqs")
    assert isinstance(SQSClient()._backend, AwsSQSClient)


# ------------------------------------------------------------------ scheduler

def test_parse_and_override_schedules():
    schedules = {s.job_type: s for s in scheduler.load_schedules({
        "SCHEDULE_COMPLIANCE_SYNC": "off",
        "SCHEDULE_DEMURRAGE_CHECK": "daily@07:15",
        "SCHEDULE_SHIPMENT_GPS_TRACKER": "every:120",
    })}
    assert "compliance_sync" not in schedules
    assert schedules["demurrage_check"].daily_at.strftime("%H:%M") == "07:15"
    assert schedules["shipment_gps_tracker"].every_seconds == 120
    assert schedules["dispatch_outbox"].every_seconds == 60
    with pytest.raises(ValueError):
        scheduler.parse_schedule("x", "hourly")


def test_every_job_in_schedule_is_registered():
    assert set(scheduler.DEFAULT_SCHEDULES) <= set(JOB_REGISTRY)


def test_daily_slot_enqueued_once_and_not_before_time():
    daily = [scheduler.parse_schedule("demurrage_check", "daily@06:00")]
    before = datetime(2026, 11, 4, 2, 59, tzinfo=timezone.utc)  # 05:59 Addis
    after = datetime(2026, 11, 4, 3, 1, tzinfo=timezone.utc)    # 06:01 Addis
    assert scheduler.enqueue_due(daily, before) == []
    assert scheduler.enqueue_due(daily, after) == ["demurrage_check"]
    assert scheduler.enqueue_due(daily, after + timedelta(hours=5)) == []  # same day, already enqueued
    assert scheduler.enqueue_due(daily, after + timedelta(days=1)) == ["demurrage_check"]
    assert all(r["max_attempts"] == 1 for r in rows())


def test_interval_job_waits_for_previous_run():
    every = [scheduler.parse_schedule("dispatch_outbox", "every:60")]
    now = datetime(2026, 11, 4, 8, 0, 5, tzinfo=timezone.utc)
    assert scheduler.enqueue_due(every, now) == ["dispatch_outbox"]
    # Next slot while the first is still queued: skipped
    assert scheduler.enqueue_due(every, now + timedelta(seconds=60)) == []
    with engine.begin() as conn:
        conn.execute(text("UPDATE job_queue SET status = 'done', finished_at = now()"))
    assert scheduler.enqueue_due(every, now + timedelta(seconds=60)) == ["dispatch_outbox"]
    # Same slot again (e.g. a second scheduler process): deduplicated
    with engine.begin() as conn:
        conn.execute(text("UPDATE job_queue SET status = 'done', finished_at = now()"))
    assert scheduler.enqueue_due(every, now + timedelta(seconds=61)) == []
