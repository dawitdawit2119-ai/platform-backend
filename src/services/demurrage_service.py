"""
Detention & demurrage: free-time bookkeeping and charge computation per container.

Clocks (days are counted on the local UTC+3 calendar, discharge / gate-out day = day 1 by default):
    port demurrage : discharge_date -> gate_out_at (or today)
    detention      : gate_out_at -> empty_returned_at (or today); only for returning containers

Hooks for other features (they flush; pass commit=True when the caller has no transaction of its own):
    on_container_gate_out(db, container_id, gate_out_at)
    on_empty_container_returned(db, container_id, returned_at)
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.api.schemas.compliance import (
    ChargeClock,
    ContainerDemurrageStatus,
    ContainerFreeTimeUpsert,
    FreeTimeFields,
    ShipFreeTimeBulkRequest,
)
from src.core.exceptions import CustomHTTPException
from src.core.settings.compliance_settings import compliance_settings
from src.models.compliance import ContainerFreeTime
from src.models.models import Container, Ship

CLOCK_PORT = "port"
CLOCK_DETENTION = "detention"

STATE_OK = "ok"
STATE_WARNING = "warning"
STATE_ACCRUING = "accruing"
STATE_CLOSED = "closed"

_STATE_RANK = {STATE_ACCRUING: 0, STATE_WARNING: 1, STATE_OK: 2, STATE_CLOSED: 3}

ZERO = Decimal("0")


# ---------------------------------------------------------------- time helpers

def local_tz() -> timezone:
    return timezone(timedelta(hours=compliance_settings.local_utc_offset_hours))


def local_today() -> date:
    return datetime.now(local_tz()).date()


def to_local_date(dt: datetime) -> date:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(local_tz()).date()


def _days_between(start: date, end: date) -> int:
    if end < start:
        return 0
    days = (end - start).days
    return days + 1 if compliance_settings.demurrage_count_start_day else days


# ---------------------------------------------------------------- charges

def tiered_charge(chargeable_days: int, tiers: Sequence[Dict[str, Any]]) -> Decimal:
    """
    Sum of daily rates for chargeable days 1..n.
    Tiers: [{"from_day": 1, "to_day": 7, "daily_rate": "20"}, ...]. Days past the last tier use its rate.
    """
    if chargeable_days <= 0 or not tiers:
        return ZERO
    ordered = sorted(tiers, key=lambda t: int(t.get("from_day", 1)))
    total = ZERO
    covered = 0
    for tier in ordered:
        start = max(int(tier.get("from_day", 1)), covered + 1)
        end = tier.get("to_day")
        end = chargeable_days if end is None else min(int(end), chargeable_days)
        if end >= start:
            total += Decimal(str(tier.get("daily_rate", 0))) * (end - start + 1)
            covered = end
        if covered >= chargeable_days:
            return total
    # Beyond the last (closed) tier: keep charging its rate
    if covered < chargeable_days:
        total += Decimal(str(ordered[-1].get("daily_rate", 0))) * (chargeable_days - covered)
    return total


def compute_clock(
    started_at: Optional[datetime],
    stopped_at: Optional[datetime],
    free_days: int,
    tiers: Sequence[Dict[str, Any]],
    as_of: date,
    projection_date: date,
) -> ChargeClock:
    free_days = int(free_days or 0)
    if started_at is None:
        return ChargeClock(
            started_at=None, stopped_at=None, running=False, free_days=free_days, days_used=0,
            free_days_left=free_days, last_free_day=None, chargeable_days=0, charges_to_date=ZERO,
            projected_chargeable_days=0, projected_charges=ZERO,
        )

    start_d = to_local_date(started_at)
    running = stopped_at is None
    end_d = as_of if running else to_local_date(stopped_at)
    days_used = _days_between(start_d, end_d)
    chargeable = max(0, days_used - free_days)

    proj_end = projection_date if running else end_d
    proj_used = _days_between(start_d, proj_end)
    proj_chargeable = max(0, proj_used - free_days)

    offset = 1 if compliance_settings.demurrage_count_start_day else 0
    last_free_day = start_d + timedelta(days=free_days - offset) if free_days > 0 else None

    return ChargeClock(
        started_at=started_at,
        stopped_at=stopped_at,
        running=running,
        free_days=free_days,
        days_used=days_used,
        free_days_left=max(0, free_days - days_used),
        last_free_day=last_free_day,
        chargeable_days=chargeable,
        charges_to_date=tiered_charge(chargeable, tiers),
        projected_chargeable_days=proj_chargeable,
        projected_charges=tiered_charge(proj_chargeable, tiers),
    )


def compute_container_status(
    ft: ContainerFreeTime,
    container: Container,
    ship: Optional[Ship] = None,
    as_of: Optional[date] = None,
    project_days: Optional[int] = None,
) -> ContainerDemurrageStatus:
    as_of = as_of or local_today()
    if project_days is None:
        project_days = compliance_settings.demurrage_default_projection_days
    projection_date = as_of + timedelta(days=max(0, project_days))

    port = compute_clock(ft.discharge_date, ft.gate_out_at, ft.port_free_days, ft.port_rate_tiers or [], as_of, projection_date)

    detention: Optional[ChargeClock] = None
    if container.is_returning:
        detention = compute_clock(
            ft.gate_out_at, ft.empty_returned_at, ft.detention_free_days, ft.detention_rate_tiers or [],
            as_of, projection_date,
        )

    if ft.gate_out_at is None:
        active, clock = CLOCK_PORT, port
    elif container.is_returning and ft.empty_returned_at is None:
        active, clock = CLOCK_DETENTION, detention
    else:
        active, clock = None, None

    if clock is None:
        state, left = STATE_CLOSED, None
    else:
        left = clock.free_days_left
        if clock.chargeable_days > 0:
            state = STATE_ACCRUING
        elif left <= max(compliance_settings.demurrage_warning_days or [0]):
            state = STATE_WARNING
        else:
            state = STATE_OK

    to_date = port.charges_to_date + (detention.charges_to_date if detention else ZERO)
    projected = port.projected_charges + (detention.projected_charges if detention else ZERO)

    return ContainerDemurrageStatus(
        container_id=container.id,
        container_number=container.container_number,
        is_returning=bool(container.is_returning),
        ship_id=ft.ship_id or container.ship_id,
        tracking_number=ship.tracking_number if ship else None,
        shipping_line=ft.shipping_line,
        currency=ft.currency,
        port=port,
        detention=detention,
        active_clock=active,
        free_days_left=left,
        total_charges_to_date=to_date,
        total_projected_charges=projected,
        projection_date=projection_date,
        state=state,
    )


def urgency_key(s: ContainerDemurrageStatus) -> Tuple:
    left = s.free_days_left if s.free_days_left is not None else 10**6
    return (_STATE_RANK.get(s.state, 9), left, -s.total_projected_charges)


# ---------------------------------------------------------------- queries

def load_ship_rows(db: Session, ship_ids: Iterable[int]) -> List[Tuple[ContainerFreeTime, Container, Ship]]:
    ship_ids = list(ship_ids)
    if not ship_ids:
        return []
    stmt = (
        select(ContainerFreeTime, Container, Ship)
        .join(Container, Container.id == ContainerFreeTime.container_id)
        .join(Ship, Ship.id == Container.ship_id)
        .where(
            Container.ship_id.in_(ship_ids),
            Container.deleted.is_(False),
            ContainerFreeTime.deleted.is_(False),
            Ship.deleted.is_(False),
        )
    )
    return list(db.execute(stmt).all())


def containers_missing_free_time(db: Session, ship_ids: Iterable[int]) -> List[int]:
    ship_ids = list(ship_ids)
    if not ship_ids:
        return []
    configured = select(ContainerFreeTime.container_id).where(ContainerFreeTime.deleted.is_(False))
    stmt = select(Container.id).where(
        Container.ship_id.in_(ship_ids),
        Container.deleted.is_(False),
        Container.id.not_in(configured),
    )
    return list(db.scalars(stmt).all())


def containers_missing_free_time_details(db: Session, ship_ids: Iterable[int]) -> List[Dict[str, Any]]:
    """Same containers as containers_missing_free_time, with container number and ship tracking number."""
    ship_ids = list(ship_ids)
    if not ship_ids:
        return []
    configured = select(ContainerFreeTime.container_id).where(ContainerFreeTime.deleted.is_(False))
    stmt = (
        select(Container.id, Container.container_number, Container.ship_id, Ship.tracking_number)
        .join(Ship, Ship.id == Container.ship_id)
        .where(
            Container.ship_id.in_(ship_ids),
            Container.deleted.is_(False),
            Container.id.not_in(configured),
        )
        .order_by(Container.ship_id, Container.id)
    )
    return [
        {"container_id": cid, "container_number": number, "ship_id": sid, "tracking_number": tn}
        for cid, number, sid, tn in db.execute(stmt).all()
    ]


def build_dashboard(
    db: Session, ship_ids: Iterable[int], project_days: Optional[int] = None, as_of: Optional[date] = None,
    include_closed: bool = False,
) -> Dict[str, Any]:
    ship_ids = list(ship_ids)
    as_of = as_of or local_today()
    if project_days is None:
        project_days = compliance_settings.demurrage_default_projection_days
    items = [compute_container_status(ft, c, s, as_of, project_days) for ft, c, s in load_ship_rows(db, ship_ids)]
    if not include_closed:
        items = [i for i in items if i.state != STATE_CLOSED or i.total_charges_to_date > 0]
    items.sort(key=urgency_key)

    totals_to_date: Dict[str, Decimal] = {}
    totals_projected: Dict[str, Decimal] = {}
    for i in items:
        totals_to_date[i.currency] = totals_to_date.get(i.currency, ZERO) + i.total_charges_to_date
        totals_projected[i.currency] = totals_projected.get(i.currency, ZERO) + i.total_projected_charges

    return {
        "as_of": as_of,
        "projection_date": as_of + timedelta(days=max(0, project_days)),
        "items": items,
        "containers_missing_free_time": containers_missing_free_time(db, ship_ids),
        "containers_missing_free_time_details": containers_missing_free_time_details(db, ship_ids),
        "totals_to_date": {k: str(v) for k, v in totals_to_date.items()},
        "totals_projected": {k: str(v) for k, v in totals_projected.items()},
    }


# ---------------------------------------------------------------- writes

_FIELDS = (
    "shipping_line", "discharge_date", "port_free_days", "detention_free_days",
    "port_rate_tiers", "detention_rate_tiers", "currency", "gate_out_at", "empty_returned_at",
)


_NULLABLE_FIELDS = ("shipping_line", "gate_out_at", "empty_returned_at")


def _fields_dict(fields: Optional[FreeTimeFields], allow_clear: bool = False) -> Dict[str, Any]:
    """
    Fields to write. By default None means "not provided". With allow_clear (single PATCH), an explicit
    null on gate_out_at / empty_returned_at / shipping_line clears it.
    """
    if fields is None:
        return {}
    data = fields.model_dump(mode="json", exclude_unset=True, exclude={"container_id"})
    # keep datetimes as datetimes (mode="json" made them strings)
    for k in ("discharge_date", "gate_out_at", "empty_returned_at"):
        if k in data and getattr(fields, k, None) is not None:
            data[k] = getattr(fields, k)
    return {
        k: v for k, v in data.items()
        if k in _FIELDS and (v is not None or (allow_clear and k in _NULLABLE_FIELDS))
    }


def _apply(db: Session, container: Container, existing: Optional[ContainerFreeTime], data: Dict[str, Any]) -> ContainerFreeTime:
    if existing is None:
        if data.get("discharge_date") is None or data.get("port_free_days") is None:
            raise CustomHTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"discharge_date and port_free_days are required to set up free time for container {container.id}",
                code="FREE_TIME_INCOMPLETE",
            )
        existing = ContainerFreeTime(
            container_id=container.id,
            ship_id=container.ship_id,
            currency=compliance_settings.default_free_time_currency,
            detention_free_days=0,
            port_rate_tiers=[],
            detention_rate_tiers=[],
        )
        db.add(existing)
    for k, v in data.items():
        setattr(existing, k, v)
    existing.ship_id = container.ship_id
    _check_dates(existing, container)
    return existing


def _check_dates(ft: ContainerFreeTime, container: Container) -> None:
    def aware(dt):
        return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt

    d, g, e = aware(ft.discharge_date), aware(ft.gate_out_at), aware(ft.empty_returned_at)
    if g is not None and d is not None and g < d:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST,
                                  f"gate_out_at is before discharge_date for container {container.id}",
                                  code="FREE_TIME_INVALID_DATES")
    if e is not None and g is not None and e < g:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST,
                                  f"empty_returned_at is before gate_out_at for container {container.id}",
                                  code="FREE_TIME_INVALID_DATES")


def ship_containers(db: Session, ship_id: int) -> List[Container]:
    return list(db.scalars(
        select(Container).where(Container.ship_id == ship_id, Container.deleted.is_(False))
    ).all())


def bulk_upsert_for_ship(db: Session, ship: Ship, req: ShipFreeTimeBulkRequest) -> List[ContainerFreeTime]:
    """Caller must have authorized the ship (owner). Commits."""
    containers = {c.id: c for c in ship_containers(db, ship.id)}
    unknown = [i.container_id for i in req.items if i.container_id not in containers]
    if unknown:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST,
                                  f"Containers {unknown} do not belong to ship {ship.id}",
                                  code="CONTAINER_NOT_IN_SHIP")
    existing = {
        ft.container_id: ft for ft in db.scalars(
            select(ContainerFreeTime).where(ContainerFreeTime.container_id.in_(list(containers) or [0]))
        ).all()
    }
    defaults = _fields_dict(req.defaults)
    overrides = {i.container_id: _fields_dict(i) for i in req.items}
    target_ids = list(containers) if defaults else list(overrides)

    results = []
    try:
        for cid in target_ids:
            data = {**defaults, **overrides.get(cid, {})}
            ft = existing.get(cid)
            if ft is not None and ft.deleted:
                ft.deleted = False
            results.append(_apply(db, containers[cid], ft, data))
        db.commit()
    except Exception:
        db.rollback()
        raise
    for r in results:
        db.refresh(r)
    return results


def update_container_free_time(db: Session, container: Container, fields: FreeTimeFields) -> ContainerFreeTime:
    ft = db.scalars(select(ContainerFreeTime).where(ContainerFreeTime.container_id == container.id)).first()
    if ft is not None and ft.deleted:
        ft.deleted = False
    try:
        ft = _apply(db, container, ft, _fields_dict(fields, allow_clear=True))
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(ft)
    return ft


def get_free_time(db: Session, container_id: int) -> Optional[ContainerFreeTime]:
    return db.scalars(select(ContainerFreeTime).where(
        ContainerFreeTime.container_id == container_id, ContainerFreeTime.deleted.is_(False)
    )).first()


# ---------------------------------------------------------------- hooks

def on_container_gate_out(db_session: Session, container_id: int, gate_out_at: datetime, commit: bool = False,
                          overwrite: bool = False) -> Optional[ContainerFreeTime]:
    """Stop the port clock / start the detention clock. No-op if free time is not set up."""
    ft = get_free_time(db_session, container_id)
    if ft is None or (ft.gate_out_at is not None and not overwrite):
        return ft
    ft.gate_out_at = gate_out_at
    db_session.flush()
    if commit:
        db_session.commit()
    return ft


def on_empty_container_returned(db_session: Session, container_id: int, returned_at: datetime, commit: bool = False,
                                overwrite: bool = False) -> Optional[ContainerFreeTime]:
    """
    Stop the detention clock for a returning container (called when the container interchange
    document is uploaded). No-op if free time is not set up or the container is not returning.
    """
    ft = get_free_time(db_session, container_id)
    if ft is None or (ft.empty_returned_at is not None and not overwrite):
        return ft
    container = db_session.get(Container, container_id)
    if container is None or not container.is_returning:
        return ft
    ft.empty_returned_at = returned_at
    if ft.gate_out_at is None:
        # Container came back without a recorded gate-out; close the port clock at the same time
        ft.gate_out_at = returned_at
    db_session.flush()
    if commit:
        db_session.commit()
    return ft


# ---------------------------------------------------------------- daily job

@dataclass
class DemurrageWarning:
    free_time: ContainerFreeTime
    ship: Ship
    status: ContainerDemurrageStatus
    kind: str


def warning_kind(s: ContainerDemurrageStatus, last_kind: Optional[str], last_on: Optional[date], today: date) -> Optional[str]:
    """Decide whether to warn today. Debounced: at most one warning per container per day."""
    if s.state == STATE_CLOSED or s.active_clock is None:
        return None
    if last_on == today:
        return None
    clock = s.port if s.active_clock == CLOCK_PORT else s.detention
    if clock is None:
        return None
    if clock.chargeable_days > 0:
        if compliance_settings.demurrage_warn_daily_when_accruing:
            return f"{s.active_clock}_accruing"
        kind = f"{s.active_clock}_accruing"
        return None if last_kind == kind else kind
    for t in sorted(compliance_settings.demurrage_warning_days):
        if clock.free_days_left <= t:
            kind = f"{s.active_clock}_{t}d"
            return None if last_kind == kind else kind
    return None


def find_demurrage_warnings(db: Session, today: Optional[date] = None) -> List[DemurrageWarning]:
    today = today or local_today()
    stmt = (
        select(ContainerFreeTime, Container, Ship)
        .join(Container, Container.id == ContainerFreeTime.container_id)
        .join(Ship, Ship.id == Container.ship_id)
        .where(
            ContainerFreeTime.deleted.is_(False),
            Container.deleted.is_(False),
            Ship.deleted.is_(False),
            # skip containers whose clocks are all closed
            (ContainerFreeTime.gate_out_at.is_(None))
            | ((Container.is_returning.is_(True)) & (ContainerFreeTime.empty_returned_at.is_(None))),
        )
    )
    out: List[DemurrageWarning] = []
    for ft, container, ship in db.execute(stmt).all():
        s = compute_container_status(ft, container, ship, as_of=today, project_days=1)
        kind = warning_kind(s, ft.last_warning_kind, ft.last_warning_on, today)
        if kind:
            out.append(DemurrageWarning(free_time=ft, ship=ship, status=s, kind=kind))
    return out


def warning_context(w: DemurrageWarning) -> Dict[str, Any]:
    s = w.status
    clock = s.port if s.active_clock == CLOCK_PORT else s.detention
    return {
        "kind": w.kind,
        "ship_id": w.ship.id,
        "tracking_number": w.ship.tracking_number,
        "container_id": s.container_id,
        "container_number": s.container_number,
        "shipping_line": s.shipping_line,
        "clock": s.active_clock,
        "free_days_left": clock.free_days_left if clock else None,
        "last_free_day": clock.last_free_day.isoformat() if clock and clock.last_free_day else None,
        "chargeable_days": clock.chargeable_days if clock else 0,
        "charges_to_date": str(s.total_charges_to_date),
        "charges_tomorrow": str(s.total_projected_charges),
        "currency": s.currency,
    }


def mark_warned(w: DemurrageWarning, today: date) -> None:
    w.free_time.last_warning_on = today
    w.free_time.last_warning_kind = w.kind
