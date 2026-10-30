"""Latest-milestone lookup used by the Telegram bot's /track command."""
from __future__ import annotations

from typing import Any, Dict, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.domain.enums.tracking import MilestoneTypeEnum
from src.models.tracking import Geofence, ShipItemEta, ShipmentMilestone

_LABELS = {
    MilestoneTypeEnum.ENTERED: "Arrived at {place}",
    MilestoneTypeEnum.EXITED: "Left {place}",
    MilestoneTypeEnum.PICKED_UP: "Container picked up",
    MilestoneTypeEnum.DELIVERED: "Delivered",
    MilestoneTypeEnum.CUSTOMS_CLEARED: "Customs cleared",
    MilestoneTypeEnum.CUSTOMS_HOLD: "Held at customs",
    MilestoneTypeEnum.GATE_OUT: "Gate-out from port",
    MilestoneTypeEnum.MANUAL: "Update",
}


def get_latest_milestone(db: Session, ship_id: int) -> Optional[Dict[str, Any]]:
    """Latest milestone across the ship's items plus the latest ETA; None if there are none."""
    try:
        row = db.execute(
            select(ShipmentMilestone, Geofence.name)
            .outerjoin(Geofence, Geofence.id == ShipmentMilestone.geofence_id)
            .where(ShipmentMilestone.ship_id == ship_id, ShipmentMilestone.deleted.is_(False))
            .order_by(ShipmentMilestone.occurred_at.desc())
            .limit(1)
        ).first()
        eta = db.scalar(
            select(func.max(ShipItemEta.eta)).where(
                ShipItemEta.ship_id == ship_id, ShipItemEta.deleted.is_(False)
            )
        )
    except Exception:
        # e.g. tables not migrated yet; leave the session usable for the caller
        db.rollback()
        return None

    if not row:
        return None if eta is None else {"milestone": None, "occurred_at": None, "eta": eta}

    milestone, place = row
    label = _LABELS.get(milestone.type, "Update").format(place=place or "checkpoint")
    return {"milestone": label, "occurred_at": milestone.occurred_at, "eta": eta}
