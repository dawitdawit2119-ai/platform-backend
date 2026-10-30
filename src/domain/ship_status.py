"""
Single source of truth for ship / ship item status rules.

Ship status after acceptance is derived from its ship items, so every place that
changes a ship item calls `sync_ship_status` instead of setting the ship status by hand.
"""
from __future__ import annotations

from typing import Iterable, Optional

from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.ship_item import ShipItemStatusEnum


# Statuses in which the ship has been accepted and is being executed
ACTIVE_SHIP_STATUSES = [
    ShipStatusEnum.ACCEPTED_BY_SHIPPER,
    ShipStatusEnum.ALLOCATED,
    ShipStatusEnum.READY_FOR_PICKUP,
    ShipStatusEnum.IN_TRANSIT,
]

# Ship statuses where trucks may be on the road and tracking is meaningful
TRACKABLE_SHIP_STATUSES = ACTIVE_SHIP_STATUSES

# Ship item statuses reached after the commission is paid
PAID_ITEM_STATUSES = [
    ShipItemStatusEnum.STARTED,
    ShipItemStatusEnum.PICKED_UP,
    ShipItemStatusEnum.DELIVERED,
]


def derive_ship_status(items: Iterable) -> Optional[ShipStatusEnum]:
    """
    Derive the ship status from its (accepted) ship items.
    Returns None when there are no items to derive from.

    - all items delivered                          -> COMPLETED
    - any item picked up or delivered              -> IN_TRANSIT
    - all items paid and have truck + driver       -> READY_FOR_PICKUP
    - all items paid                               -> ALLOCATED
    - otherwise                                    -> ACCEPTED_BY_SHIPPER
    """
    items = [i for i in items if not getattr(i, "deleted", False)]
    if not items:
        return None

    statuses = [i.status for i in items]

    if all(s == ShipItemStatusEnum.DELIVERED for s in statuses):
        return ShipStatusEnum.COMPLETED
    if any(s in (ShipItemStatusEnum.PICKED_UP, ShipItemStatusEnum.DELIVERED) for s in statuses):
        return ShipStatusEnum.IN_TRANSIT
    if all(s in PAID_ITEM_STATUSES for s in statuses):
        if all(i.truck_id and i.driver_id for i in items):
            return ShipStatusEnum.READY_FOR_PICKUP
        return ShipStatusEnum.ALLOCATED
    return ShipStatusEnum.ACCEPTED_BY_SHIPPER


def sync_ship_status(ship_id: int, ship_repo, ship_item_repo) -> tuple[ShipStatusEnum, ShipStatusEnum]:
    """
    Recompute and persist the ship status from its items.
    Only acts on ships that are already accepted; earlier stages are driven by explicit actions.
    Returns (old_status, new_status).
    """
    ship = ship_repo.get(ship_id)
    old_status = ship.status
    if old_status not in ACTIVE_SHIP_STATUSES:
        return old_status, old_status

    new_status = derive_ship_status(ship_item_repo.get_by_ship_id(ship_id))
    if new_status and new_status != old_status:
        ship_repo.update(ship_id, {"status": new_status})
        return old_status, new_status
    return old_status, old_status
