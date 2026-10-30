"""Debounced truck alerts + notification messages."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import and_, insert, or_, select, update
from sqlalchemy.orm import Session

from src.core.settings.tracking_settings import tracking_settings
from src.domain.enums.tracking import AlertSeverityEnum, TruckAlertTypeEnum
from src.models.tracking import TruckAlert
from src.services.notifications import NotificationEvent, build_notification_message

ALERT_EVENT = {
    TruckAlertTypeEnum.ROUTE_DEVIATION: NotificationEvent.ROUTE_DEVIATION,
    TruckAlertTypeEnum.UNUSUAL_STOP: NotificationEvent.UNUSUAL_STOP,
    TruckAlertTypeEnum.NIGHT_STOP: NotificationEvent.UNUSUAL_STOP,
    TruckAlertTypeEnum.LATE: NotificationEvent.SHIP_LATE,
    TruckAlertTypeEnum.GPS_OFFLINE: NotificationEvent.GPS_OFFLINE,
}


@dataclass
class ActiveItem:
    """A ship item currently on the road (status started / picked_up, truck assigned)."""
    ship_item_id: int
    ship_id: int
    truck_id: int
    driver_id: Optional[int]
    transporter_id: int
    shipper_org_id: int
    tracking_number: str
    status: Any
    delivery_date: Optional[datetime]
    origin: Any
    destination: Any
    plate_number: Optional[str] = None


@dataclass
class _AlertRow:
    id: int
    started_at: datetime
    resolved_at: Optional[datetime]


class AlertBook:
    """
    In-memory view of open + recent alerts for a set of ship items, loaded with one query.
    Guarantees max one alert per (ship_item, type) per debounce window, and never two open.
    """

    def __init__(self, db: Session, ship_item_ids: Iterable[int], now: datetime):
        self.db = db
        self.now = now
        self.window = timedelta(minutes=tracking_settings.alert_debounce_minutes)
        self._rows: Dict[Tuple[int, TruckAlertTypeEnum], List[_AlertRow]] = {}
        ids = list(set(ship_item_ids))
        if not ids:
            return
        rows = db.execute(
            select(TruckAlert.id, TruckAlert.ship_item_id, TruckAlert.type, TruckAlert.started_at, TruckAlert.resolved_at)
            .where(
                TruckAlert.ship_item_id.in_(ids),
                TruckAlert.deleted.is_(False),
                or_(TruckAlert.resolved_at.is_(None), TruckAlert.started_at >= now - self.window),
            )
        ).all()
        for r in rows:
            self._rows.setdefault((r.ship_item_id, r.type), []).append(_AlertRow(r.id, r.started_at, r.resolved_at))

    def has_open(self, ship_item_id: int, alert_type: TruckAlertTypeEnum) -> bool:
        return any(r.resolved_at is None for r in self._rows.get((ship_item_id, alert_type), []))

    def raise_alert(
        self,
        item: ActiveItem,
        alert_type: TruckAlertTypeEnum,
        severity: AlertSeverityEnum,
        started_at: datetime,
        lat: Optional[float],
        lng: Optional[float],
        details: Dict[str, Any],
    ) -> Optional[int]:
        """Insert the alert unless one is open or one started within the debounce window. Returns new id or None."""
        rows = self._rows.get((item.ship_item_id, alert_type), [])
        if any(r.resolved_at is None for r in rows):
            return None
        if any(r.started_at >= self.now - self.window for r in rows):
            return None
        new_id = self.db.execute(
            insert(TruckAlert)
            .values(
                truck_id=item.truck_id,
                ship_item_id=item.ship_item_id,
                ship_id=item.ship_id,
                transporter_id=item.transporter_id,
                driver_id=item.driver_id,
                type=alert_type,
                severity=severity,
                started_at=started_at,
                latitude=lat,
                longitude=lng,
                details=details,
                deleted=False,
            )
            .returning(TruckAlert.id)
        ).scalar_one()
        self._rows.setdefault((item.ship_item_id, alert_type), []).append(_AlertRow(new_id, started_at, None))
        return new_id

    def resolve(self, ship_item_id: int, alert_type: TruckAlertTypeEnum, at: datetime) -> None:
        rows = self._rows.get((ship_item_id, alert_type), [])
        open_ids = [r.id for r in rows if r.resolved_at is None]
        if not open_ids:
            return
        self.db.execute(update(TruckAlert).where(TruckAlert.id.in_(open_ids)).values(resolved_at=at))
        for r in rows:
            if r.resolved_at is None:
                r.resolved_at = at


def resolve_all_open_for_item(db: Session, ship_item_id: int, at: datetime) -> None:
    db.execute(
        update(TruckAlert)
        .where(and_(TruckAlert.ship_item_id == ship_item_id, TruckAlert.resolved_at.is_(None)))
        .values(resolved_at=at)
    )


def alert_notification(item: ActiveItem, alert_type: TruckAlertTypeEnum, alert_id: int, context: Dict[str, Any]) -> List[dict]:
    """Deviation / stops / GPS offline -> transporter org; late -> shipper org + transporter org."""
    event = ALERT_EVENT[alert_type]
    if alert_type == TruckAlertTypeEnum.LATE:
        recipients = [{"organization_id": item.shipper_org_id}, {"organization_id": item.transporter_id}]
    else:
        recipients = [{"organization_id": item.transporter_id}]
    ctx = {
        "alert_id": alert_id,
        "alert_type": alert_type.value,
        "ship_id": item.ship_id,
        "ship_item_id": item.ship_item_id,
        "tracking_number": item.tracking_number,
        "truck_id": item.truck_id,
        "plate_number": item.plate_number,
        **context,
    }
    return [build_notification_message(event, recipients, ctx)]


def milestone_notification(item: ActiveItem, context: Dict[str, Any]) -> dict:
    ctx = {
        "ship_id": item.ship_id,
        "ship_item_id": item.ship_item_id,
        "tracking_number": item.tracking_number,
        **context,
    }
    return build_notification_message(NotificationEvent.SHIP_MILESTONE, [{"organization_id": item.shipper_org_id}], ctx)
