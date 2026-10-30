"""
Transactional outbox for SQS job messages.

    enqueue(db, body)                         insert in the caller's transaction (caller commits)
    await publish_or_enqueue(sqs, db, body)   fast path: publish now, enqueue (and commit) on failure
    await publish_many_or_enqueue(sqs, db, bodies)
    await dispatch_outbox(sqs, limit)         used by the `dispatch_outbox` job (every minute)

Delivery is at-least-once: a message can be published twice if the process dies between the
SQS call and recording it as sent. Job consumers should stay idempotent.

Rows are written with Core statements (no ORM flush), so message bodies (emails, names) are
not copied into audit_log.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional

from sqlalchemy import insert, select, update

from src.domain.enums.engagement import OutboxStatusEnum

# A claimed row is invisible to other dispatchers for this long (crash -> retried after it)
CLAIM_LEASE = timedelta(minutes=5)


def _log():
    from src.core.app_logging import logger

    return logger


def _cfg():
    from src.core.settings.notification_settings import notification_settings

    return notification_settings


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _job_type(body: Dict[str, Any]) -> Optional[str]:
    jt = body.get("job_type") if isinstance(body, dict) else None
    return str(jt)[:100] if jt else None


def _short_error(exc: BaseException) -> str:
    # Never include the message body (emails, phones) in errors / logs
    return f"{type(exc).__name__}: {str(exc)[:300]}"[:500]


def backoff_seconds(attempts: int, base: Optional[int] = None, cap: Optional[int] = None) -> int:
    """Exponential backoff after `attempts` failed tries: base, 2*base, 4*base, ... capped."""
    cfg = _cfg()
    base = cfg.outbox_backoff_base_seconds if base is None else base
    cap = cfg.outbox_backoff_max_seconds if cap is None else cap
    n = max(int(attempts), 1)
    return int(min(base * (2 ** min(n - 1, 20)), cap))


def _jsonable(body: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(body, dict):
        raise TypeError("outbox message body must be a dict")
    # Same coercion SQSClient.publish_message would need (json.dumps); Decimals / dates -> str
    return json.loads(json.dumps(body, default=str))


def enqueue(db_session, message_body: Dict[str, Any], *, available_at: Optional[datetime] = None,
            attempts: int = 0, last_error: Optional[str] = None) -> int:
    """
    Insert one message in the caller's transaction (no commit). Returns the outbox row id.
    Use inside the same unit of work as the business change, so both commit or neither does.
    """
    from src.models.outbox import OutboxMessage

    body = _jsonable(message_body)
    return db_session.execute(
        insert(OutboxMessage)
        .values(
            body=body,
            job_type=_job_type(body),
            status=OutboxStatusEnum.PENDING,
            attempts=attempts,
            available_at=available_at or _now(),
            last_error=(last_error or None) and last_error[:500],
            deleted=False,
        )
        .returning(OutboxMessage.id)
    ).scalar_one()


def _session():
    from src.core.db.session import SessionLocal

    return SessionLocal()


def _enqueue_after_failure(db_session, bodies: List[Dict[str, Any]], error: str, commit: bool) -> int:
    """Store messages whose publish failed. Commits. Never raises; returns how many were stored."""
    retry_at = _now() + timedelta(seconds=backoff_seconds(1))
    own = db_session is None
    db = _session() if own else db_session
    try:
        for body in bodies:
            enqueue(db, body, available_at=retry_at, attempts=1, last_error=error)
        if own or commit:
            db.commit()
        return len(bodies)
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        kinds = sorted({_job_type(b) or "?" for b in bodies})
        _log().exception(f"outbox: could not store {len(bodies)} message(s) {kinds}; they are lost")
        return 0
    finally:
        if own:
            db.close()


async def publish_or_enqueue(sqs_client, db_session, body: Dict[str, Any], *, commit: bool = True) -> bool:
    """
    Publish `body` to SQS now; if that fails, store it in the outbox for `dispatch_outbox`.
    Call AFTER your own commit: on fallback the row is committed on `db_session` (unless
    commit=False) or on a short-lived session when `db_session` is None.
    Returns True when published now. Never raises.
    """
    return (await publish_many_or_enqueue(sqs_client, db_session, [body], commit=commit)) == 1


async def publish_many_or_enqueue(sqs_client, db_session, bodies: Iterable[Dict[str, Any]],
                                  *, commit: bool = True) -> int:
    """
    Publish several messages; each one that fails goes to the outbox.
    `sqs_client` None -> a client is opened here (if that fails, everything is enqueued).
    Returns how many were published now. Never raises.
    """
    bodies = [b for b in bodies if b]
    if not bodies:
        return 0
    failed: List[Dict[str, Any]] = []
    error = ""
    published = 0

    async def _send_all(client) -> None:
        nonlocal published, error
        for body in bodies:
            try:
                await client.publish_message(message_body=body)
                published += 1
            except Exception as exc:  # boto / network / serialisation
                error = _short_error(exc)
                failed.append(body)

    try:
        if sqs_client is not None:
            await _send_all(sqs_client)
        else:
            from src.aws_sqs_client.sqs_client import SQSClient

            async with SQSClient() as client:
                await _send_all(client)
    except Exception as exc:  # could not even open the client
        error = _short_error(exc)
        failed = bodies[published:] if not failed else failed + bodies[published + len(failed):]

    if failed:
        kinds = sorted({_job_type(b) or "?" for b in failed})
        _log().warning(f"outbox: SQS publish failed for {len(failed)} message(s) {kinds} ({error[:120]}); enqueued")
        _enqueue_after_failure(db_session, failed, error, commit)
    return published


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------
def _claim(db, limit: int, now: datetime) -> List[Any]:
    """Lock due rows (SKIP LOCKED), push them out of reach for CLAIM_LEASE and count the attempt."""
    from src.models.outbox import OutboxMessage

    rows = db.execute(
        select(OutboxMessage.id, OutboxMessage.body, OutboxMessage.attempts)
        .where(
            OutboxMessage.status == OutboxStatusEnum.PENDING,
            OutboxMessage.available_at <= now,
            OutboxMessage.deleted.is_(False),
        )
        .order_by(OutboxMessage.available_at, OutboxMessage.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    if rows:
        db.execute(
            update(OutboxMessage)
            .where(OutboxMessage.id.in_([r.id for r in rows]))
            .values(available_at=now + CLAIM_LEASE, attempts=OutboxMessage.attempts + 1)
        )
    db.commit()
    return rows


async def dispatch_outbox(sqs_client, limit: Optional[int] = None, *,
                          session_factory: Optional[Callable[[], Any]] = None) -> Dict[str, int]:
    """
    Publish due outbox messages. Claims rows with FOR UPDATE SKIP LOCKED (safe to run several
    dispatchers), publishes each, then marks it sent or schedules a retry with exponential
    backoff; after `outbox_max_attempts` the row is marked failed (CS can requeue it).
    Returns counts {"claimed", "sent", "retry", "failed"}.
    """
    from src.models.outbox import OutboxMessage

    cfg = _cfg()
    limit = int(limit or cfg.outbox_batch_size)
    db = (session_factory or _session)()
    counts = {"claimed": 0, "sent": 0, "retry": 0, "failed": 0}
    try:
        db.info["current_user_id"] = None
        rows = _claim(db, limit, _now())
        counts["claimed"] = len(rows)
        for r in rows:
            attempts = (r.attempts or 0) + 1
            try:
                await sqs_client.publish_message(message_body=r.body)
                values = dict(status=OutboxStatusEnum.SENT, sent_at=_now(), last_error=None)
                counts["sent"] += 1
            except Exception as exc:
                err = _short_error(exc)
                if attempts >= cfg.outbox_max_attempts:
                    values = dict(status=OutboxStatusEnum.FAILED, last_error=err)
                    counts["failed"] += 1
                    _log().error(f"outbox: message {r.id} ({_job_type(r.body)}) failed {attempts} times; giving up")
                else:
                    values = dict(last_error=err,
                                  available_at=_now() + timedelta(seconds=backoff_seconds(attempts)))
                    counts["retry"] += 1
            try:
                db.execute(update(OutboxMessage).where(OutboxMessage.id == r.id).values(**values))
                db.commit()
            except Exception:
                db.rollback()
                _log().exception(f"outbox: could not record result for message {r.id}; lease will expire")
        return counts
    finally:
        db.close()


def requeue_failed(db_session, ids: Optional[Iterable[int]] = None) -> int:
    """Put FAILED messages back to PENDING (all, or the given ids). Caller commits."""
    from src.models.outbox import OutboxMessage

    stmt = update(OutboxMessage).where(OutboxMessage.status == OutboxStatusEnum.FAILED)
    if ids is not None:
        stmt = stmt.where(OutboxMessage.id.in_(list(ids)))
    result = db_session.execute(stmt.values(status=OutboxStatusEnum.PENDING, attempts=0, available_at=_now()))
    return int(result.rowcount or 0)


__all__ = [
    "enqueue",
    "publish_or_enqueue",
    "publish_many_or_enqueue",
    "dispatch_outbox",
    "requeue_failed",
    "backoff_seconds",
]
