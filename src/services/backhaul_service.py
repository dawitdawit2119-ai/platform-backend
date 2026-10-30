"""
Backhaul matching: find return loads for a transporter's trucks.

Trucks "finishing" at a place = the transporter's ship items that are PICKED_UP (on the way, free
around ship.delivery_date) or DELIVERED in the last N days (free now), grouped by ship.destination.
Open shipments (CREATED / PRICE_REQUESTED) whose origin is that place (or the same area, e.g. Djibouti
and Djibouti Port) are listed with a simple additive score and the reasons behind it.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from src.core.settings.pricing_settings import pricing_settings
from src.domain.enums.container import ContainerSizeEnum
from src.domain.enums.location import LocationEnum
from src.domain.enums.price_quote import PriceQuoteStatusEnum
from src.domain.enums.pricing import LoadOfferStatusEnum
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.models.models import PriceQuote, Ship, ShipItem, Truck
from src.models.pricing import LoadOffer
from src.repositories.load_offer_repository import LoadOfferRepository

# Places close enough that a truck free in one can pick up in the other
LOCATION_AREAS: Dict[LocationEnum, str] = {
    LocationEnum.DJIBOUTI: "djibouti",
    LocationEnum.DJIBOUTI_PORT: "djibouti",
    LocationEnum.ADDIS_ABABA: "addis",
    LocationEnum.DUKEM: "addis",
    LocationEnum.BISHOFTU: "addis",
    LocationEnum.DEBRE_ZEIT: "addis",
    LocationEnum.ADAMA: "adama",
    LocationEnum.HAWASSA: "south",
    LocationEnum.SHASHEMENE: "south",
}

OPEN_SHIP_STATUSES = [ShipStatusEnum.CREATED, ShipStatusEnum.PRICE_REQUESTED]


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _area(loc: LocationEnum) -> str:
    return LOCATION_AREAS.get(loc, loc.name)


def trucks_finishing_by_destination(db: Session, transporter_id: int) -> Dict[LocationEnum, Dict[str, Any]]:
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=pricing_settings.backhaul_recent_days)
    stmt = (
        select(ShipItem, Ship.destination, Ship.delivery_date)
        .join(Ship, Ship.id == ShipItem.ship_id)
        .where(
            ShipItem.transporter_id == transporter_id,
            ShipItem.deleted.is_(False),
            or_(
                ShipItem.status == ShipItemStatusEnum.PICKED_UP,
                (ShipItem.status == ShipItemStatusEnum.DELIVERED) & (ShipItem.updated_at >= since),
            ),
        )
        .options(selectinload(ShipItem.truck))
    )
    result: Dict[LocationEnum, Dict[str, Any]] = {}
    for item, destination, delivery_date in db.execute(stmt).all():
        if item.status == ShipItemStatusEnum.DELIVERED:
            # Truck already re-assigned to another trip -> not free for a backhaul
            if item.truck is not None and item.truck.assigend:
                continue
            free_from = now
        else:
            free_from = max(_aware(delivery_date) or now, now)
        entry = result.setdefault(destination, {"trucks": set(), "items": 0, "free_from": free_from})
        entry["items"] += 1
        if item.truck_id:
            entry["trucks"].add(item.truck_id)
        entry["free_from"] = min(entry["free_from"], free_from)
    return result


def find_backhaul_loads(db: Session, transporter_id: int) -> Dict[str, Any]:
    finishing = trucks_finishing_by_destination(db, transporter_id)
    if not finishing:
        return {"positions": [], "matches": []}

    areas: Dict[str, List[LocationEnum]] = defaultdict(list)
    for loc in LocationEnum:
        areas[_area(loc)].append(loc)
    origins = sorted({o for dest in finishing for o in areas[_area(dest)]}, key=lambda l: l.name)

    now = datetime.now(timezone.utc)
    ships = db.scalars(
        select(Ship)
        .where(
            Ship.deleted.is_(False),
            Ship.status.in_(OPEN_SHIP_STATUSES),
            Ship.origin.in_(origins),
            Ship.pickup_date >= now - timedelta(days=1),
        )
        .options(selectinload(Ship.containers))
        .order_by(Ship.pickup_date)
        .limit(500)
    ).all()

    quoted_routes = {
        (o, d)
        for o, d in db.execute(
            select(PriceQuote.origin, PriceQuote.destination).where(
                PriceQuote.organization_id == transporter_id,
                PriceQuote.deleted.is_(False),
                PriceQuote.status == PriceQuoteStatusEnum.ACTIVE,
                or_(PriceQuote.valid_to.is_(None), PriceQuote.valid_to >= now),
            )
        ).all()
    }
    ship_ids = [s.id for s in ships]
    my_open_offers: Dict[int, int] = {}
    if ship_ids:
        for offer_id, ship_id in db.execute(
            select(LoadOffer.id, LoadOffer.ship_id).where(
                LoadOffer.ship_id.in_(ship_ids),
                LoadOffer.transporter_id == transporter_id,
                LoadOffer.status == LoadOfferStatusEnum.OFFERED,
            )
        ).all():
            my_open_offers[ship_id] = offer_id

    offer_repo = LoadOfferRepository(db=db, organization_id=None, tenant_enabled=False)
    matches = []
    for ship in ships:
        taken = offer_repo.container_ids_in_ship_items(ship.id) if ship.status == ShipStatusEnum.PRICE_REQUESTED else set()
        containers = [c for c in ship.containers if not c.deleted and c.id not in taken]
        if not containers:
            continue

        # Best truck position for this pickup: exact place first, then same area
        best = None
        for dest, info in finishing.items():
            if dest == ship.origin:
                kind = "exact"
            elif _area(dest) == _area(ship.origin):
                kind = "area"
            else:
                continue
            if best is None or (kind == "exact" and best[1] != "exact"):
                best = (dest, kind, info)
        if best is None:
            continue
        dest, kind, info = best

        score, reasons = 0.0, []
        if kind == "exact":
            score += 3
            reasons.append(f"Your trucks finish in {dest.value}, where this load starts")
        else:
            score += 2
            reasons.append(f"Your trucks finish in {dest.value}, near {ship.origin.value}")

        pickup = _aware(ship.pickup_date)
        free_from = info["free_from"]
        if pickup is not None:
            if pickup < free_from - timedelta(hours=12):
                score -= 1
                reasons.append("Pickup is before your truck is expected to be free")
            elif pickup <= free_from + timedelta(days=3):
                score += 1
                reasons.append("Pickup is within 3 days of your truck becoming free")

        if ship.status == ShipStatusEnum.PRICE_REQUESTED:
            score += 1
            reasons.append("Shipper has requested a price (ready to book)")
        if (ship.origin, ship.destination) in quoted_routes:
            score += 1
            reasons.append("You have an active price quote on this route")
        has_returning = any(c.is_returning for c in containers)
        if has_returning:
            reasons.append("Includes containers that must be returned")
        if ship.id in my_open_offers:
            score += 2
            reasons.append("You already have an open offer for this load")

        matches.append({
            "ship_id": ship.id,
            "origin": ship.origin,
            "destination": ship.destination,
            "pickup_date": ship.pickup_date,
            "delivery_date": ship.delivery_date,
            "status": ship.status,
            "container_count": len(containers),
            "twenty_feet_count": sum(1 for c in containers if c.container_size == ContainerSizeEnum.TWENTY_FEET),
            "forty_feet_count": sum(1 for c in containers if c.container_size == ContainerSizeEnum.FORTY_FEET),
            "total_weight_kg": float(sum(float(c.gross_weight or 0) for c in containers)),
            "has_returning_containers": has_returning,
            "truck_position": dest,
            "trucks_available": max(len(info["trucks"]), info["items"]),
            "truck_free_from": free_from,
            "open_offer_id": my_open_offers.get(ship.id),
            "score": score,
            "reasons": reasons,
        })

    matches.sort(key=lambda m: (-m["score"], _aware(m["pickup_date"]) or now))
    positions = [
        {
            "location": dest,
            "trucks": max(len(info["trucks"]), info["items"]),
            "free_from": info["free_from"],
        }
        for dest, info in finishing.items()
    ]
    return {"positions": positions, "matches": matches[: pricing_settings.backhaul_max_results]}
