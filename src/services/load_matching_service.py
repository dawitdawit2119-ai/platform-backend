"""
Automatic matching with push offers.

Flow
1. CS (or a hook after price request) calls `auto_offer_for_ship`. Containers not yet in a ship item
   or in an open offer are planned into truck loads. Each load gets its own offer group: the top N
   ranked transporters receive an offer for that load with a deadline.
2. A transporter accepts (`accept_offer`): in one transaction the ship row and every offer of the group
   are locked (SELECT ... FOR UPDATE), a ShipItem is created exactly like ship_item.create_ship_item,
   and the other offers of the group are cancelled. First to accept wins.
3. Declines and expiries cascade to the next-ranked transporters (round 2, 3 ...) when enabled.
4. When `all_containers_covered(db, ship_id)` is True, the ship can be price-confirmed.

Functions return SQS notification message bodies; callers publish them only after the commit.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.core.app_logging import logger
from src.core.db.unit_of_work import unit_of_work
from src.core.exceptions import CustomHTTPException
from src.core.location_utils import get_location_coordinates
from src.core.settings.pricing_settings import pricing_settings
from src.domain.enums.pricing import LoadOfferPriceSourceEnum, LoadOfferStatusEnum
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.models.models import Container, Organization, Ship, ShipItem
from src.models.pricing import ContractRate, LoadOffer
from src.repositories.load_offer_repository import LoadOfferRepository
from src.repositories.price_quote_repository import PriceQuoteRepository
from src.repositories.ship_item_repository import ShipItemRepository
from src.services.notifications import NotificationEvent, build_notification_message
from src.services.pricing_rules import apply_fuel_surcharge, apply_returning_fee, get_returning_fee, money
from src.services.pricing_service import (
    PlannedLoad,
    cheapest_matching_quote,
    container_spec_from_model,
    contract_price_for_load,
    find_contract_rate,
    plan_loads,
)
from src.validation.ship_item import validate_container_selection

OFFERABLE_SHIP_STATUSES = [ShipStatusEnum.PRICE_REQUESTED]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _repos(db: Session) -> Tuple[LoadOfferRepository, ShipItemRepository, PriceQuoteRepository]:
    return (
        LoadOfferRepository(db=db, organization_id=None, tenant_enabled=False),
        ShipItemRepository(db=db, organization_id=None, tenant_enabled=False),
        PriceQuoteRepository(db=db, organization_id=None, tenant_enabled=False),
    )


# ---------------------------------------------------------------------------
# Coverage helpers (for the price-confirm hook)
# ---------------------------------------------------------------------------

def all_containers_covered(db: Session, ship_id: int) -> bool:
    """True when every active container of the ship is in a (non-deleted) ship item."""
    repo = LoadOfferRepository(db=db, organization_id=None, tenant_enabled=False)
    active = repo.active_container_ids(ship_id)
    if not active:
        return False
    return active <= repo.container_ids_in_ship_items(ship_id)


def cancel_open_offers_for_ship(db: Session, ship_id: int, commit: bool = True) -> List[int]:
    """
    Cancel every still-open offer of a ship (ship deleted, price confirmed, shipper accepted ...).
    Inside another unit_of_work pass commit=False so the outer block owns the commit.
    """
    repo = LoadOfferRepository(db=db, organization_id=None, tenant_enabled=False)
    repo._in_transaction = not commit
    ids = repo.cancel_open_for_ship(ship_id)
    if ids:
        logger.info(f"load offers cancelled for ship {ship_id}: {ids}")
    return ids


# ---------------------------------------------------------------------------
# Ranking
# ---------------------------------------------------------------------------

@dataclass
class RankingContext:
    ship: Ship
    quote_groups: List[Any] = field(default_factory=list)          # OrganizationPriceQuotesSchema
    proximity: Dict[int, Dict[str, float]] = field(default_factory=dict)
    on_time: Dict[int, Dict[str, int]] = field(default_factory=dict)
    org_names: Dict[int, Optional[str]] = field(default_factory=dict)


@dataclass
class Candidate:
    transporter_id: int
    transporter_name: Optional[str]
    offered_price: Decimal
    price_source: LoadOfferPriceSourceEnum
    contract_rate_id: Optional[int]
    score: float = 0.0
    details: Dict[str, Any] = field(default_factory=dict)


def build_ranking_context(db: Session, ship: Ship, loads: List[PlannedLoad]) -> RankingContext:
    _, _, quote_repo = _repos(db)
    offer_repo = LoadOfferRepository(db=db, organization_id=None, tenant_enabled=False)
    ctx = RankingContext(ship=ship)

    weights = sorted({l.weight for l in loads if l.weight is not None})
    if weights:
        ctx.quote_groups = quote_repo.find_price_quotes_grouped_by_organization(
            origin=ship.origin,
            destination=ship.destination,
            gross_weights=weights,
            container_size=None,
        )
    org_ids = [g.organization.id for g in ctx.quote_groups]
    ctx.org_names = {g.organization.id: g.organization.name for g in ctx.quote_groups}

    # Contract transporters may have no quote on the route
    for size in {l.container_size for l in loads}:
        contract = find_contract_rate(db, ship.shipper_id, ship.origin, ship.destination, size)
        if contract is not None and contract.transporter_id and contract.transporter_id not in org_ids:
            org_ids.append(contract.transporter_id)
    missing = [i for i in org_ids if i not in ctx.org_names]
    if missing:
        for org in db.scalars(select(Organization).where(Organization.id.in_(missing))).all():
            ctx.org_names[org.id] = org.name

    if org_ids:
        try:
            lat, lng = get_location_coordinates(ship.origin.name)
            with db.begin_nested():  # a PostGIS error must not poison the outer transaction
                ctx.proximity = quote_repo.get_proximity_and_availability(
                    organization_ids=org_ids, pickup_lat=lat, pickup_lng=lng
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"auto-offer: proximity lookup failed for ship {ship.id}: {exc}")
            ctx.proximity = {}
        since = _now() - timedelta(days=pricing_settings.on_time_history_days)
        ctx.on_time = offer_repo.on_time_stats(org_ids, since)
    return ctx


def rank_candidates(
    db: Session,
    ctx: RankingContext,
    load: PlannedLoad,
    exclude_ids: Set[int],
    round_no: int,
) -> List[Candidate]:
    """
    Explainable score in [0, 1+]:
      price        cheapest offered price / this price
      proximity    1 / (1 + nearest free truck km / 100)      (0 without GPS data)
      on_time      (on_time + 1) / (delivered + 2)             (0.5 with no history)
      availability 1 if the transporter has a free active truck, else 0
    An active contract rate for the shipper wins: its price is used, and a contract-specific
    transporter is offered alone in round 1.
    """
    ship = ctx.ship
    contract: Optional[ContractRate] = find_contract_rate(
        db, ship.shipper_id, ship.origin, ship.destination, load.container_size
    )
    candidates: List[Candidate] = []

    if contract is not None and contract.transporter_id and round_no == 1:
        if contract.transporter_id not in exclude_ids:
            candidates.append(Candidate(
                transporter_id=contract.transporter_id,
                transporter_name=ctx.org_names.get(contract.transporter_id),
                offered_price=contract_price_for_load(contract, load),
                price_source=LoadOfferPriceSourceEnum.CONTRACT,
                contract_rate_id=contract.id,
            ))
    else:
        for group in ctx.quote_groups:
            org_id = group.organization.id
            if org_id in exclude_ids:
                continue
            quote = cheapest_matching_quote(group.price_quotes, load)
            if quote is None:
                continue
            if contract is not None:
                # Open contract, or a transporter-specific one already tried in round 1:
                # market transporters are offered the load at the contract price.
                price, source, contract_id = contract_price_for_load(contract, load), LoadOfferPriceSourceEnum.CONTRACT, contract.id
            else:
                price, source, contract_id = apply_fuel_surcharge(quote.amount), LoadOfferPriceSourceEnum.QUOTE, None
            c = Candidate(
                transporter_id=org_id,
                transporter_name=group.organization.name,
                offered_price=price,
                price_source=source,
                contract_rate_id=contract_id,
            )
            c.details["quote_id"] = quote.id
            c.details["quote_amount"] = str(quote.amount)
            candidates.append(c)

    if not candidates:
        return []

    # For scoring, compare the transporters' own prices (quotes), not the uniform contract price
    def comparable_price(c: Candidate) -> Decimal:
        return Decimal(c.details.get("quote_amount", c.offered_price))

    cheapest = min(comparable_price(c) for c in candidates)
    kept: List[Candidate] = []
    for c in candidates:
        prox = ctx.proximity.get(c.transporter_id) or {}
        trucks = int(prox.get("available_trucks", 0) or 0)
        if pricing_settings.offer_require_available_truck and trucks <= 0 and c.price_source != LoadOfferPriceSourceEnum.CONTRACT:
            continue
        distance = prox.get("nearest_distance")
        hist = ctx.on_time.get(c.transporter_id) or {"delivered": 0, "on_time": 0}

        price_score = float(cheapest / comparable_price(c)) if comparable_price(c) > 0 else 0.0
        proximity_score = 1.0 / (1.0 + float(distance) / 100.0) if distance is not None else 0.0
        on_time_score = (hist["on_time"] + 1) / (hist["delivered"] + 2)
        availability_score = 1.0 if trucks > 0 else 0.0

        c.score = round(
            pricing_settings.rank_weight_price * price_score
            + pricing_settings.rank_weight_proximity * proximity_score
            + pricing_settings.rank_weight_on_time * on_time_score
            + pricing_settings.rank_weight_availability * availability_score,
            4,
        )
        c.details.update({
            "price_score": round(price_score, 4),
            "proximity_score": round(proximity_score, 4),
            "on_time_score": round(on_time_score, 4),
            "availability_score": availability_score,
            "nearest_truck_km": round(float(distance), 1) if distance is not None else None,
            "available_trucks": trucks,
            "delivered_items": hist["delivered"],
            "on_time_items": hist["on_time"],
            "price_source": c.price_source.value,
        })
        kept.append(c)

    kept.sort(key=lambda c: (-c.score, c.offered_price, c.transporter_id))
    return kept


# ---------------------------------------------------------------------------
# Offer creation
# ---------------------------------------------------------------------------

def _offer_message(offer: LoadOffer, ship: Ship, containers: List[Container]) -> Dict[str, Any]:
    return build_notification_message(
        NotificationEvent.LOAD_OFFERED,
        [{"organization_id": offer.transporter_id}],
        {
            "offer_id": offer.id,
            "ship_id": ship.id,
            "origin": ship.origin.value,
            "destination": ship.destination.value,
            "pickup_date": ship.pickup_date.strftime("%Y-%m-%d") if ship.pickup_date else None,
            "delivery_date": ship.delivery_date.strftime("%Y-%m-%d") if ship.delivery_date else None,
            "container_count": len(containers),
            "container_size": containers[0].container_size.value if containers else None,
            "is_returning": any(c.is_returning for c in containers),
            "offered_price": str(offer.offered_price),
            "returning_price": str(offer.returning_price) if offer.returning_price is not None else None,
            "currency": offer.currency,
            "expires_at": _aware(offer.expires_at).isoformat(),
        },
    )


def _create_round(
    db: Session,
    offer_repo: LoadOfferRepository,
    ctx: RankingContext,
    load: PlannedLoad,
    containers: List[Container],
    group_key: str,
    round_no: int,
    exclude_ids: Set[int],
    rank_offset: int,
    top_n: int,
    ttl_minutes: int,
    created_by_user_id: Optional[int],
) -> Tuple[List[LoadOffer], List[Dict[str, Any]]]:
    candidates = rank_candidates(db, ctx, load, exclude_ids, round_no)[:top_n]
    expires_at = _now() + timedelta(minutes=ttl_minutes)
    returning = money(get_returning_fee()) if load.is_returning else None

    offers, messages = [], []
    for i, c in enumerate(candidates, start=1):
        offer = offer_repo.create({
            "ship_id": ctx.ship.id,
            "transporter_id": c.transporter_id,
            "group_key": group_key,
            "round": round_no,
            "rank": rank_offset + i,
            "score": Decimal(str(c.score)),
            "offered_price": money(c.offered_price),
            "returning_price": returning,
            "currency": pricing_settings.currency,
            "price_source": c.price_source,
            "contract_rate_id": c.contract_rate_id,
            "status": LoadOfferStatusEnum.OFFERED,
            "expires_at": expires_at,
            "created_by_user_id": created_by_user_id,
            "ranking_details": c.details,
            "containers": list(containers),
        })
        offers.append(offer)
        messages.append(_offer_message(offer, ctx.ship, containers))
    return offers, messages


def auto_offer_for_ship(
    db: Session,
    ship_id: int,
    top_n: Optional[int] = None,
    ttl_minutes: Optional[int] = None,
    created_by_user_id: Optional[int] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """
    Offer every not-yet-covered container of the ship to the top-N transporters, one offer group per truck load.
    Returns (summary, notification messages). Commits once.
    """
    top_n = top_n or pricing_settings.auto_offer_top_n
    ttl_minutes = ttl_minutes or pricing_settings.offer_ttl_minutes
    offer_repo, ship_item_repo, _ = _repos(db)

    with unit_of_work(offer_repo, ship_item_repo):
        ship = offer_repo.lock_ship(ship_id)
        if ship is None:
            raise CustomHTTPException(status.HTTP_404_NOT_FOUND, f"Ship {ship_id} not found", code="SHIP_NOT_FOUND")
        if ship.status not in OFFERABLE_SHIP_STATUSES:
            raise CustomHTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Cannot auto-offer ship {ship_id} with status {ship.status.value}; the shipper must request a price first",
                code="INVALID_SHIP_STATUS",
            )

        taken = offer_repo.container_ids_in_ship_items(ship_id) | offer_repo.container_ids_in_open_offers(ship_id)
        containers = [c for c in ship.containers if not c.deleted and c.id not in taken]
        if not containers:
            raise CustomHTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Every container of this ship is already priced or has an open offer",
                code="NOTHING_TO_OFFER",
            )

        by_id = {c.id: c for c in containers}
        loads = plan_loads([container_spec_from_model(c) for c in containers])
        ctx = build_ranking_context(db, ship, loads)

        groups, unmatched, messages = [], [], []
        for load in loads:
            load_containers = [by_id[i] for i in load.container_ids]
            group_key = str(uuid.uuid4())
            offers, msgs = _create_round(
                db, offer_repo, ctx, load, load_containers, group_key,
                round_no=1, exclude_ids=set(), rank_offset=0,
                top_n=top_n, ttl_minutes=ttl_minutes, created_by_user_id=created_by_user_id,
            )
            if not offers:
                unmatched.append({"container_ids": load.container_ids, "reason": "No transporter has a matching active quote"})
                continue
            messages.extend(msgs)
            groups.append({
                "group_key": group_key,
                "container_ids": load.container_ids,
                "offers": [
                    {
                        "offer_id": o.id,
                        "transporter_id": o.transporter_id,
                        "transporter_name": ctx.org_names.get(o.transporter_id),
                        "rank": o.rank,
                        "score": o.score,
                        "offered_price": o.offered_price,
                        "returning_price": o.returning_price,
                        "price_source": o.price_source,
                        "expires_at": o.expires_at,
                    }
                    for o in offers
                ],
            })

    summary = {
        "ship_id": ship_id,
        "offer_groups": groups,
        "offers_created": sum(len(g["offers"]) for g in groups),
        "unmatched_loads": unmatched,
    }
    logger.info(
        f"auto-offer ship {ship_id}: {summary['offers_created']} offers in {len(groups)} groups, "
        f"{len(unmatched)} unmatched loads"
    )
    return summary, messages


# ---------------------------------------------------------------------------
# Cascade (decline / expiry)
# ---------------------------------------------------------------------------

def _cascade_group(
    db: Session,
    offer_repo: LoadOfferRepository,
    ship: Ship,
    group: List[LoadOffer],
) -> Tuple[List[LoadOffer], List[Dict[str, Any]]]:
    """Offer the group's load to the next-ranked transporters. Caller holds the ship + group locks."""
    if not group or not pricing_settings.offer_auto_cascade:
        return [], []
    if any(o.status in (LoadOfferStatusEnum.OFFERED, LoadOfferStatusEnum.ACCEPTED) for o in group):
        return [], []
    if ship.status not in OFFERABLE_SHIP_STATUSES:
        return [], []
    current_round = max(o.round for o in group)
    if current_round >= pricing_settings.offer_max_rounds:
        logger.info(f"load offer group {group[0].group_key} (ship {ship.id}) exhausted after {current_round} rounds; needs CS")
        return [], []

    containers = [c for c in group[0].containers if not c.deleted and c.ship_id == ship.id]
    if not containers:
        return [], []
    taken = offer_repo.container_ids_in_ship_items(ship.id) | offer_repo.container_ids_in_open_offers(ship.id)
    if any(c.id in taken for c in containers):
        return [], []

    loads = plan_loads([container_spec_from_model(c) for c in containers])
    if len(loads) != 1:  # settings changed in between; keep the original grouping
        loads = [PlannedLoad(container_size=containers[0].container_size,
                             containers=[container_spec_from_model(c) for c in containers])]
    load = loads[0]
    ctx = build_ranking_context(db, ship, [load])
    offers, messages = _create_round(
        db, offer_repo, ctx, load, containers, group[0].group_key,
        round_no=current_round + 1,
        exclude_ids={o.transporter_id for o in group},
        rank_offset=max(o.rank for o in group),
        top_n=pricing_settings.auto_offer_top_n,
        ttl_minutes=pricing_settings.offer_ttl_minutes,
        created_by_user_id=None,
    )
    if not offers:
        logger.info(f"load offer group {group[0].group_key} (ship {ship.id}): no more transporters to offer; needs CS")
    return offers, messages


def cascade_groups(db: Session, group_keys: List[Tuple[str, int]]) -> List[Dict[str, Any]]:
    """Cascade each (group_key, ship_id) in its own transaction. Used by the expiry job."""
    messages: List[Dict[str, Any]] = []
    for group_key, ship_id in group_keys:
        offer_repo, ship_item_repo, _ = _repos(db)
        try:
            with unit_of_work(offer_repo, ship_item_repo):
                ship = offer_repo.lock_ship(ship_id)
                if ship is None:
                    continue
                group = offer_repo.lock_group(group_key)
                _, msgs = _cascade_group(db, offer_repo, ship, group)
                messages.extend(msgs)
        except Exception as exc:  # noqa: BLE001 - one bad group must not stop the job
            logger.error(f"load offer cascade failed for group {group_key} (ship {ship_id}): {exc}")
    return messages


# ---------------------------------------------------------------------------
# Transporter responses
# ---------------------------------------------------------------------------

def _locked_offer_and_group(offer_repo: LoadOfferRepository, offer_id: int, transporter_id: int):
    head = offer_repo.db.scalars(
        select(LoadOffer).where(LoadOffer.id == offer_id, LoadOffer.deleted.is_(False))
    ).one_or_none()
    if head is None or head.transporter_id != transporter_id:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Offer not found", code="OFFER_NOT_FOUND")
    # Lock order everywhere: ship row, then the group's offers by id
    ship = offer_repo.lock_ship(head.ship_id)
    group = offer_repo.lock_group(head.group_key)
    offer = next(o for o in group if o.id == offer_id)
    return ship, group, offer


def _ensure_open(offer: LoadOffer, now: datetime) -> None:
    if offer.status != LoadOfferStatusEnum.OFFERED:
        raise CustomHTTPException(
            status.HTTP_409_CONFLICT,
            f"This offer is no longer open (status: {offer.status.value})",
            code="OFFER_NOT_OPEN",
        )
    if _aware(offer.expires_at) < now:
        raise CustomHTTPException(status.HTTP_409_CONFLICT, "This offer has expired", code="OFFER_EXPIRED")


def accept_offer(db: Session, offer_id: int, transporter_id: int) -> Dict[str, Any]:
    """
    First to accept wins. One transaction: lock ship + group, create the ShipItem
    (status CREATED, organization_id = ship owner, containers linked, returning fee),
    accept this offer, cancel the rest of the group and any overlapping open offers.
    """
    offer_repo, ship_item_repo, _ = _repos(db)
    now = _now()
    lost_race = False

    with unit_of_work(offer_repo, ship_item_repo):
        ship, group, offer = _locked_offer_and_group(offer_repo, offer_id, transporter_id)
        _ensure_open(offer, now)
        if ship is None or ship.status not in OFFERABLE_SHIP_STATUSES:
            raise CustomHTTPException(
                status.HTTP_409_CONFLICT,
                "This shipment is no longer open for offers",
                code="SHIP_NOT_OPEN",
            )

        containers = [c for c in offer.containers if not c.deleted and c.ship_id == ship.id]
        container_ids = [c.id for c in containers]
        already_assigned = (
            len(containers) != len(offer.containers)
            or ship_item_repo.validate_containers_not_assigned(container_ids=container_ids, ship_item_id=None)
        )

        if already_assigned:
            # CS priced these containers by hand (or removed them): the whole group is moot
            for o in group:
                if o.status == LoadOfferStatusEnum.OFFERED:
                    o.status = LoadOfferStatusEnum.CANCELLED
                    o.responded_at = now
            lost_race = True
        else:
            validate_container_selection(container_ids=container_ids, containers=containers)
            computed_price, returning_price = apply_returning_fee(
                offer.offered_price, any(c.is_returning for c in containers)
            )
            ship_item = ShipItem(
                ship_id=ship.id,
                truck_id=None,
                driver_id=None,
                payment_id=None,
                computed_price=computed_price,
                returning_price=returning_price,
                currency=offer.currency or pricing_settings.currency,
                status=ShipItemStatusEnum.CREATED,
                organization_id=ship.organization_id,
            )
            ship_item.transporter_id = offer.transporter_id
            ship_item.containers = containers
            ship_item = ship_item_repo.create_ship_item(ship_item=ship_item)

            offer.status = LoadOfferStatusEnum.ACCEPTED
            offer.responded_at = now
            offer.ship_item_id = ship_item.id
            for o in group:
                if o.id != offer.id and o.status == LoadOfferStatusEnum.OFFERED:
                    o.status = LoadOfferStatusEnum.CANCELLED
                    o.responded_at = now
            for o in offer_repo.open_offers_overlapping(ship.id, container_ids, exclude_group=offer.group_key):
                o.status = LoadOfferStatusEnum.CANCELLED
                o.responded_at = now
            db.flush()
            ship_item_id = ship_item.id
            ship_id = ship.id

    if lost_race:
        raise CustomHTTPException(
            status.HTTP_409_CONFLICT,
            "These containers have already been assigned to another transporter",
            code="CONTAINERS_ALREADY_ASSIGNED",
        )

    covered = all_containers_covered(db, ship_id)
    logger.info(
        f"[CS] load offer {offer_id} accepted by transporter {transporter_id}: ship item {ship_item_id} "
        f"created for ship {ship_id}; all containers covered: {covered}"
    )
    return {
        "offer_id": offer_id,
        "ship_id": ship_id,
        "ship_item_id": ship_item_id,
        "computed_price": computed_price,
        "returning_price": returning_price,
        "all_containers_covered": covered,
    }


def decline_offer(db: Session, offer_id: int, transporter_id: int, reason: Optional[str] = None) -> List[Dict[str, Any]]:
    """Decline; when nobody is left in the group, cascade to the next-ranked transporters. Returns messages."""
    offer_repo, ship_item_repo, _ = _repos(db)
    now = _now()
    with unit_of_work(offer_repo, ship_item_repo):
        ship, group, offer = _locked_offer_and_group(offer_repo, offer_id, transporter_id)
        if offer.status != LoadOfferStatusEnum.OFFERED:
            raise CustomHTTPException(
                status.HTTP_409_CONFLICT,
                f"This offer is no longer open (status: {offer.status.value})",
                code="OFFER_NOT_OPEN",
            )
        offer.status = LoadOfferStatusEnum.DECLINED
        offer.responded_at = now
        offer.decline_reason = (reason or None) and reason[:500]
        db.flush()
        messages: List[Dict[str, Any]] = []
        if ship is not None:
            _, messages = _cascade_group(db, offer_repo, ship, group)
    return messages


def expire_offers(db: Session) -> Tuple[int, List[Dict[str, Any]]]:
    """Expire overdue offers, then cascade the groups that have nobody left. Returns (expired count, messages)."""
    offer_repo = LoadOfferRepository(db=db, organization_id=None, tenant_enabled=False)
    rows = offer_repo.expire_due()  # commits
    groups = sorted({(group_key, ship_id) for _, group_key, ship_id in rows})
    messages = cascade_groups(db, groups) if groups else []
    return len(rows), messages


def cancel_offer_by_cs(db: Session, offer_id: int) -> LoadOffer:
    offer_repo, ship_item_repo, _ = _repos(db)
    with unit_of_work(offer_repo, ship_item_repo):
        offer = offer_repo.get_for_update(offer_id)
        if offer is None:
            raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Offer not found", code="OFFER_NOT_FOUND")
        if offer.status != LoadOfferStatusEnum.OFFERED:
            raise CustomHTTPException(
                status.HTTP_409_CONFLICT,
                f"Only open offers can be cancelled (status: {offer.status.value})",
                code="OFFER_NOT_OPEN",
            )
        offer.status = LoadOfferStatusEnum.CANCELLED
        offer.responded_at = _now()
        db.flush()
    return offer
