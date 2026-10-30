"""
`send_notification` job: deliver one NotificationEvent over SMS / Telegram / email.

Payload (see src/services/notifications.build_notification_message):
    {"event": str, "recipients": [...], "context": {...}, "channels": [..] | None}

Flow:
1. Resolve recipients to contacts (ContactPreference overrides user/driver/org contact data).
2. Plan one delivery per (channel, address); apply opt-outs and quiet hours.
   Non-urgent SMS in quiet hours is DEFERRED: a deferred_notification row is stored with the
   log row and the `flush_deferred_notifications` job sends it when quiet hours end.
3. Claim each delivery in notification_log by idempotency key (SQS may redeliver):
   already SENT / SKIPPED / DEFERRED / in-flight -> not sent again; FAILED -> retried up to max attempts.
4. Send through the channel provider and record the outcome.
5. If a delivery failed and can still be retried, raise so SQS redelivers the message.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from src.jobs.base import Job

VOLATILE_CONTEXT_KEYS = {"sent_at", "published_at", "generated_at", "timestamp", "now"}
PENDING_STALE_AFTER = timedelta(minutes=10)


class NotificationDeliveryError(Exception):
    """Raised after recording, so SQS redelivers the message and failed deliveries are retried."""


def _log():
    from src.core.app_logging import logger

    return logger


def dedupe_bucket(now: datetime, window_hours: int) -> int:
    window = max(1, int(window_hours)) * 3600
    return int(now.timestamp() // window)


def idempotency_key(event: str, recipient_key: str, context: Dict[str, Any], bucket: int,
                    include_volatile: bool = False) -> str:
    """
    sha256(event | recipient | context | window bucket).
    Publishers may set context["dedupe_key"] to control what counts as "the same" notification;
    otherwise the whole context (minus volatile timestamps) is used.
    include_volatile=True (one-time code events): the whole context is used, so a resend with a new
    code or timestamp is a new delivery while an SQS redelivery of the same message is not.
    """
    ctx = context or {}
    if ctx.get("dedupe_key") is not None:
        basis: Any = str(ctx["dedupe_key"])
    elif include_volatile:
        basis = dict(ctx)
    else:
        basis = {k: v for k, v in ctx.items() if k not in VOLATILE_CONTEXT_KEYS}
    raw = json.dumps([event, recipient_key, basis, bucket], sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass
class ClaimedDelivery:
    log_id: int
    channel: str
    address: str
    language: str
    silent: bool
    attempt: int


class SendNotification(Job):
    def __init__(self, providers: Optional[Dict[str, Any]] = None, session_factory=None):
        # Injection points for tests
        self._providers = providers or {}
        self._session_factory = session_factory

    # ------------------------------------------------------------------
    async def run(self, payload: Dict[str, Any]) -> None:
        from src.core.settings.notification_settings import notification_settings as cfg
        from src.notifications.templates import has_template

        payload = payload or {}
        event = payload.get("event")
        recipients = payload.get("recipients") or []
        context = payload.get("context") or {}
        channels = payload.get("channels")

        if not event or not has_template(event):
            _log().error(f"send_notification: unknown event {event!r}; dropping")
            return
        if not isinstance(context, dict) or not isinstance(recipients, list):
            _log().error("send_notification: malformed payload; dropping")
            return

        claimed = await asyncio.to_thread(self._prepare, event, recipients, context, channels, cfg)
        if not claimed:
            _log().info(f"send_notification: {event}: nothing to send (no recipients / all deduplicated)")
            return

        results = []
        for item in claimed:
            results.append((item, await self._deliver(event, context, item)))

        retry_needed = await asyncio.to_thread(self._record, results, cfg.notification_max_attempts)
        sent = sum(1 for _, r in results if r.ok)
        _log().info(f"send_notification: {event}: sent={sent} failed={len(results) - sent}")
        if retry_needed:
            raise NotificationDeliveryError(f"{event}: {retry_needed} delivery(ies) failed; will retry")

    # ------------------------------------------------------------------
    def _session(self):
        if self._session_factory:
            return self._session_factory()
        from src.core.db.session import SessionLocal

        return SessionLocal()

    def _provider(self, channel: str):
        if channel not in self._providers:
            from src.notifications.providers import get_provider

            self._providers[channel] = get_provider(channel)
        return self._providers[channel]

    async def _deliver(self, event: str, context: Dict[str, Any], item: ClaimedDelivery):
        from src.notifications.providers import OutgoingMessage, SendResult
        from src.notifications.templates import SECRET_CODE_EVENTS, render_notification

        try:
            rendered = render_notification(event, item.language, context)
            text = rendered.telegram_text if item.channel == "telegram" else rendered.text
            msg = OutgoingMessage(text=text, subject=rendered.subject, silent=item.silent,
                                  link_url=context.get("tracking_url"), sensitive=event in SECRET_CODE_EVENTS)
            return await self._provider(item.channel).send(item.address, msg)
        except Exception as exc:  # template / provider bug: record, don't crash the batch
            return SendResult(ok=False, provider=item.channel, error=f"{type(exc).__name__}: {str(exc)[:300]}")

    # ------------------------------------------------------------------
    def _prepare(self, event, recipients, context, channels, cfg) -> List[ClaimedDelivery]:
        from sqlalchemy import insert, select
        from sqlalchemy.exc import IntegrityError

        from src.domain.enums.engagement import NotificationChannelEnum, NotificationStatusEnum
        from src.models.engagement import NotificationLog
        from src.models.outbox import DeferredNotification
        from src.notifications.contact import mask_address
        from src.notifications.recipients import (
            SqlContactDirectory, local_hour, plan_deliveries, quiet_hours_end_at, resolve_recipients,
        )
        from src.notifications.templates import NO_DEDUPE_EVENTS, URGENT_EVENTS, normalize_language

        now = datetime.now(timezone.utc)
        window = timedelta(hours=max(1, cfg.notification_dedupe_window_hours))
        bucket = dedupe_bucket(now, cfg.notification_dedupe_window_hours)
        done_statuses = (NotificationStatusEnum.SENT, NotificationStatusEnum.SKIPPED, NotificationStatusEnum.DEFERRED)
        default_lang = normalize_language(cfg.notification_default_language)

        db = self._session()
        claimed: List[ClaimedDelivery] = []
        try:
            db.info["current_user_id"] = None
            contacts = resolve_recipients(SqlContactDirectory(db), recipients)
            plan = plan_deliveries(
                contacts, channels, default_lang,
                local_hour(cfg.notification_quiet_hours_timezone, now),
                urgent=event in URGENT_EVENTS,
            )
            for d in plan:
                channel_enum = NotificationChannelEnum(d.channel)
                no_dedupe = event in NO_DEDUPE_EVENTS
                key = idempotency_key(event, d.contact.key, context, bucket, include_volatile=no_dedupe)

                def find(k):
                    return db.scalars(
                        select(NotificationLog)
                        .where(NotificationLog.idempotency_key == k, NotificationLog.channel == channel_enum)
                        .with_for_update()
                    ).first()

                row = find(key)
                if row is None and not no_dedupe:
                    prev = find(idempotency_key(event, d.contact.key, context, bucket - 1))
                    if prev is not None and prev.status in done_statuses \
                            and prev.created_at and prev.created_at > now - window:
                        db.rollback()
                        continue
                if row is None:
                    row = NotificationLog(
                        event=event,
                        idempotency_key=key,
                        channel=channel_enum,
                        recipient_type=d.contact.kind,
                        recipient_id=d.contact.id,
                        recipient_masked=mask_address(d.channel, d.address),
                        language=normalize_language(d.language, default_lang),
                        status=(NotificationStatusEnum.SKIPPED if d.skip_reason
                                else NotificationStatusEnum.DEFERRED if d.deferred
                                else NotificationStatusEnum.PENDING),
                        error=d.skip_reason or ("quiet_hours" if d.deferred else None),
                        attempt_count=0 if (d.skip_reason or d.deferred) else 1,
                    )
                    db.add(row)
                    try:
                        if d.deferred and not d.skip_reason:
                            db.flush()
                            # Core insert: the full address must not be copied into audit_log
                            db.execute(insert(DeferredNotification).values(
                                notification_log_id=row.id,
                                event=event,
                                context=context,
                                channel=channel_enum,
                                address=d.address,
                                language=normalize_language(d.language, default_lang),
                                recipient_type=d.contact.kind,
                                recipient_id=d.contact.id,
                                quiet_hours_start=d.contact.quiet_hours_start,
                                quiet_hours_end=d.contact.quiet_hours_end,
                                send_after=quiet_hours_end_at(d.contact.quiet_hours_start, d.contact.quiet_hours_end,
                                                              now, cfg.notification_quiet_hours_timezone),
                                deleted=False,
                            ))
                        db.commit()
                    except IntegrityError:  # a concurrent redelivery claimed it first
                        db.rollback()
                        continue
                    if d.skip_reason or d.deferred:
                        continue
                else:
                    if row.status in done_statuses:
                        db.rollback()
                        continue
                    if row.status == NotificationStatusEnum.PENDING and row.updated_at \
                            and row.updated_at > now - PENDING_STALE_AFTER:
                        db.rollback()
                        continue
                    if (row.attempt_count or 0) >= cfg.notification_max_attempts:
                        db.rollback()
                        continue
                    row.status = NotificationStatusEnum.PENDING
                    row.attempt_count = (row.attempt_count or 0) + 1
                    db.commit()
                claimed.append(ClaimedDelivery(
                    log_id=row.id, channel=d.channel, address=d.address,
                    language=normalize_language(d.language, default_lang),
                    silent=d.silent, attempt=row.attempt_count,
                ))
            return claimed
        finally:
            db.close()

    def _record(self, results, max_attempts: int) -> int:
        from src.domain.enums.engagement import NotificationStatusEnum
        from src.models.engagement import NotificationLog

        retry_needed = 0
        db = self._session()
        try:
            db.info["current_user_id"] = None
            for item, result in results:
                row = db.get(NotificationLog, item.log_id)
                if row is None:
                    continue
                row.provider = (result.provider or "")[:32]
                row.provider_message_id = (result.message_id or None) and str(result.message_id)[:128]
                if result.ok:
                    row.status = NotificationStatusEnum.SENT
                    row.error = None
                    row.sent_at = datetime.now(timezone.utc)
                else:
                    row.status = NotificationStatusEnum.FAILED
                    row.error = (result.error or "unknown error")[:500]
                    if item.attempt < max_attempts:
                        retry_needed += 1
            db.commit()
            return retry_needed
        finally:
            db.close()
