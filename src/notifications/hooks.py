"""
Hooks other code calls after a commit:

    await on_ship_status_changed(ship_id, old_status, new_status)
    await send_tracking_link(ship_id, extra_phones=[...])
    await on_ship_status_changes([(ship_id, old_status, new_status), ...])

Both open their own DB session and SQS client when none is passed and never raise
(a notification problem must not break the shipment flow); they return what they published.
Messages SQS rejects are stored in the outbox (src/notifications/outbox.py) and retried.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.services.notifications import NotificationEvent, build_notification_message

# Statuses that already have a dedicated email job (ship accepted / ship completed / commission):
# the status-change notification goes out on SMS + Telegram only for these.
STATUSES_WITH_DEDICATED_EMAIL = {"accepted_by_shipper", "completed"}


def _log():
    from src.core.app_logging import logger

    return logger


def _value(status: Any) -> Optional[str]:
    if status is None:
        return None
    return str(getattr(status, "value", status))


def _ship_context(ship, tracking_url: Optional[str]) -> Dict[str, Any]:
    return {
        "ship_id": ship.id,
        "tracking_number": ship.tracking_number,
        "origin": _value(ship.origin),
        "destination": _value(ship.destination),
        "eta": ship.delivery_date.isoformat() if ship.delivery_date else None,
        "tracking_url": tracking_url,
    }


def ship_transporter_org_ids(db, ship_id: int) -> List[int]:
    from sqlalchemy import select

    from src.domain.enums.ship_item import ShipItemStatusEnum
    from src.models.models import ShipItem

    stmt = select(ShipItem.transporter_id).where(
        ShipItem.ship_id == ship_id,
        ShipItem.deleted.is_(False),
        ShipItem.status.notin_([ShipItemStatusEnum.REJECTED_BY_SHIPPER]),
    ).distinct()
    return [i for i in db.scalars(stmt).all() if i is not None]


def build_tracking_link_message(ship, extra_phones: Sequence[str] = (), include_shipper: bool = True) -> Dict[str, Any]:
    from src.core.settings.notification_settings import notification_settings as cfg

    recipients: List[Dict[str, Any]] = [{"organization_id": ship.shipper_id}] if include_shipper else []
    recipients += [{"phone": p} for p in extra_phones]
    ctx = _ship_context(ship, cfg.tracking_url(ship.tracking_number))
    # Manual re-shares within the dedupe window should still go out
    ctx["share_seq"] = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return build_notification_message(NotificationEvent.TRACKING_LINK, recipients, ctx)


def build_ship_status_changed_messages(db, ship_id: int, old_status: Any, new_status: Any) -> Tuple[List[Dict[str, Any]], bool]:
    """
    Messages for a ship status change (sync, read-only). Returns (messages, wants_tracking_link):
    wants_tracking_link is True when the ship just became IN_TRANSIT and no automatic
    tracking link was sent before.
    """
    from sqlalchemy import select

    from src.core.settings.notification_settings import notification_settings as cfg
    from src.domain.ship_status import TRACKABLE_SHIP_STATUSES
    from src.models.engagement import TrackingShare
    from src.models.models import Ship

    old_v, new_v = _value(old_status), _value(new_status)
    if not new_v or old_v == new_v:
        return [], False
    ship = db.get(Ship, ship_id)
    if ship is None or ship.deleted:
        return [], False

    trackable = new_v in {s.value for s in TRACKABLE_SHIP_STATUSES}
    ctx = _ship_context(ship, cfg.tracking_url(ship.tracking_number) if trackable else None)
    ctx.update({"old_status": old_v, "new_status": new_v})
    channels = ["sms", "telegram"] if new_v in STATUSES_WITH_DEDICATED_EMAIL else None

    recipients = [{"organization_id": ship.shipper_id}]
    recipients += [{"organization_id": oid} for oid in ship_transporter_org_ids(db, ship_id) if oid != ship.shipper_id]
    messages = [build_notification_message(NotificationEvent.SHIP_STATUS_CHANGED, recipients, ctx, channels)]

    wants_link = False
    if new_v == "in_transit":
        already = db.scalars(
            select(TrackingShare.id).where(TrackingShare.ship_id == ship_id, TrackingShare.automatic.is_(True))
        ).first()
        wants_link = already is None
    return messages, wants_link


async def _publish(messages: List[Dict[str, Any]], sqs_client=None) -> None:
    """Publish now; anything SQS rejects goes to the outbox (dispatch_outbox job). Never raises."""
    if not messages:
        return
    from src.notifications.outbox import publish_many_or_enqueue

    # db_session=None: the outbox opens its own short session only if a publish fails
    await publish_many_or_enqueue(sqs_client, None, messages)


def _session():
    from src.core.db.session import SessionLocal

    return SessionLocal()


async def on_ship_status_changed(ship_id: int, old_status: Any, new_status: Any, sqs_client=None) -> List[Dict[str, Any]]:
    """
    Publish SHIP_STATUS_CHANGED to the shipper org and every transporter org on the ship;
    when the ship first becomes IN_TRANSIT also send the tracking link to the shipper.
    Call AFTER the status change is committed. Never raises.
    """
    try:
        def _build():
            from src.models.engagement import TrackingShare

            db = _session()
            try:
                messages, wants_link = build_ship_status_changed_messages(db, ship_id, old_status, new_status)
                if wants_link:
                    from src.models.models import Ship

                    ship = db.get(Ship, ship_id)
                    messages.append(build_tracking_link_message(ship))
                    db.add(TrackingShare(ship_id=ship_id, automatic=True, extra_phone_count=0))
                    db.commit()
                return messages
            finally:
                db.close()

        messages = await asyncio.to_thread(_build)
        await _publish(messages, sqs_client)
        return messages
    except Exception:
        _log().exception(f"on_ship_status_changed failed for ship {ship_id}")
        return []


async def on_ship_status_changes(transitions: Sequence[Tuple[int, Any, Any]], sqs_client=None) -> int:
    """
    `on_ship_status_changed` for several (ship_id, old_status, new_status) tuples (e.g. from
    PaymentFulfillmentService). No-op transitions are skipped. Returns messages published. Never raises.
    """
    count = 0
    for ship_id, old_status, new_status in transitions or ():
        if _value(old_status) == _value(new_status):
            continue
        count += len(await on_ship_status_changed(ship_id, old_status, new_status, sqs_client=sqs_client))
    return count


def count_recent_shares(db, ship_id: int, hours: int = 24) -> int:
    from sqlalchemy import func, select

    from src.models.engagement import TrackingShare

    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    return int(db.scalar(
        select(func.count(TrackingShare.id)).where(
            TrackingShare.ship_id == ship_id,
            TrackingShare.automatic.is_(False),
            TrackingShare.created_at >= since,
        )
    ) or 0)


async def send_tracking_link(
    ship_id: int,
    extra_phones: Optional[Sequence[str]] = None,
    *,
    db=None,
    sqs_client=None,
    shared_by_user_id: Optional[int] = None,
    automatic: bool = False,
    include_shipper: bool = True,
) -> Optional[Dict[str, Any]]:
    """
    Send `{public_base_url}/track/{tracking_number}` to the shipper org (unless include_shipper=False)
    and to extra phones (SMS only).
    Records a TrackingShare row. Does no ownership / rate-limit checks: the endpoint does.
    Pass `db` to use the caller's session (it is committed here). Never raises.
    """
    from src.models.engagement import TrackingShare
    from src.models.models import Ship
    from src.notifications.contact import normalize_phone

    phones = [p for p in (normalize_phone(x) for x in (extra_phones or [])) if p]
    phones = list(dict.fromkeys(phones))

    def _build(session):
        ship = session.get(Ship, ship_id)
        if ship is None or ship.deleted:
            return None
        if not include_shipper and not phones:
            return None
        message = build_tracking_link_message(ship, phones, include_shipper)
        session.add(TrackingShare(ship_id=ship_id, shared_by_user_id=shared_by_user_id,
                                  automatic=automatic, extra_phone_count=len(phones)))
        session.commit()
        return message

    try:
        if db is not None:
            message = _build(db)
        else:
            def _own():
                s = _session()
                try:
                    return _build(s)
                finally:
                    s.close()
            message = await asyncio.to_thread(_own)
        if message:
            await _publish([message], sqs_client)
        return message
    except Exception:
        _log().exception(f"send_tracking_link failed for ship {ship_id}")
        return None
