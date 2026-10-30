"""
Hooks for the ship item status endpoints. Both are best-effort: they log and swallow errors so a
tracking problem never blocks a status change. Call them AFTER the status update has committed.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from src.core.app_logging import logger
from src.domain.enums.tracking import MilestoneSourceEnum, MilestoneTypeEnum
from src.models.models import LocationLog, ShipItem
from src.models.tracking import ShipmentMilestone
from src.services.tracking.alerts import resolve_all_open_for_item
from src.services.tracking.geo import utcnow


def record_item_milestone(
    db: Session,
    ship_item: ShipItem,
    mtype: MilestoneTypeEnum,
    source: MilestoneSourceEnum,
    occurred_at: Optional[datetime] = None,
    geofence_id: Optional[int] = None,
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
    note: Optional[str] = None,
    created_by: Optional[int] = None,
    use_truck_position: bool = True,
) -> Optional[int]:
    """Insert one milestone idempotently. Returns the new id, or None if it already existed."""
    occurred_at = occurred_at or utcnow()
    if use_truck_position and latitude is None and ship_item.truck_id:
        pos = db.execute(
            select(LocationLog.latitude, LocationLog.longitude)
            .where(LocationLog.truck_id == ship_item.truck_id, LocationLog.deleted.is_(False))
            .order_by(LocationLog.gps_time.desc(), LocationLog.id.desc())
            .limit(1)
        ).first()
        if pos:
            latitude, longitude = pos.latitude, pos.longitude
    stmt = (
        pg_insert(ShipmentMilestone)
        .values(
            ship_id=ship_item.ship_id, ship_item_id=ship_item.id, truck_id=ship_item.truck_id,
            geofence_id=geofence_id, type=mtype, source=source, occurred_at=occurred_at,
            latitude=latitude, longitude=longitude, note=note, created_by=created_by, deleted=False,
        )
        .on_conflict_do_nothing(constraint="uq_shipment_milestone_event")
        .returning(ShipmentMilestone.id)
    )
    return db.execute(stmt).scalar_one_or_none()


def on_ship_item_picked_up(db: Session, ship_item_id: int, user_id: Optional[int] = None) -> None:
    try:
        item = db.get(ShipItem, ship_item_id)
        if item is None:
            return
        record_item_milestone(db, item, MilestoneTypeEnum.PICKED_UP, MilestoneSourceEnum.SYSTEM, created_by=user_id)
        db.commit()
    except Exception as exc:  # never block the status change
        db.rollback()
        logger.error(f"tracking hook on_ship_item_picked_up({ship_item_id}) failed: {exc}")


def on_ship_item_delivered(db: Session, ship_item_id: int, user_id: Optional[int] = None) -> None:
    """Records the delivered milestone, closes open alerts and computes the driver trip score."""
    from src.services.tracking.scorecard import compute_trip_score

    try:
        item = db.get(ShipItem, ship_item_id)
        if item is None:
            return
        now = utcnow()
        record_item_milestone(db, item, MilestoneTypeEnum.DELIVERED, MilestoneSourceEnum.SYSTEM,
                              occurred_at=now, created_by=user_id)
        resolve_all_open_for_item(db, ship_item_id, now)
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.error(f"tracking hook on_ship_item_delivered({ship_item_id}) milestone failed: {exc}")
    try:
        compute_trip_score(db, ship_item_id, commit=True)
    except Exception as exc:
        db.rollback()
        logger.error(f"tracking hook on_ship_item_delivered({ship_item_id}) scorecard failed: {exc}")


# ---------------------------------------------------------------------------
# Customs -> shipment timeline. Runs inside the customs status-change transaction
# (in a savepoint), so it only flushes; the customs service commits.
# ---------------------------------------------------------------------------
def record_customs_milestone(db: Session, change) -> None:
    from src.domain.enums.compliance import CustomsStatusEnum

    mtype = {
        CustomsStatusEnum.RELEASED: MilestoneTypeEnum.CUSTOMS_CLEARED,
        CustomsStatusEnum.HELD: MilestoneTypeEnum.CUSTOMS_HOLD,
    }.get(change.to_status)
    if mtype is None:
        return

    office = change.customs_office.value.replace("_", " ").title() if change.customs_office else "customs"
    items = db.scalars(
        select(ShipItem).where(ShipItem.ship_id == change.ship_id, ShipItem.deleted.is_(False))
    ).all()
    for item in items:
        record_item_milestone(
            db, item, mtype, MilestoneSourceEnum.SYSTEM,
            occurred_at=change.occurred_at, note=f"{office}: {change.note or change.to_status.value}"[:500],
            created_by=change.actor_user_id, use_truck_position=False,
        )


def _register_customs_listener() -> None:
    from src.services.customs_service import register_customs_status_listener
    register_customs_status_listener(record_customs_milestone)


_register_customs_listener()
