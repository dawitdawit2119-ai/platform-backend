"""
Instant pricing.

A "load" is what one truck carries and what one ShipItem prices: one 40ft container
or up to two 20ft containers (same rule as validation/ship_item.validate_container_selection).
Price quotes are matched against the load's total weight, like the CS price-quote view
(`process_mixed_containers` uses pair sums for 20ft).

Estimate per load = blend of
  (a) market: median of each transporter's cheapest matching ACTIVE quote, plus fuel surcharge
  (b) history: median base price (computed_price - returning_price) of DELIVERED ship items on
      the same route with the same container size and count in the last N days
An active contract rate for the shipper + route + size overrides both.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from src.core.settings.pricing_settings import pricing_settings
from src.domain.enums.container import ContainerSizeEnum
from src.domain.enums.location import LocationEnum
from src.domain.enums.price_quote import PriceQuoteStatusEnum
from src.domain.enums.pricing import ContractPriceUnitEnum, EstimateConfidenceEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.truck import TruckTypeEnum
from src.models.models import PriceQuote, Ship, ShipItem
from src.models.pricing import ContractRate
from src.repositories.contract_rate_repository import ContractRateRepository
from src.services.pricing_rules import apply_fuel_surcharge, get_fuel_surcharge_pct, get_returning_fee, money


# ---------------------------------------------------------------------------
# Load planning
# ---------------------------------------------------------------------------

@dataclass
class ContainerSpec:
    size: ContainerSizeEnum
    weight: Optional[float] = None
    is_returning: bool = False
    truck_type: Optional[TruckTypeEnum] = None
    id: Optional[int] = None


@dataclass
class PlannedLoad:
    container_size: ContainerSizeEnum
    containers: List[ContainerSpec] = field(default_factory=list)

    @property
    def container_ids(self) -> List[int]:
        return [c.id for c in self.containers if c.id is not None]

    @property
    def container_count(self) -> int:
        return len(self.containers)

    @property
    def weight(self) -> Optional[float]:
        if any(c.weight is None for c in self.containers):
            return None
        return float(sum(c.weight for c in self.containers))

    @property
    def is_returning(self) -> bool:
        return any(c.is_returning for c in self.containers)

    @property
    def truck_type(self) -> Optional[TruckTypeEnum]:
        return next((c.truck_type for c in self.containers if c.truck_type), None)


def container_spec_from_model(container) -> ContainerSpec:
    return ContainerSpec(
        id=container.id,
        size=container.container_size,
        weight=float(container.gross_weight) if container.gross_weight is not None else None,
        is_returning=bool(container.is_returning),
        truck_type=container.recommended_truck_type,
    )


def plan_loads(containers: Sequence[ContainerSpec]) -> List[PlannedLoad]:
    """
    Group containers into truck loads.
    - 40ft: one per truck.
    - 20ft: paired when allowed, heaviest with lightest, only if the pair stays under
      max_pair_weight_kg, and only with the same returning flag / recommended truck type
      (so the returning fee and truck requirement stay correct per ship item).
    """
    loads: List[PlannedLoad] = []
    twenty: Dict[Tuple[bool, Optional[TruckTypeEnum]], List[ContainerSpec]] = {}

    for c in containers:
        if c.size == ContainerSizeEnum.TWENTY_FEET and pricing_settings.pair_twenty_feet:
            twenty.setdefault((c.is_returning, c.truck_type), []).append(c)
        else:
            loads.append(PlannedLoad(container_size=c.size, containers=[c]))

    max_pair = float(pricing_settings.max_pair_weight_kg)
    for group in twenty.values():
        group.sort(key=lambda c: (c.weight or 0.0), reverse=True)
        lo, hi = 0, len(group) - 1
        while lo <= hi:
            heavy = group[lo]
            if lo == hi:
                loads.append(PlannedLoad(container_size=ContainerSizeEnum.TWENTY_FEET, containers=[heavy]))
                break
            light = group[hi]
            if (heavy.weight or 0.0) + (light.weight or 0.0) <= max_pair:
                loads.append(PlannedLoad(container_size=ContainerSizeEnum.TWENTY_FEET, containers=[heavy, light]))
                hi -= 1
            else:
                loads.append(PlannedLoad(container_size=ContainerSizeEnum.TWENTY_FEET, containers=[heavy]))
            lo += 1
    return loads


# ---------------------------------------------------------------------------
# Quote matching
# ---------------------------------------------------------------------------

def quote_matches_load(quote: Any, load: PlannedLoad, as_of: Optional[datetime] = None) -> bool:
    """Works on PriceQuote models and PriceQuoteResponse schemas alike."""
    as_of = as_of or datetime.now(timezone.utc)
    if _enum_value(quote.status) != PriceQuoteStatusEnum.ACTIVE.value:
        return False
    if _enum_value(quote.container_size) != load.container_size.value:
        return False
    if load.truck_type is not None and _enum_value(quote.truck_type) != load.truck_type.value:
        return False
    weight = load.weight
    if weight is not None and not (float(quote.gross_weight_min) <= weight <= float(quote.gross_weight_max)):
        return False
    valid_from = getattr(quote, "valid_from", None)
    valid_to = getattr(quote, "valid_to", None)
    if valid_from is not None and _aware(valid_from) > as_of:
        return False
    if valid_to is not None and _aware(valid_to) < as_of:
        return False
    return True


def cheapest_matching_quote(quotes: Iterable[Any], load: PlannedLoad) -> Optional[Any]:
    matching = [q for q in quotes if quote_matches_load(q, load)]
    return min(matching, key=lambda q: Decimal(str(q.amount))) if matching else None


def contract_price_for_load(contract: ContractRate, load: PlannedLoad) -> Decimal:
    """Transport price of one load under a contract (returning fee not included)."""
    price = Decimal(str(contract.price))
    if contract.price_unit == ContractPriceUnitEnum.PER_CONTAINER:
        price = price * load.container_count
    if pricing_settings.apply_fuel_surcharge_to_contracts:
        return apply_fuel_surcharge(price)
    return money(price)


def find_contract_rate(
    db: Session,
    shipper_id: Optional[int],
    origin: LocationEnum,
    destination: LocationEnum,
    container_size: ContainerSizeEnum,
    transporter_id: Optional[int] = None,
) -> Optional[ContractRate]:
    """Best active contract for shipper + route + size. Optionally restricted to one transporter (or open contracts)."""
    if shipper_id is None:
        return None
    repo = ContractRateRepository(db=db, organization_id=None, tenant_enabled=False)
    rates = repo.find_active(shipper_id, origin, destination, container_size)
    if transporter_id is not None:
        rates = [r for r in rates if r.transporter_id in (None, transporter_id)]
    return rates[0] if rates else None


# ---------------------------------------------------------------------------
# Estimate
# ---------------------------------------------------------------------------

def _enum_value(v):
    return getattr(v, "value", v)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _median(values: List[Decimal]) -> Optional[Decimal]:
    return money(statistics.median(values)) if values else None


def _active_route_quotes(db: Session, origin, destination, sizes: Iterable[ContainerSizeEnum]) -> List[PriceQuote]:
    now = datetime.now(timezone.utc)
    stmt = select(PriceQuote).where(
        PriceQuote.deleted.is_(False),
        PriceQuote.origin == origin,
        PriceQuote.destination == destination,
        PriceQuote.container_size.in_(list(set(sizes))),
        PriceQuote.status == PriceQuoteStatusEnum.ACTIVE,
        or_(PriceQuote.valid_from.is_(None), PriceQuote.valid_from <= now),
        or_(PriceQuote.valid_to.is_(None), PriceQuote.valid_to >= now),
    )
    return list(db.scalars(stmt).all())


def historical_load_prices(
    db: Session,
    origin: LocationEnum,
    destination: LocationEnum,
    days: Optional[int] = None,
) -> Dict[Tuple[str, int], List[Decimal]]:
    """
    Base prices of delivered ship items on the route, keyed by (container_size value, container count).
    Base = computed_price - returning_price (computed_price already includes the fuel surcharge of its time).
    """
    since = datetime.now(timezone.utc) - timedelta(days=days or pricing_settings.history_days)
    stmt = (
        select(ShipItem)
        .join(Ship, Ship.id == ShipItem.ship_id)
        .where(
            Ship.origin == origin,
            Ship.destination == destination,
            ShipItem.status == ShipItemStatusEnum.DELIVERED,
            ShipItem.deleted.is_(False),
            ShipItem.updated_at >= since,
        )
        .options(selectinload(ShipItem.containers))
        .order_by(ShipItem.id.desc())
        .limit(1000)
    )
    result: Dict[Tuple[str, int], List[Decimal]] = {}
    for item in db.scalars(stmt).all():
        containers = [c for c in item.containers if not c.deleted]
        if not containers:
            continue
        sizes = {c.container_size for c in containers}
        if len(sizes) != 1:
            continue
        base = Decimal(str(item.computed_price)) - Decimal(str(item.returning_price or 0))
        if base <= 0:
            continue
        key = (next(iter(sizes)).value, len(containers))
        result.setdefault(key, []).append(base)
    return result


def _confidence(points: int) -> EstimateConfidenceEnum:
    if points >= pricing_settings.confidence_high_min_points:
        return EstimateConfidenceEnum.HIGH
    if points >= pricing_settings.confidence_medium_min_points:
        return EstimateConfidenceEnum.MEDIUM
    if points >= 1:
        return EstimateConfidenceEnum.LOW
    return EstimateConfidenceEnum.NONE


def estimate_loads(
    db: Session,
    origin: LocationEnum,
    destination: LocationEnum,
    loads: List[PlannedLoad],
    shipper_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Price a list of planned loads. Returns a JSON-friendly dict (see api/schemas/pricing.EstimateResponse)."""
    spread = Decimal(str(pricing_settings.estimate_spread_pct)) / Decimal("100")
    returning_fee = money(get_returning_fee())
    quotes = _active_route_quotes(db, origin, destination, [l.container_size for l in loads]) if loads else []
    history = historical_load_prices(db, origin, destination) if loads else {}

    load_results = []
    total_low = total_high = total_suggested = Decimal("0")
    total_returning = Decimal("0")
    min_points: Optional[int] = None
    all_priced = True
    contract_used: Optional[ContractRate] = None
    sources = set()

    for idx, load in enumerate(loads, start=1):
        fee = returning_fee if load.is_returning else Decimal("0")
        contract = find_contract_rate(db, shipper_id, origin, destination, load.container_size)

        quote_points: List[Decimal] = []
        hist_points: List[Decimal] = []
        low = high = suggested = None
        source = None

        if contract is not None:
            suggested = low = high = contract_price_for_load(contract, load)
            source = "contract"
            contract_used = contract
            points = None
        else:
            # (a) market quotes: cheapest matching quote per transporter
            per_org: Dict[int, Decimal] = {}
            for q in quotes:
                if quote_matches_load(q, load):
                    amt = Decimal(str(q.amount))
                    per_org[q.organization_id] = min(per_org.get(q.organization_id, amt), amt)
            quote_points = [apply_fuel_surcharge(a) for a in per_org.values()]
            # (b) history: same size and same number of containers per truck
            hist_points = history.get((load.container_size.value, load.container_count), [])

            market = _median(quote_points)
            hist = _median(hist_points)
            if market is not None and hist is not None:
                suggested = money((market + hist) / 2)
                source = "quotes+history"
            elif market is not None:
                suggested, source = market, "quotes"
            elif hist is not None:
                suggested, source = hist, "history"

            all_points = quote_points + hist_points
            points = len(all_points)
            if suggested is not None:
                if len(all_points) >= 2:
                    low, high = money(min(all_points)), money(max(all_points))
                else:
                    low, high = money(suggested * (1 - spread)), money(suggested * (1 + spread))
            min_points = points if min_points is None else min(min_points, points)

        if suggested is None:
            all_priced = False
        else:
            total_low += low + fee
            total_high += high + fee
            total_suggested += suggested + fee
            sources.add(source)
        total_returning += fee

        load_results.append({
            "load_number": idx,
            "container_size": load.container_size,
            "container_count": load.container_count,
            "container_ids": load.container_ids,
            "weight_kg": load.weight,
            "is_returning": load.is_returning,
            "price_source": source,
            "quote_data_points": len(quote_points),
            "history_data_points": len(hist_points),
            "market_median": _median(quote_points),
            "history_median": _median(hist_points),
            "low": low,
            "high": high,
            "suggested": suggested,
            "returning_fee": fee if load.is_returning else None,
            "contract_rate_id": contract.id if contract is not None else None,
        })

    if loads and all(r["price_source"] == "contract" for r in load_results):
        confidence = EstimateConfidenceEnum.CONTRACT
    elif not all_priced:
        confidence = EstimateConfidenceEnum.NONE if not sources else EstimateConfidenceEnum.LOW
    else:
        confidence = _confidence(min_points or 0)

    priced = bool(loads) and all_priced
    return {
        "origin": origin,
        "destination": destination,
        "currency": pricing_settings.currency,
        "truck_loads": len(loads),
        "container_count": sum(l.container_count for l in loads),
        "price_low": money(total_low) if priced else None,
        "price_high": money(total_high) if priced else None,
        "suggested_price": money(total_suggested) if priced else None,
        "returning_fee_total": money(total_returning),
        "fuel_surcharge_pct": get_fuel_surcharge_pct(),
        "confidence": confidence,
        "data_points": (min_points or 0) if contract_used is None else None,
        "contract_rate_id": contract_used.id if contract_used is not None else None,
        "history_days": pricing_settings.history_days,
        "loads": load_results,
        "note": None if priced else "Not enough quotes or history on this route to price every truck load; CS will price it manually.",
    }


def estimate_price(
    db: Session,
    origin: LocationEnum,
    destination: LocationEnum,
    container_size: ContainerSizeEnum,
    container_count: int,
    weights: Optional[List[float]] = None,
    is_returning: bool = False,
    truck_type: Optional[TruckTypeEnum] = None,
    shipper_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Estimate for a hypothetical shipment (no containers created yet)."""
    weights = list(weights or [])
    if len(weights) == 1 and container_count > 1:
        weights = weights * container_count
    specs = [
        ContainerSpec(
            size=container_size,
            weight=weights[i] if i < len(weights) else None,
            is_returning=is_returning,
            truck_type=truck_type,
        )
        for i in range(container_count)
    ]
    return estimate_loads(db, origin, destination, plan_loads(specs), shipper_id=shipper_id)


def estimate_for_ship(db: Session, ship: Ship) -> Dict[str, Any]:
    """Estimate for an existing ship, using its real containers."""
    specs = [container_spec_from_model(c) for c in ship.containers if not c.deleted]
    return estimate_loads(db, ship.origin, ship.destination, plan_loads(specs), shipper_id=ship.shipper_id)
