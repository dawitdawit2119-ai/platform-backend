"""
Explicit, tenant-safe access checks for a ship, used by the customs / demurrage / vault endpoints.

Never rely on "user-aware" repositories for scoping: every check here compares the caller's
organization from the JWT against the ship's owner, the active clearing agent, or the ship items'
transporter.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, List, Optional

from fastapi import Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.core.db.session import get_db
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import get_current_user
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.user import UserTypeEnum
from src.models.compliance import ShipClearingAgent
from src.models.models import Ship, ShipItem

STAFF_ROLES = (UserTypeEnum.CUSTOMER_SUPPORT.value, UserTypeEnum.ADMIN.value)

# A transporter is "assigned" to a ship once the shipper accepted its ship item
TRANSPORTER_ASSIGNED_ITEM_STATUSES = (
    ShipItemStatusEnum.ACCEPTED_BY_SHIPPER,
    ShipItemStatusEnum.STARTED,
    ShipItemStatusEnum.PICKED_UP,
    ShipItemStatusEnum.DELIVERED,
)

ACCESS_SHIPPER = "shipper"
ACCESS_STAFF = "staff"
ACCESS_CLEARING_AGENT = "clearing_agent"
ACCESS_TRANSPORTER = "transporter"


@dataclass
class Caller:
    user_id: int
    role: str
    organization_id: Optional[int]

    @property
    def is_staff(self) -> bool:
        return self.role in STAFF_ROLES


@dataclass
class ShipAccess:
    ship: Ship
    kind: str
    caller: Caller
    # Only for transporters: ship items on this ship that belong to them
    transporter_ship_item_ids: List[int] = field(default_factory=list)


def get_caller(current_user: dict = Depends(get_current_user)) -> Caller:
    return Caller(
        user_id=int(current_user.get("sub")),
        role=current_user.get("role"),
        organization_id=current_user.get("organization_id"),
    )


def get_audited_db(db: Session = Depends(get_db), caller: Caller = Depends(get_caller)) -> Session:
    """DB session stamped with the caller for the audit log listeners (same as BaseRepository does)."""
    db.info["current_user_id"] = caller.user_id
    db.info["organization_id"] = caller.organization_id
    return db


def _not_found() -> CustomHTTPException:
    # 404 for "not yours" as well, so other tenants' ship ids are not revealed
    return CustomHTTPException(status.HTTP_404_NOT_FOUND, "Ship not found", code="SHIP_NOT_FOUND")


def get_ship_or_404(db: Session, ship_id: int) -> Ship:
    ship = db.scalars(select(Ship).where(Ship.id == ship_id, Ship.deleted.is_(False))).first()
    if not ship:
        raise _not_found()
    return ship


def get_active_clearing_agent(db: Session, ship_id: int) -> Optional[ShipClearingAgent]:
    return db.scalars(
        select(ShipClearingAgent).where(
            ShipClearingAgent.ship_id == ship_id,
            ShipClearingAgent.active.is_(True),
            ShipClearingAgent.deleted.is_(False),
        )
    ).first()


def get_active_clearing_agent_org_id(db: Session, ship_id: int) -> Optional[int]:
    link = get_active_clearing_agent(db, ship_id)
    return link.clearing_agent_id if link else None


def transporter_ship_item_ids(db: Session, ship_id: int, transporter_org_id: int) -> List[int]:
    return list(
        db.scalars(
            select(ShipItem.id).where(
                ShipItem.ship_id == ship_id,
                ShipItem.transporter_id == transporter_org_id,
                ShipItem.deleted.is_(False),
                ShipItem.status.in_(TRANSPORTER_ASSIGNED_ITEM_STATUSES),
            )
        ).all()
    )


def is_ship_owner(ship: Ship, organization_id: Optional[int]) -> bool:
    return organization_id is not None and (
        ship.organization_id == organization_id or ship.shipper_id == organization_id
    )


def authorize_ship(
    db: Session,
    caller: Caller,
    ship_id: int,
    allow: Iterable[str] = (ACCESS_SHIPPER, ACCESS_STAFF, ACCESS_CLEARING_AGENT, ACCESS_TRANSPORTER),
) -> ShipAccess:
    """Resolve how the caller may access the ship, or raise 404."""
    allow = set(allow)
    ship = get_ship_or_404(db, ship_id)

    if caller.is_staff:
        if ACCESS_STAFF in allow:
            return ShipAccess(ship=ship, kind=ACCESS_STAFF, caller=caller)
        raise _not_found()

    if caller.organization_id is None:
        raise _not_found()

    if caller.role == UserTypeEnum.SHIPPER.value:
        if ACCESS_SHIPPER in allow and is_ship_owner(ship, caller.organization_id):
            return ShipAccess(ship=ship, kind=ACCESS_SHIPPER, caller=caller)
        raise _not_found()

    if caller.role == UserTypeEnum.CLEARING_AGENT.value:
        if ACCESS_CLEARING_AGENT in allow and get_active_clearing_agent_org_id(db, ship_id) == caller.organization_id:
            return ShipAccess(ship=ship, kind=ACCESS_CLEARING_AGENT, caller=caller)
        raise _not_found()

    if caller.role == UserTypeEnum.TRANSPORTER.value:
        if ACCESS_TRANSPORTER in allow:
            item_ids = transporter_ship_item_ids(db, ship_id, caller.organization_id)
            if item_ids:
                return ShipAccess(ship=ship, kind=ACCESS_TRANSPORTER, caller=caller, transporter_ship_item_ids=item_ids)
        raise _not_found()

    raise _not_found()
