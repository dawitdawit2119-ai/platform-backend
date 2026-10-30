"""
Deferred (quiet-hours) deliveries: `flush_deferred(...)` is run by the
`flush_deferred_notifications` job every 15 minutes.

A row is due when send_after <= now. Before sending, the recipient is re-checked: rows older
than `notification_deferred_max_age_hours` (24h) are dropped, and so are rows whose recipient
opted out of SMS or changed the number in the meantime. If the recipient is (again) in quiet
hours, the row is pushed to the end of that window. Delivery is at-least-once: a row claimed
by a run that crashed is retried after CLAIM_STALE_AFTER.

The full address is cleared once a row is sent / dropped / failed. Never logs addresses.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import and_, or_, select, update

from src.domain.enums.engagement import DeferredNotificationStatusEnum as DS
from src.domain.enums.engagement import NotificationStatusEnum

CLAIM_STALE_AFTER = timedelta(minutes=10)
RETRY_DELAY = timedelta(minutes=5)


def _log():
    from src.core.app_logging import logger

    return logger


@dataclass
class _Claimed:
    id: int
    log_id: int
    event: str
    context: Dict[str, Any]
    channel: str
    address: str
    language: str
    attempts: int


def _current_contact(directory, recipient_type: str, recipient_id: Optional[int]):
    if recipient_type == "user" and recipient_id is not None:
        return directory.user_contact(recipient_id)
    if recipient_type == "driver" and recipient_id is not None:
        return directory.driver_contact(recipient_id)
    if recipient_type == "organization" and recipient_id is not None:
        return directory.organization_contact(recipient_id)
    return "raw"  # raw contacts cannot be re-checked


def _finish(db, row_id: int, log_id: int, status: DS, log_status: NotificationStatusEnum, error: Optional[str],
            now: datetime, **log_values) -> None:
    from src.models.engagement import NotificationLog
    from src.models.outbox import DeferredNotification

    values: Dict[str, Any] = dict(status=status, address=None, last_error=error)
    if status == DS.SENT:
        values["sent_at"] = now
    db.execute(update(DeferredNotification).where(DeferredNotification.id == row_id).values(**values))
    db.execute(update(NotificationLog).where(NotificationLog.id == log_id)
               .values(status=log_status, error=error, **log_values))


def _claim(db, now: datetime, limit: int, cfg) -> List[_Claimed]:
    from src.models.outbox import DeferredNotification as D
    from src.notifications.recipients import SqlContactDirectory, in_quiet_hours, local_hour, quiet_hours_end_at

    rows = db.execute(
        select(D.id, D.notification_log_id, D.event, D.context, D.channel, D.address, D.language,
               D.recipient_type, D.recipient_id, D.attempts, D.created_at)
        .where(
            D.deleted.is_(False),
            or_(
                and_(D.status == DS.PENDING, D.send_after <= now),
                and_(D.status == DS.SENDING, D.claimed_at < now - CLAIM_STALE_AFTER),
            ),
        )
        .order_by(D.send_after, D.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()

    max_age = timedelta(hours=max(1, cfg.notification_deferred_max_age_hours))
    hour = local_hour(cfg.notification_quiet_hours_timezone, now)
    directory = SqlContactDirectory(db)
    claimed: List[_Claimed] = []
    for r in rows:
        created = r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=timezone.utc)
        if created < now - max_age or not r.address:
            _finish(db, r.id, r.notification_log_id, DS.DROPPED, NotificationStatusEnum.SKIPPED, "deferred_expired", now)
            continue
        channel = getattr(r.channel, "value", r.channel)
        contact = _current_contact(directory, r.recipient_type, r.recipient_id)
        if contact is None or (contact != "raw" and not contact.enabled(channel)):
            _finish(db, r.id, r.notification_log_id, DS.DROPPED, NotificationStatusEnum.SKIPPED, "opted_out", now)
            continue
        if contact != "raw":
            if (contact.address(channel) or "") != r.address:
                _finish(db, r.id, r.notification_log_id, DS.DROPPED, NotificationStatusEnum.SKIPPED,
                        "address_changed", now)
                continue
            if in_quiet_hours(contact.quiet_hours_start, contact.quiet_hours_end, hour):
                db.execute(update(D).where(D.id == r.id).values(
                    status=DS.PENDING,
                    send_after=quiet_hours_end_at(contact.quiet_hours_start, contact.quiet_hours_end, now,
                                                  cfg.notification_quiet_hours_timezone),
                ))
                continue
        db.execute(update(D).where(D.id == r.id).values(status=DS.SENDING, claimed_at=now, attempts=D.attempts + 1))
        claimed.append(_Claimed(r.id, r.notification_log_id, r.event, r.context or {}, channel, r.address,
                                r.language or "en", (r.attempts or 0) + 1))
    db.commit()
    return claimed


async def flush_deferred(providers: Optional[Dict[str, Any]] = None,
                         session_factory: Optional[Callable[[], Any]] = None,
                         now: Optional[datetime] = None) -> Dict[str, int]:
    """Send due deferred deliveries. Returns counts {"claimed", "sent", "failed", "retry"}."""
    import asyncio

    from src.core.settings.notification_settings import notification_settings as cfg
    from src.models.engagement import NotificationLog
    from src.models.outbox import DeferredNotification as D
    from src.notifications.providers import OutgoingMessage, get_provider
    from src.notifications.templates import render_notification

    providers = providers if providers is not None else {}
    if session_factory is None:
        from src.core.db.session import SessionLocal

        session_factory = SessionLocal
    now = now or datetime.now(timezone.utc)
    counts = {"claimed": 0, "sent": 0, "failed": 0, "retry": 0}

    def _claim_sync():
        db = session_factory()
        try:
            db.info["current_user_id"] = None
            return _claim(db, now, cfg.notification_deferred_batch_size, cfg)
        finally:
            db.close()

    claimed = await asyncio.to_thread(_claim_sync)
    counts["claimed"] = len(claimed)
    if not claimed:
        return counts

    results = []
    for item in claimed:
        try:
            rendered = render_notification(item.event, item.language, item.context)
            text = rendered.telegram_text if item.channel == "telegram" else rendered.text
            if item.channel not in providers:
                providers[item.channel] = get_provider(item.channel)
            result = await providers[item.channel].send(item.address, OutgoingMessage(
                text=text, subject=rendered.subject, link_url=item.context.get("tracking_url")))
        except Exception as exc:
            from src.notifications.providers import SendResult

            result = SendResult(ok=False, provider=item.channel, error=f"{type(exc).__name__}: {str(exc)[:300]}")
        results.append((item, result))

    def _record_sync():
        db = session_factory()
        try:
            db.info["current_user_id"] = None
            done = datetime.now(timezone.utc)
            for item, result in results:
                log_values = dict(provider=(result.provider or "")[:32],
                                  provider_message_id=(result.message_id or None) and str(result.message_id)[:128],
                                  attempt_count=NotificationLog.attempt_count + 1)
                if result.ok:
                    _finish(db, item.id, item.log_id, DS.SENT, NotificationStatusEnum.SENT, None, done,
                            sent_at=done, **log_values)
                    counts["sent"] += 1
                elif item.attempts >= cfg.notification_max_attempts:
                    _finish(db, item.id, item.log_id, DS.FAILED, NotificationStatusEnum.FAILED,
                            (result.error or "unknown error")[:500], done, **log_values)
                    counts["failed"] += 1
                else:
                    db.execute(update(D).where(D.id == item.id).values(
                        status=DS.PENDING, send_after=done + RETRY_DELAY * item.attempts,
                        last_error=(result.error or "unknown error")[:500]))
                    db.execute(update(NotificationLog).where(NotificationLog.id == item.log_id).values(
                        error=(result.error or "unknown error")[:500], **log_values))
                    counts["retry"] += 1
            db.commit()
        finally:
            db.close()

    await asyncio.to_thread(_record_sync)
    _log().info(f"flush_deferred_notifications: {counts}")
    return counts


__all__ = ["flush_deferred"]
