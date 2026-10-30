"""
Read-only dashboard / KPI aggregates for CS, shippers and transporters.

Rules
- Every number comes from set-based SQL aggregates (GROUP BY / FILTER); nothing loads a full table.
  The only rows pulled into Python are bounded lists (top N, in-transit list) and the open
  demurrage clocks (capped by DASHBOARD_DEMURRAGE_MAX_ROWS), whose tiered charges are computed by
  the demurrage service so the numbers match /demurrage.
- Period metrics use [date_from 00:00, date_to + 1 day 00:00) on the Africa/Addis_Ababa calendar
  (UTC+3, no DST). Snapshot metrics ("now" state: pipeline, open alerts, outstanding money) ignore the period.
- Each block runs in its own SAVEPOINT. A failing block (e.g. a table whose migration has not run yet)
  becomes null and adds a line to `errors`; a section whose blocks all failed is null.
- Results are cached in-process for DASHBOARD_CACHE_TTL_SECONDS, keyed by (endpoint, org, params).
"""
from __future__ import annotations

import csv
import io
import threading
import time as _time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import and_, cast, distinct, false, func, or_, select, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from src.core.app_logging import logger
from src.core.settings.dashboard_settings import dashboard_settings
from src.domain.enums.compliance import CustomsStatusEnum
from src.domain.enums.document import DocumentStatusEnum
from src.domain.enums.engagement import RaterRoleEnum
from src.domain.enums.finance import (
    FuelAdvanceStatusEnum,
    PayableStatusEnum,
    PayoutPurposeEnum,
    PayoutStatusEnum,
    ShipperInvoiceStatusEnum,
)
from src.domain.enums.payment import ConfirmationMethodEnum
from src.domain.enums.pricing import LoadOfferStatusEnum
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.tracking import MilestoneTypeEnum
from src.domain.enums.truck import TruckStatusEnum
from src.models.compliance import ComplianceItem, ContainerFreeTime, CustomsDeclaration
from src.models.engagement import Rating
from src.models.finance import FuelAdvance, Payout, ShipperInvoice, TransporterPayable
from src.models.models import (
    AuditLog,
    Container,
    Document,
    Organization,
    Payment,
    Ship,
    ShipDocument,
    ShipItem,
    Truck,
)
from src.models.pricing import LoadOffer
from src.models.tracking import DriverTripScore, ShipItemEta, ShipmentMilestone, TruckAlert, TruckTrackingState

ZERO = Decimal("0.00")
CENT = Decimal("0.01")

# Items the shipper accepted (GMV basis)
ACCEPTED_ITEM_STATUSES = [
    ShipItemStatusEnum.ACCEPTED_BY_SHIPPER,
    ShipItemStatusEnum.STARTED,
    ShipItemStatusEnum.PICKED_UP,
    ShipItemStatusEnum.DELIVERED,
]
# Accepted but not delivered yet (can be late)
OPEN_ITEM_STATUSES = [
    ShipItemStatusEnum.ACCEPTED_BY_SHIPPER,
    ShipItemStatusEnum.STARTED,
    ShipItemStatusEnum.PICKED_UP,
]
# A truck is on a trip
TRIP_ITEM_STATUSES = [ShipItemStatusEnum.STARTED, ShipItemStatusEnum.PICKED_UP]
UNPAID_PAYABLE_STATUSES = [PayableStatusEnum.PENDING, PayableStatusEnum.APPROVED, PayableStatusEnum.ON_HOLD]
OPEN_INVOICE_STATUSES = [ShipperInvoiceStatusEnum.ISSUED, ShipperInvoiceStatusEnum.OVERDUE]

CSV_SECTIONS = ("money", "operations")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _local_tz() -> timezone:
    return timezone(timedelta(hours=dashboard_settings.utc_offset_hours))


def local_today() -> date:
    return datetime.now(_local_tz()).date()


def _money(v: Any) -> Decimal:
    if v is None:
        return ZERO
    return Decimal(str(v)).quantize(CENT)


def _int(v: Any) -> int:
    return int(v or 0)


def _hours(v: Any) -> Optional[float]:
    return None if v is None else round(float(v), 2)


def _rate(n: Any, d: Any) -> Optional[float]:
    n, d = _int(n), _int(d)
    return round(n / d, 4) if d else None


def _ev(v: Any) -> Optional[str]:
    """Enum member (or raw value) -> its string value."""
    if v is None:
        return None
    return getattr(v, "value", v) if not isinstance(v, str) else v


def _local_day(col):
    """Calendar date of a timestamptz column in the dashboard time zone."""
    return func.date(func.timezone(dashboard_settings.timezone, col))


def _epoch_hours(later, earlier):
    return func.extract("epoch", later - earlier) / 3600.0


def _median(expr):
    return func.percentile_cont(0.5).within_group(expr)


def _payout_sla_hours() -> int:
    if dashboard_settings.payout_sla_hours is not None:
        return dashboard_settings.payout_sla_hours
    try:
        from src.core.settings.finance_settings import finance_settings

        return int(finance_settings.payout_sla_hours)
    except Exception:  # pragma: no cover
        return 48


def _gps_offline_minutes() -> int:
    if dashboard_settings.gps_offline_minutes is not None:
        return dashboard_settings.gps_offline_minutes
    try:
        from src.core.settings.tracking_settings import tracking_settings

        return int(tracking_settings.gps_offline_minutes)
    except Exception:  # pragma: no cover
        return 60


def _offer_max_rounds() -> int:
    try:
        from src.core.settings.pricing_settings import pricing_settings

        return int(pricing_settings.offer_max_rounds)
    except Exception:  # pragma: no cover
        return 3


# ---------------------------------------------------------------------------
# Context, blocks, cache
# ---------------------------------------------------------------------------
@dataclass
class DashboardContext:
    db: Session
    date_from: date
    date_to: date
    start: datetime        # UTC-aware, inclusive
    end: datetime          # UTC-aware, exclusive
    now: datetime
    errors: List[str] = field(default_factory=list)

    @classmethod
    def build(cls, db: Session, date_from: date, date_to: date) -> "DashboardContext":
        tz = _local_tz()
        start = datetime.combine(date_from, datetime.min.time(), tzinfo=tz).astimezone(timezone.utc)
        end = datetime.combine(date_to + timedelta(days=1), datetime.min.time(), tzinfo=tz).astimezone(timezone.utc)
        return cls(db=db, date_from=date_from, date_to=date_to, start=start, end=end,
                   now=datetime.now(timezone.utc))

    def in_period(self, col):
        return and_(col >= self.start, col < self.end)

    def period(self) -> Dict[str, Any]:
        return {
            "date_from": self.date_from,
            "date_to": self.date_to,
            "timezone": dashboard_settings.timezone,
            "generated_at": self.now,
        }


def resolve_period(date_from: Optional[date], date_to: Optional[date]) -> Tuple[date, date]:
    """Defaults: the last DASHBOARD_DEFAULT_RANGE_DAYS days ending today (local). Raises ValueError."""
    date_to = date_to or local_today()
    date_from = date_from or (date_to - timedelta(days=dashboard_settings.default_range_days - 1))
    if date_from > date_to:
        raise ValueError("date_from must be on or before date_to")
    if (date_to - date_from).days + 1 > dashboard_settings.max_range_days:
        raise ValueError(f"The date range may not exceed {dashboard_settings.max_range_days} days")
    return date_from, date_to


def _block(ctx: DashboardContext, name: str, fn: Callable[[], Any]) -> Any:
    """Run one block inside a SAVEPOINT; on error return None and record it."""
    try:
        with ctx.db.begin_nested():
            return fn()
    except Exception as exc:  # noqa: BLE001 - any failure only nulls this block
        orig = getattr(exc, "orig", None)
        kind = type(orig).__name__ if orig is not None else type(exc).__name__
        ctx.errors.append(f"{name}: unavailable ({kind})")
        logger.warning(f"dashboard block {name} failed: {exc!r}")
        return None


def _block_with_fallback(ctx: DashboardContext, name: str, fn: Callable[[], Any], fallback: Callable[[], Any]) -> Any:
    """Try `fn`; when it fails (optional table missing) try the degraded `fallback`."""
    result = _block(ctx, name, fn)
    if result is not None:
        return result
    # the primary error stays in ctx.errors so callers know the richer data was unavailable
    return _block(ctx, name + " (fallback)", fallback)


def _section(ctx: DashboardContext, name: str, blocks: Dict[str, Callable[[], Any]]) -> Optional[Dict[str, Any]]:
    out = {key: _block(ctx, f"{name}.{key}", fn) for key, fn in blocks.items()}
    if all(v is None for v in out.values()):
        return None
    return out


class _TTLCache:
    def __init__(self) -> None:
        self._data: Dict[Tuple, Tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get_or_compute(self, key: Tuple, fn: Callable[[], Any]) -> Any:
        ttl = dashboard_settings.cache_ttl_seconds
        if ttl <= 0:
            return fn()
        now = _time.monotonic()
        with self._lock:
            hit = self._data.get(key)
            if hit and hit[0] > now:
                return hit[1]
        value = fn()
        with self._lock:
            if len(self._data) >= dashboard_settings.cache_max_entries:
                for k in [k for k, (exp, _) in self._data.items() if exp <= now] or list(self._data)[: len(self._data) // 2]:
                    self._data.pop(k, None)
            self._data[key] = (_time.monotonic() + ttl, value)
        return value

    def clear(self) -> None:
        with self._lock:
            self._data.clear()


cache = _TTLCache()


# ---------------------------------------------------------------------------
# Shared building blocks
# ---------------------------------------------------------------------------
def _delivery_subquery(ctx: DashboardContext, ship_org_id: Optional[int] = None, transporter_id: Optional[int] = None):
    """
    One row per ship item delivered in the period:
    (ship_item_id, picked_at = first picked_up milestone, delivered_at = first delivered milestone).
    """
    in_period_items = select(ShipmentMilestone.ship_item_id).where(
        ShipmentMilestone.deleted == false(),
        ShipmentMilestone.type == MilestoneTypeEnum.DELIVERED,
        ctx.in_period(ShipmentMilestone.occurred_at),
    )
    if ship_org_id is not None:
        in_period_items = in_period_items.join(Ship, Ship.id == ShipmentMilestone.ship_id).where(
            Ship.organization_id == ship_org_id
        )
    if transporter_id is not None:
        in_period_items = in_period_items.join(ShipItem, ShipItem.id == ShipmentMilestone.ship_item_id).where(
            ShipItem.transporter_id == transporter_id
        )
    delivered_at = func.min(ShipmentMilestone.occurred_at).filter(ShipmentMilestone.type == MilestoneTypeEnum.DELIVERED)
    picked_at = func.min(ShipmentMilestone.occurred_at).filter(ShipmentMilestone.type == MilestoneTypeEnum.PICKED_UP)
    return (
        select(
            ShipmentMilestone.ship_item_id.label("ship_item_id"),
            picked_at.label("picked_at"),
            delivered_at.label("delivered_at"),
        )
        .where(
            ShipmentMilestone.deleted == false(),
            ShipmentMilestone.type.in_([MilestoneTypeEnum.PICKED_UP, MilestoneTypeEnum.DELIVERED]),
            ShipmentMilestone.ship_item_id.in_(in_period_items),
        )
        .group_by(ShipmentMilestone.ship_item_id)
        .having(and_(delivered_at >= ctx.start, delivered_at < ctx.end))
        .subquery("delivered")
    )


def _on_time_expr(delivered_at):
    """Delivered on or before the planned delivery day (local calendar)."""
    return _local_day(delivered_at) <= _local_day(Ship.delivery_date)


def _on_time_block(ctx: DashboardContext, ship_org_id: Optional[int] = None, transporter_id: Optional[int] = None):
    d = _delivery_subquery(ctx, ship_org_id, transporter_id)
    late_hours = _epoch_hours(d.c.delivered_at, Ship.delivery_date)
    row = ctx.db.execute(
        select(
            func.count().label("delivered"),
            func.count().filter(_on_time_expr(d.c.delivered_at)).label("on_time"),
            func.avg(late_hours).filter(~_on_time_expr(d.c.delivered_at)).label("avg_hours_late"),
        )
        .select_from(d)
        .join(ShipItem, ShipItem.id == d.c.ship_item_id)
        .join(Ship, Ship.id == ShipItem.ship_id)
    ).one()
    return {
        "delivered_items": _int(row.delivered),
        "on_time_items": _int(row.on_time),
        "on_time_rate": _rate(row.on_time, row.delivered),
        "avg_hours_late_when_late": _hours(row.avg_hours_late),
    }


def _transit_by_route_block(ctx: DashboardContext, ship_org_id: Optional[int] = None, transporter_id: Optional[int] = None):
    d = _delivery_subquery(ctx, ship_org_id, transporter_id)
    hours = _epoch_hours(d.c.delivered_at, d.c.picked_at)
    has_pickup = d.c.picked_at.isnot(None)
    rows = ctx.db.execute(
        select(
            Ship.origin,
            Ship.destination,
            func.count().label("delivered"),
            func.count().filter(has_pickup).label("measured"),
            func.avg(hours).filter(has_pickup).label("avg_hours"),
            _median(hours).filter(has_pickup).label("median_hours"),
            func.count().filter(_on_time_expr(d.c.delivered_at)).label("on_time"),
        )
        .select_from(d)
        .join(ShipItem, ShipItem.id == d.c.ship_item_id)
        .join(Ship, Ship.id == ShipItem.ship_id)
        .group_by(Ship.origin, Ship.destination)
        .order_by(func.count().desc())
    ).all()
    return [
        {
            "origin": _ev(r.origin),
            "destination": _ev(r.destination),
            "route": f"{_ev(r.origin)}->{_ev(r.destination)}",
            "delivered_items": _int(r.delivered),
            "measured_items": _int(r.measured),
            "avg_transit_hours": _hours(r.avg_hours),
            "median_transit_hours": _hours(r.median_hours),
            "on_time_rate": _rate(r.on_time, r.delivered),
        }
        for r in rows
    ]


def _status_counts(ctx: DashboardContext, status_col, *where) -> List[Dict[str, Any]]:
    rows = ctx.db.execute(
        select(status_col, func.count().label("n")).where(*where).group_by(status_col).order_by(status_col)
    ).all()
    return [{"key": _ev(r[0]), "count": _int(r.n)} for r in rows]


def _late_items_block(ctx: DashboardContext, ship_org_id: Optional[int] = None, transporter_id: Optional[int] = None):
    q = (
        select(
            func.count().label("open_items"),
            func.count().filter(Ship.delivery_date < ctx.now).label("past_due"),
            func.count(distinct(Ship.id)).filter(Ship.delivery_date < ctx.now).label("past_due_ships"),
        )
        .select_from(ShipItem)
        .join(Ship, Ship.id == ShipItem.ship_id)
        .where(ShipItem.deleted == false(), Ship.deleted == false(), ShipItem.status.in_(OPEN_ITEM_STATUSES))
    )
    if ship_org_id is not None:
        q = q.where(Ship.organization_id == ship_org_id)
    if transporter_id is not None:
        q = q.where(ShipItem.transporter_id == transporter_id)
    row = ctx.db.execute(q).one()
    return {
        "open_items": _int(row.open_items),
        "past_delivery_date": _int(row.past_due),
        "past_delivery_date_ships": _int(row.past_due_ships),
    }


def _eta_late_block(ctx: DashboardContext, ship_org_id: Optional[int] = None, transporter_id: Optional[int] = None):
    q = (
        select(
            func.count().label("with_eta"),
            func.count().filter(ShipItemEta.eta > Ship.delivery_date).label("eta_late"),
        )
        .select_from(ShipItem)
        .join(Ship, Ship.id == ShipItem.ship_id)
        .join(ShipItemEta, and_(ShipItemEta.ship_item_id == ShipItem.id, ShipItemEta.deleted == false()))
        .where(ShipItem.deleted == false(), Ship.deleted == false(), ShipItem.status.in_(OPEN_ITEM_STATUSES))
    )
    if ship_org_id is not None:
        q = q.where(Ship.organization_id == ship_org_id)
    if transporter_id is not None:
        q = q.where(ShipItem.transporter_id == transporter_id)
    row = ctx.db.execute(q).one()
    return {"items_with_eta": _int(row.with_eta), "eta_after_delivery_date": _int(row.eta_late)}


def _open_alerts_block(ctx: DashboardContext, transporter_id: Optional[int] = None):
    q = (
        select(TruckAlert.type, func.count().label("n"), func.count(distinct(TruckAlert.truck_id)).label("trucks"))
        .where(TruckAlert.deleted == false(), TruckAlert.resolved_at.is_(None))
        .group_by(TruckAlert.type)
        .order_by(TruckAlert.type)
    )
    if transporter_id is not None:
        q = q.where(TruckAlert.transporter_id == transporter_id)
    rows = ctx.db.execute(q).all()
    by_type = [{"key": _ev(r.type), "count": _int(r.n), "trucks": _int(r.trucks)} for r in rows]
    return {"total": sum(r["count"] for r in by_type), "by_type": by_type}


def _invoices_block(ctx: DashboardContext, shipper_org_id: Optional[int] = None):
    today = local_today()
    is_open = ShipperInvoice.status.in_(OPEN_INVOICE_STATUSES)
    is_overdue = or_(
        ShipperInvoice.status == ShipperInvoiceStatusEnum.OVERDUE,
        and_(ShipperInvoice.status == ShipperInvoiceStatusEnum.ISSUED, ShipperInvoice.due_date < today),
    )
    issued_in = ctx.in_period(ShipperInvoice.issued_at)
    paid_in = and_(ShipperInvoice.status == ShipperInvoiceStatusEnum.PAID, ctx.in_period(ShipperInvoice.paid_at))
    q = select(
        func.count().filter(is_open).label("open_n"),
        func.sum(ShipperInvoice.amount).filter(is_open).label("open_amt"),
        func.count().filter(is_overdue).label("over_n"),
        func.sum(ShipperInvoice.amount).filter(is_overdue).label("over_amt"),
        func.count().filter(and_(is_open, ShipperInvoice.due_date >= today,
                                 ShipperInvoice.due_date < today + timedelta(days=7))).label("due7_n"),
        func.sum(ShipperInvoice.amount).filter(and_(is_open, ShipperInvoice.due_date >= today,
                                                    ShipperInvoice.due_date < today + timedelta(days=7))).label("due7_amt"),
        func.count().filter(issued_in).label("iss_n"),
        func.sum(ShipperInvoice.amount).filter(issued_in).label("iss_amt"),
        func.count().filter(paid_in).label("paid_n"),
        func.sum(ShipperInvoice.amount).filter(paid_in).label("paid_amt"),
        func.min(ShipperInvoice.due_date).filter(is_open).label("next_due"),
    ).where(ShipperInvoice.deleted == false(), or_(is_open, issued_in, paid_in))
    if shipper_org_id is not None:
        q = q.where(ShipperInvoice.organization_id == shipper_org_id)
    r = ctx.db.execute(q).one()
    return {
        "outstanding_count": _int(r.open_n),
        "outstanding_amount": _money(r.open_amt),
        "overdue_count": _int(r.over_n),
        "overdue_amount": _money(r.over_amt),
        "due_next_7_days_count": _int(r.due7_n),
        "due_next_7_days_amount": _money(r.due7_amt),
        "next_due_date": r.next_due,
        "issued_in_period_count": _int(r.iss_n),
        "issued_in_period_amount": _money(r.iss_amt),
        "paid_in_period_count": _int(r.paid_n),
        "paid_in_period_amount": _money(r.paid_amt),
    }


def _fuel_advances_block(ctx: DashboardContext, transporter_id: Optional[int] = None):
    amount = func.coalesce(FuelAdvance.approved_amount, FuelAdvance.requested_amount)
    st = FuelAdvance.status
    open_statuses = [FuelAdvanceStatusEnum.REQUESTED, FuelAdvanceStatusEnum.APPROVED, FuelAdvanceStatusEnum.DISBURSED]
    disbursed_in = and_(FuelAdvance.disbursed_at.isnot(None), ctx.in_period(FuelAdvance.disbursed_at))
    q = select(
        func.count().filter(st == FuelAdvanceStatusEnum.REQUESTED).label("req_n"),
        func.sum(FuelAdvance.requested_amount).filter(st == FuelAdvanceStatusEnum.REQUESTED).label("req_amt"),
        func.count().filter(st == FuelAdvanceStatusEnum.APPROVED).label("app_n"),
        func.sum(amount).filter(st == FuelAdvanceStatusEnum.APPROVED).label("app_amt"),
        func.count().filter(st == FuelAdvanceStatusEnum.DISBURSED).label("dis_n"),
        func.sum(amount).filter(st == FuelAdvanceStatusEnum.DISBURSED).label("dis_amt"),
        func.count().filter(disbursed_in).label("din_n"),
        func.sum(amount).filter(disbursed_in).label("din_amt"),
    ).where(FuelAdvance.deleted == false(), or_(st.in_(open_statuses), disbursed_in))
    if transporter_id is not None:
        q = q.where(FuelAdvance.organization_id == transporter_id)
    r = ctx.db.execute(q).one()
    return {
        "requested_count": _int(r.req_n),
        "requested_amount": _money(r.req_amt),
        "approved_not_disbursed_count": _int(r.app_n),
        "approved_not_disbursed_amount": _money(r.app_amt),
        # disbursed, not yet deducted from a payable
        "outstanding_count": _int(r.dis_n),
        "outstanding_amount": _money(r.dis_amt),
        "disbursed_in_period_count": _int(r.din_n),
        "disbursed_in_period_amount": _money(r.din_amt),
    }


def _payables_block(ctx: DashboardContext, transporter_id: Optional[int] = None):
    st = TransporterPayable.status
    net = TransporterPayable.net_amount
    unpaid = st.in_(UNPAID_PAYABLE_STATUSES)
    paid_in = and_(st == PayableStatusEnum.PAID, ctx.in_period(TransporterPayable.paid_at))
    due = and_(unpaid, TransporterPayable.due_at >= ctx.now)
    overdue = and_(unpaid, TransporterPayable.due_at < ctx.now)
    q = select(
        func.count().filter(st == PayableStatusEnum.PENDING).label("pen_n"),
        func.sum(net).filter(st == PayableStatusEnum.PENDING).label("pen_amt"),
        func.count().filter(st == PayableStatusEnum.APPROVED).label("app_n"),
        func.sum(net).filter(st == PayableStatusEnum.APPROVED).label("app_amt"),
        func.count().filter(st == PayableStatusEnum.ON_HOLD).label("hold_n"),
        func.sum(net).filter(st == PayableStatusEnum.ON_HOLD).label("hold_amt"),
        func.count().filter(due).label("due_n"),
        func.sum(net).filter(due).label("due_amt"),
        func.count().filter(overdue).label("over_n"),
        func.sum(net).filter(overdue).label("over_amt"),
        func.count().filter(paid_in).label("paid_n"),
        func.sum(net).filter(paid_in).label("paid_amt"),
        func.sum(TransporterPayable.gross_amount).filter(paid_in).label("paid_gross"),
    ).where(TransporterPayable.deleted == false(), or_(unpaid, paid_in))
    if transporter_id is not None:
        q = q.where(TransporterPayable.organization_id == transporter_id)
    r = ctx.db.execute(q).one()
    return {
        "pending_count": _int(r.pen_n),
        "pending_amount": _money(r.pen_amt),
        "approved_count": _int(r.app_n),
        "approved_amount": _money(r.app_amt),
        "on_hold_count": _int(r.hold_n),
        "on_hold_amount": _money(r.hold_amt),
        "due_count": _int(r.due_n),
        "due_amount": _money(r.due_amt),
        "overdue_count": _int(r.over_n),
        "overdue_amount": _money(r.over_amt),
        "paid_in_period_count": _int(r.paid_n),
        "paid_in_period_amount": _money(r.paid_amt),
        "paid_in_period_gross": _money(r.paid_gross),
    }


def _demurrage_block(ctx: DashboardContext, ship_org_id: Optional[int] = None):
    """Open demurrage / detention clocks; charges computed with the demurrage service (tiered JSON rates)."""
    from src.core.settings.compliance_settings import compliance_settings
    from src.services.demurrage_service import compute_clock
    from src.services.demurrage_service import local_today as d_local_today

    open_clock = or_(
        ContainerFreeTime.gate_out_at.is_(None),
        and_(Container.is_returning == true(), ContainerFreeTime.empty_returned_at.is_(None)),
    )
    limit = dashboard_settings.demurrage_max_rows
    q = (
        select(
            ContainerFreeTime.container_id,
            ContainerFreeTime.discharge_date,
            ContainerFreeTime.port_free_days,
            ContainerFreeTime.detention_free_days,
            ContainerFreeTime.port_rate_tiers,
            ContainerFreeTime.detention_rate_tiers,
            ContainerFreeTime.currency,
            ContainerFreeTime.gate_out_at,
            ContainerFreeTime.empty_returned_at,
            Container.is_returning,
        )
        .join(Container, Container.id == ContainerFreeTime.container_id)
        .join(Ship, Ship.id == Container.ship_id)
        .where(ContainerFreeTime.deleted == false(), Container.deleted == false(), Ship.deleted == false(), open_clock)
        .order_by(ContainerFreeTime.discharge_date)
        .limit(limit + 1)
    )
    if ship_org_id is not None:
        q = q.where(Ship.organization_id == ship_org_id)
    rows = ctx.db.execute(q).all()
    truncated = len(rows) > limit
    rows = rows[:limit]

    as_of = d_local_today()
    days = dashboard_settings.demurrage_projection_days
    if days is None:
        days = compliance_settings.demurrage_default_projection_days
    projection = as_of + timedelta(days=days)
    warn_days = max(compliance_settings.demurrage_warning_days or [0])

    accruing = warning = 0
    to_date: Dict[str, Decimal] = {}
    projected: Dict[str, Decimal] = {}
    for r in rows:
        clocks = [compute_clock(r.discharge_date, r.gate_out_at, r.port_free_days, r.port_rate_tiers or [], as_of, projection)]
        if r.is_returning and r.gate_out_at is not None:
            clocks.append(compute_clock(r.gate_out_at, r.empty_returned_at, r.detention_free_days,
                                        r.detention_rate_tiers or [], as_of, projection))
        running = [c for c in clocks if c.running]
        if any(c.chargeable_days > 0 for c in running):
            accruing += 1
        elif any(c.free_days_left <= warn_days for c in running):
            warning += 1
        cur = r.currency or "USD"
        for c in running:
            to_date[cur] = to_date.get(cur, ZERO) + Decimal(c.charges_to_date)
            projected[cur] = projected.get(cur, ZERO) + Decimal(c.projected_charges)
    return {
        "open_containers": len(rows),
        "accruing_containers": accruing,
        "warning_containers": warning,
        "projection_date": projection,
        "charges_to_date": [{"currency": k, "amount": _money(v)} for k, v in sorted(to_date.items())],
        "projected_charges": [{"currency": k, "amount": _money(v)} for k, v in sorted(projected.items())],
        "truncated": truncated,
    }


def _customs_block(ctx: DashboardContext, ship_org_id: Optional[int] = None):
    q = (
        select(CustomsDeclaration.status, func.count().label("n"))
        .join(Ship, Ship.id == CustomsDeclaration.ship_id)
        .where(CustomsDeclaration.deleted == false(), Ship.deleted == false())
        .group_by(CustomsDeclaration.status)
        .order_by(CustomsDeclaration.status)
    )
    if ship_org_id is not None:
        q = q.where(Ship.organization_id == ship_org_id)
    else:
        # CS view: only shipments still being executed (completed ones are history)
        q = q.where(Ship.status != ShipStatusEnum.COMPLETED)
    rows = ctx.db.execute(q).all()
    by_status = [{"key": _ev(r.status), "count": _int(r.n)} for r in rows]
    held = sum(r["count"] for r in by_status if r["key"] == CustomsStatusEnum.HELD.value)
    released = sum(r["count"] for r in by_status if r["key"] == CustomsStatusEnum.RELEASED.value)
    total = sum(r["count"] for r in by_status)
    return {"total": total, "held": held, "released": released, "in_progress": total - held - released,
            "by_status": by_status}


def _fill_series(ctx: DashboardContext, rows: Optional[Iterable], money: bool) -> Optional[Dict[date, Any]]:
    if rows is None:
        return None
    return {r.day: (_money(r.v) if money else _int(r.v)) for r in rows}


# ---------------------------------------------------------------------------
# CS / management dashboard
# ---------------------------------------------------------------------------
def _cs_pipeline(ctx: DashboardContext) -> Optional[Dict[str, Any]]:
    db = ctx.db

    def ships_by_status():
        return _status_counts(ctx, Ship.status, Ship.deleted == false())

    def items_by_status():
        return _status_counts(ctx, ShipItem.status, ShipItem.deleted == false())

    def price_requests():
        stale_before = ctx.now - timedelta(hours=dashboard_settings.price_request_stale_hours)
        is_pr = Ship.status == ShipStatusEnum.PRICE_REQUESTED
        r = db.execute(
            select(
                func.count().filter(is_pr).label("n"),
                func.count().filter(and_(is_pr, Ship.updated_at < stale_before)).label("stale"),
                func.min(Ship.updated_at).filter(is_pr).label("oldest"),
            ).where(Ship.deleted == false(), is_pr)
        ).one()
        return {
            "price_requested": _int(r.n),
            "stale": _int(r.stale),
            "stale_after_hours": dashboard_settings.price_request_stale_hours,
            "oldest_waiting_hours": _hours((ctx.now - r.oldest).total_seconds() / 3600) if r.oldest else None,
        }

    def documents_pending():
        r = db.execute(
            select(func.count().label("n"), func.count(distinct(ShipDocument.ship_id)).label("ships"))
            .join(Ship, Ship.id == ShipDocument.ship_id)
            .where(ShipDocument.deleted == false(), Ship.deleted == false(),
                   ShipDocument.status == DocumentStatusEnum.PENDING)
        ).one()
        k = db.execute(
            select(func.count().label("n")).where(Document.deleted == false(),
                                                  Document.status == DocumentStatusEnum.PENDING)
        ).one()
        return {"ship_documents": _int(r.n), "ships": _int(r.ships), "kyc_documents": _int(k.n)}

    def manual_payments():
        r = db.execute(
            select(func.count().label("n"), func.sum(Payment.total).label("amt"), func.min(Payment.updated_at).label("oldest"))
            .where(Payment.deleted == false(), Payment.paid == false(),
                   Payment.confirmation_method == ConfirmationMethodEnum.MANUAL)
        ).one()
        return {
            "count": _int(r.n),
            "amount": _money(r.amt),
            "oldest_waiting_hours": _hours((ctx.now - r.oldest).total_seconds() / 3600) if r.oldest else None,
        }

    def offers_exhausted():
        open_or_won = LoadOffer.status.in_([LoadOfferStatusEnum.OFFERED, LoadOfferStatusEnum.ACCEPTED])
        groups = (
            select(LoadOffer.ship_id, LoadOffer.group_key, func.max(LoadOffer.round).label("max_round"))
            .join(Ship, Ship.id == LoadOffer.ship_id)
            .where(LoadOffer.deleted == false(), Ship.deleted == false(),
                   Ship.status == ShipStatusEnum.PRICE_REQUESTED)
            .group_by(LoadOffer.ship_id, LoadOffer.group_key)
            .having(func.count().filter(open_or_won) == 0)
            .subquery("g")
        )
        r = db.execute(
            select(
                func.count().label("groups"),
                func.count(distinct(groups.c.ship_id)).label("ships"),
                func.count().filter(groups.c.max_round >= _offer_max_rounds()).label("max_rounds"),
            ).select_from(groups)
        ).one()
        return {"load_groups": _int(r.groups), "ships": _int(r.ships), "reached_max_rounds": _int(r.max_rounds)}

    return _section(ctx, "pipeline", {
        "ships_by_status": ships_by_status,
        "items_by_status": items_by_status,
        "price_requests": price_requests,
        "documents_pending_review": documents_pending,
        "manual_payments_pending": manual_payments,
        "offers_exhausted": offers_exhausted,
    })


def _cs_in_flight(ctx: DashboardContext) -> Optional[Dict[str, Any]]:
    db = ctx.db

    def items():
        r = db.execute(
            select(
                func.count().filter(ShipItem.status == ShipItemStatusEnum.STARTED).label("started"),
                func.count().filter(ShipItem.status == ShipItemStatusEnum.PICKED_UP).label("picked"),
                func.count(distinct(ShipItem.ship_id)).filter(ShipItem.status == ShipItemStatusEnum.PICKED_UP).label("ships"),
            ).where(ShipItem.deleted == false(), ShipItem.status.in_(TRIP_ITEM_STATUSES))
        ).one()
        return {"awaiting_pickup": _int(r.started), "in_transit": _int(r.picked), "ships_in_transit": _int(r.ships)}

    def gps_offline():
        threshold = ctx.now - timedelta(minutes=_gps_offline_minutes())
        trucks = (
            select(distinct(ShipItem.truck_id).label("truck_id"))
            .where(ShipItem.deleted == false(), ShipItem.status.in_(TRIP_ITEM_STATUSES), ShipItem.truck_id.isnot(None))
            .subquery("t")
        )
        offline = or_(TruckTrackingState.last_gps_time.is_(None), TruckTrackingState.last_gps_time < threshold)
        r = db.execute(
            select(func.count().label("on_trip"), func.count().filter(offline).label("offline"))
            .select_from(trucks)
            .outerjoin(TruckTrackingState, TruckTrackingState.truck_id == trucks.c.truck_id)
        ).one()
        return {"trucks_on_trip": _int(r.on_trip), "offline": _int(r.offline),
                "offline_after_minutes": _gps_offline_minutes()}

    return _section(ctx, "in_flight", {
        "items": items,
        "late": lambda: _late_items_block(ctx),
        "eta_late": lambda: _eta_late_block(ctx),
        "open_alerts": lambda: _open_alerts_block(ctx),
        "gps_offline": gps_offline,
    })


def _cs_money(ctx: DashboardContext) -> Optional[Dict[str, Any]]:
    db = ctx.db

    def gmv():
        acc = ShipItem.status.in_(ACCEPTED_ITEM_STATUSES)
        r = db.execute(
            select(
                func.count().label("n"),
                func.count(distinct(ShipItem.ship_id)).label("ships"),
                func.sum(ShipItem.computed_price).label("freight"),
                func.sum(ShipItem.returning_price).label("returning"),
            ).where(ShipItem.deleted == false(), acc, ctx.in_period(ShipItem.created_at))
        ).one()
        return {"items": _int(r.n), "ships": _int(r.ships), "gmv": _money(r.freight),
                "returning_fees": _money(r.returning), "currency": "ETB"}

    def commission():
        in_p = ctx.in_period(Payment.created_at)
        r = db.execute(
            select(
                func.count().filter(in_p).label("n"),
                func.sum(Payment.total).filter(in_p).label("billed"),
                func.sum(Payment.vat).filter(in_p).label("vat"),
                func.count().filter(and_(in_p, Payment.paid == true())).label("paid_n"),
                func.sum(Payment.total).filter(and_(in_p, Payment.paid == true())).label("collected"),
                func.sum(Payment.total).filter(Payment.paid == false()).label("outstanding_all"),
            ).where(Payment.deleted == false(), or_(in_p, Payment.paid == false()))
        ).one()
        billed, collected = _money(r.billed), _money(r.collected)
        return {
            "billed_count": _int(r.n),
            "billed_amount": billed,           # incl. VAT
            "billed_vat": _money(r.vat),
            "collected_count": _int(r.paid_n),
            "collected_amount": collected,
            "uncollected_amount": billed - collected,
            "collection_rate": round(float(collected / billed), 4) if billed else None,
            "outstanding_all_time": _money(r.outstanding_all),
        }

    def payouts():
        sent_in = and_(Payout.status == PayoutStatusEnum.SENT, ctx.in_period(Payout.sent_at))
        failed_in = and_(Payout.status == PayoutStatusEnum.FAILED, ctx.in_period(Payout.failed_at))
        pending = Payout.status == PayoutStatusEnum.PENDING
        r = db.execute(
            select(
                func.count().filter(sent_in).label("sent_n"),
                func.sum(Payout.amount).filter(sent_in).label("sent_amt"),
                func.sum(Payout.amount).filter(and_(sent_in, Payout.purpose == PayoutPurposeEnum.SETTLEMENT)).label("settle"),
                func.sum(Payout.amount).filter(and_(sent_in, Payout.purpose == PayoutPurposeEnum.FUEL_ADVANCE)).label("fuel"),
                func.count().filter(pending).label("pen_n"),
                func.sum(Payout.amount).filter(pending).label("pen_amt"),
                func.count().filter(failed_in).label("fail_n"),
            ).where(Payout.deleted == false(), or_(sent_in, failed_in, pending))
        ).one()
        return {
            "sent_count": _int(r.sent_n),
            "sent_amount": _money(r.sent_amt),
            "sent_settlement_amount": _money(r.settle),
            "sent_fuel_advance_amount": _money(r.fuel),
            "pending_count": _int(r.pen_n),
            "pending_amount": _money(r.pen_amt),
            "failed_in_period_count": _int(r.fail_n),
        }

    def payout_sla():
        sla = _payout_sla_hours()
        hours = _epoch_hours(TransporterPayable.paid_at, TransporterPayable.delivered_at)
        paid_in = and_(TransporterPayable.status == PayableStatusEnum.PAID, ctx.in_period(TransporterPayable.paid_at))
        unpaid_breach = and_(
            TransporterPayable.status.in_(UNPAID_PAYABLE_STATUSES),
            _epoch_hours(func.now(), TransporterPayable.delivered_at) > sla,
        )
        r = db.execute(
            select(
                func.count().filter(paid_in).label("n"),
                func.avg(hours).filter(paid_in).label("avg_h"),
                _median(hours).filter(paid_in).label("med_h"),
                func.count().filter(and_(paid_in, hours <= sla)).label("hits"),
                func.count().filter(unpaid_breach).label("breaching"),
            ).where(TransporterPayable.deleted == false(),
                    or_(paid_in, TransporterPayable.status.in_(UNPAID_PAYABLE_STATUSES)))
        ).one()
        return {
            "sla_hours": sla,
            "paid_count": _int(r.n),
            "avg_delivered_to_paid_hours": _hours(r.avg_h),
            "median_delivered_to_paid_hours": _hours(r.med_h),
            "sla_hit_count": _int(r.hits),
            "sla_hit_rate": _rate(r.hits, r.n),
            "unpaid_past_sla_count": _int(r.breaching),
        }

    return _section(ctx, "money", {
        "gmv": gmv,
        "commission": commission,
        "payables": lambda: _payables_block(ctx),
        "payouts": payouts,
        "payout_sla": payout_sla,
        "shipper_invoices": lambda: _invoices_block(ctx),
        "fuel_advances": lambda: _fuel_advances_block(ctx),
    })


def _cs_operations(ctx: DashboardContext) -> Optional[Dict[str, Any]]:
    db = ctx.db

    def price_lead_time():
        # Ship status changes recorded in audit_log.changes = {"status": [old, new], ...}
        # explicit -> / ->> operators (jsonb subscripts need PostgreSQL 14+)
        new_status = func.lower(cast(AuditLog.changes, JSONB).op("->")("status").op("->>")(1))
        lookback = ctx.start - timedelta(days=30)
        per_ship = (
            select(
                AuditLog.record_id.label("ship_id"),
                func.min(AuditLog.created_at).filter(new_status == ShipStatusEnum.PRICE_REQUESTED.value).label("requested"),
                func.min(AuditLog.created_at).filter(new_status == ShipStatusEnum.PRICED.value).label("priced"),
            )
            .where(AuditLog.table_name == Ship.__tablename__, AuditLog.created_at >= lookback,
                   AuditLog.created_at < ctx.end,
                   new_status.in_([ShipStatusEnum.PRICE_REQUESTED.value, ShipStatusEnum.PRICED.value]))
            .group_by(AuditLog.record_id)
            .subquery("lead")
        )
        hours = _epoch_hours(per_ship.c.priced, per_ship.c.requested)
        ok = and_(per_ship.c.priced >= ctx.start, per_ship.c.requested.isnot(None),
                  per_ship.c.priced >= per_ship.c.requested)
        r = db.execute(
            select(
                func.count().filter(ok).label("n"),
                func.avg(hours).filter(ok).label("avg_h"),
                _median(hours).filter(ok).label("med_h"),
            ).select_from(per_ship)
        ).one()
        return {"priced_ships": _int(r.n), "avg_hours": _hours(r.avg_h), "median_hours": _hours(r.med_h),
                "source": "audit_log"}

    def auto_offers():
        in_p = ctx.in_period(LoadOffer.created_at)
        st = LoadOffer.status
        accept_h = _epoch_hours(LoadOffer.responded_at, LoadOffer.created_at)
        accepted = st == LoadOfferStatusEnum.ACCEPTED
        r = db.execute(
            select(
                func.count().label("n"),
                func.count(distinct(LoadOffer.group_key)).label("groups"),
                func.count(distinct(LoadOffer.group_key)).filter(accepted).label("groups_won"),
                func.count().filter(accepted).label("acc"),
                func.count().filter(st == LoadOfferStatusEnum.DECLINED).label("dec"),
                func.count().filter(st == LoadOfferStatusEnum.EXPIRED).label("exp"),
                func.count().filter(st == LoadOfferStatusEnum.OFFERED).label("open"),
                _median(accept_h).filter(and_(accepted, LoadOffer.responded_at.isnot(None))).label("med_h"),
                func.avg(accept_h).filter(and_(accepted, LoadOffer.responded_at.isnot(None))).label("avg_h"),
            ).where(LoadOffer.deleted == false(), in_p)
        ).one()
        return {
            "offers": _int(r.n),
            "accepted": _int(r.acc),
            "declined": _int(r.dec),
            "expired": _int(r.exp),
            "open": _int(r.open),
            "offer_acceptance_rate": _rate(r.acc, r.n),
            "load_groups": _int(r.groups),
            "load_groups_accepted": _int(r.groups_won),
            "load_acceptance_rate": _rate(r.groups_won, r.groups),
            "median_minutes_to_accept": round(float(r.med_h) * 60, 1) if r.med_h is not None else None,
            "avg_minutes_to_accept": round(float(r.avg_h) * 60, 1) if r.avg_h is not None else None,
        }

    def truck_utilisation():
        active = Truck.status == TruckStatusEnum.ACTIVE
        r = db.execute(
            select(
                func.count().label("total"),
                func.count().filter(active).label("active"),
                func.count().filter(and_(active, Truck.assigend == true())).label("assigned"),
            ).where(Truck.deleted == false())
        ).one()
        on_trip = db.execute(
            select(func.count(distinct(ShipItem.truck_id)))
            .where(ShipItem.deleted == false(), ShipItem.status.in_(TRIP_ITEM_STATUSES), ShipItem.truck_id.isnot(None))
        ).scalar()
        return {
            "total_trucks": _int(r.total),
            "active_trucks": _int(r.active),
            "assigned_trucks": _int(r.assigned),
            "trucks_on_trip": _int(on_trip),
            "utilisation": _rate(r.assigned, r.active),
        }

    return _section(ctx, "operations", {
        "on_time": lambda: _on_time_block(ctx),
        "transit_by_route": lambda: _transit_by_route_block(ctx),
        "price_lead_time": price_lead_time,
        "auto_offers": auto_offers,
        "truck_utilisation": truck_utilisation,
        "demurrage": lambda: _demurrage_block(ctx),
        "customs": lambda: _customs_block(ctx),
    })


def _cs_time_series(ctx: DashboardContext) -> Optional[List[Dict[str, Any]]]:
    db = ctx.db

    def series(col, value, *where):
        day = _local_day(col)
        return db.execute(
            select(day.label("day"), value.label("v")).where(ctx.in_period(col), *where).group_by(day).order_by(day)
        ).all()

    created = _fill_series(ctx, _block(ctx, "time_series.ships_created", lambda: series(
        Ship.created_at, func.count(), Ship.deleted == false())), money=False)
    delivered = _fill_series(ctx, _block(ctx, "time_series.items_delivered", lambda: series(
        ShipmentMilestone.occurred_at, func.count(distinct(ShipmentMilestone.ship_item_id)),
        ShipmentMilestone.deleted == false(), ShipmentMilestone.type == MilestoneTypeEnum.DELIVERED)), money=False)
    gmv = _fill_series(ctx, _block(ctx, "time_series.gmv", lambda: series(
        ShipItem.created_at, func.sum(ShipItem.computed_price),
        ShipItem.deleted == false(), ShipItem.status.in_(ACCEPTED_ITEM_STATUSES))), money=True)
    commission = _fill_series(ctx, _block(ctx, "time_series.commission_billed", lambda: series(
        Payment.created_at, func.sum(Payment.total), Payment.deleted == false())), money=True)
    collected = _fill_series(ctx, _block(ctx, "time_series.commission_collected", lambda: series(
        Payment.updated_at, func.sum(Payment.total), Payment.deleted == false(), Payment.paid == true())), money=True)

    parts = (created, delivered, gmv, commission, collected)
    if all(p is None for p in parts):
        return None

    def val(p, d, zero):
        return None if p is None else p.get(d, zero)

    out = []
    d = ctx.date_from
    while d <= ctx.date_to:
        out.append({
            "date": d,
            "ships_created": val(created, d, 0),
            "items_delivered": val(delivered, d, 0),
            "gmv": val(gmv, d, ZERO),
            "commission_billed": val(commission, d, ZERO),
            "commission_collected": val(collected, d, ZERO),
        })
        d += timedelta(days=1)
    return out


def _cs_top(ctx: DashboardContext) -> Optional[Dict[str, Any]]:
    db = ctx.db
    n = dashboard_settings.top_n

    def top_shippers():
        in_p = and_(Ship.deleted == false(), ctx.in_period(Ship.created_at))
        ships = (
            select(Ship.organization_id.label("org_id"), func.count().label("ships"))
            .where(in_p).group_by(Ship.organization_id).subquery("s")
        )
        conts = (
            select(Ship.organization_id.label("org_id"), func.count(Container.id).label("containers"))
            .join(Container, and_(Container.ship_id == Ship.id, Container.deleted == false()))
            .where(in_p).group_by(Ship.organization_id).subquery("c")
        )
        gmv = (
            select(Ship.organization_id.label("org_id"), func.count(ShipItem.id).label("n_items"),
                   func.sum(ShipItem.computed_price).label("gmv"))
            .join(ShipItem, and_(ShipItem.ship_id == Ship.id, ShipItem.deleted == false(),
                                 ShipItem.status.in_(ACCEPTED_ITEM_STATUSES)))
            .where(in_p).group_by(Ship.organization_id).subquery("v")
        )
        rows = db.execute(
            select(Organization.id, Organization.name, ships.c.ships, conts.c.containers, gmv.c.n_items, gmv.c.gmv)
            .join(ships, ships.c.org_id == Organization.id)
            .outerjoin(conts, conts.c.org_id == Organization.id)
            .outerjoin(gmv, gmv.c.org_id == Organization.id)
            .order_by(ships.c.ships.desc(), func.coalesce(gmv.c.gmv, 0).desc())
            .limit(n)
        ).all()
        return [{"organization_id": r.id, "name": r.name, "ships": _int(r.ships), "containers": _int(r.containers),
                 "accepted_items": _int(r.n_items), "gmv": _money(r.gmv)} for r in rows]

    def _per_transporter():
        d = _delivery_subquery(ctx)
        return (
            select(ShipItem.transporter_id.label("org_id"), func.count().label("delivered"),
                   func.count().filter(_on_time_expr(d.c.delivered_at)).label("on_time"))
            .select_from(d)
            .join(ShipItem, ShipItem.id == d.c.ship_item_id)
            .join(Ship, Ship.id == ShipItem.ship_id)
            .group_by(ShipItem.transporter_id)
            .subquery("p")
        )

    def _row(r, with_rating: bool):
        return {
            "organization_id": r.id, "name": r.name, "delivered_items": _int(r.delivered),
            "on_time_rate": _rate(r.on_time, r.delivered),
            "avg_rating": round(float(r.avg_rating), 2) if with_rating and r.avg_rating is not None else None,
            "ratings": _int(r.ratings) if with_rating else 0,
        }

    def top_transporters():
        p = _per_transporter()
        rat = (
            select(Rating.ratee_organization_id.label("org_id"), func.avg(Rating.stars).label("avg_rating"),
                   func.count().label("ratings"))
            .where(Rating.deleted == false(), Rating.rater_role == RaterRoleEnum.SHIPPER)
            .group_by(Rating.ratee_organization_id)
            .subquery("r")
        )
        rows = db.execute(
            select(Organization.id, Organization.name, p.c.delivered, p.c.on_time, rat.c.avg_rating, rat.c.ratings)
            .join(p, p.c.org_id == Organization.id)
            .outerjoin(rat, rat.c.org_id == Organization.id)
            .order_by(p.c.delivered.desc(), p.c.on_time.desc())
            .limit(n)
        ).all()
        return [_row(r, True) for r in rows]

    def top_transporters_no_rating():
        p = _per_transporter()
        rows = db.execute(
            select(Organization.id, Organization.name, p.c.delivered, p.c.on_time)
            .join(p, p.c.org_id == Organization.id)
            .order_by(p.c.delivered.desc(), p.c.on_time.desc())
            .limit(n)
        ).all()
        return [_row(r, False) for r in rows]

    out = {
        "shippers": _block(ctx, "top.shippers", top_shippers),
        "transporters": _block_with_fallback(ctx, "top.transporters", top_transporters, top_transporters_no_rating),
    }
    return None if all(v is None for v in out.values()) else out


def _cs_compute(db: Session, date_from: date, date_to: date) -> Dict[str, Any]:
    ctx = DashboardContext.build(db, date_from, date_to)
    try:
        result = {
            "period": ctx.period(),
            "pipeline": _cs_pipeline(ctx),
            "in_flight": _cs_in_flight(ctx),
            "money": _cs_money(ctx),
            "operations": _cs_operations(ctx),
            "time_series": _cs_time_series(ctx),
            "top": _cs_top(ctx),
        }
    finally:
        db.rollback()  # read-only; release the snapshot
    result["errors"] = ctx.errors
    return result


def cs_dashboard(db: Session, date_from: date, date_to: date) -> Dict[str, Any]:
    return cache.get_or_compute(("cs", None, date_from, date_to), lambda: _cs_compute(db, date_from, date_to))


# ---------------------------------------------------------------------------
# Shipper dashboard
# ---------------------------------------------------------------------------
def _shipper_compute(db: Session, org_id: int, date_from: date, date_to: date) -> Dict[str, Any]:
    ctx = DashboardContext.build(db, date_from, date_to)
    mine = and_(Ship.deleted == false(), Ship.organization_id == org_id)

    def shipments():
        by_status = _status_counts(ctx, Ship.status, mine)
        r = db.execute(
            select(
                func.count().filter(ctx.in_period(Ship.created_at)).label("created"),
                func.count().filter(and_(Ship.status == ShipStatusEnum.COMPLETED,
                                         ctx.in_period(Ship.updated_at))).label("completed"),
            ).where(mine)
        ).one()
        return {"by_status": by_status, "total": sum(x["count"] for x in by_status),
                "created_in_period": _int(r.created), "completed_in_period": _int(r.completed)}

    def items_by_status():
        return _status_counts(ctx, ShipItem.status, ShipItem.deleted == false(),
                              ShipItem.ship_id.in_(select(Ship.id).where(mine)))

    def _in_transit_query(with_eta: bool):
        cols = [ShipItem.id, Ship.id.label("ship_id"), Ship.tracking_number, Ship.origin, Ship.destination,
                Ship.delivery_date, ShipItem.status]
        q = select(*cols)
        if with_eta:
            q = q.add_columns(ShipItemEta.eta, ShipItemEta.remaining_km)
        q = (q.select_from(ShipItem).join(Ship, Ship.id == ShipItem.ship_id)
             .where(mine, ShipItem.deleted == false(), ShipItem.status.in_(TRIP_ITEM_STATUSES)))
        if with_eta:
            q = q.outerjoin(ShipItemEta, and_(ShipItemEta.ship_item_id == ShipItem.id, ShipItemEta.deleted == false()))
        rows = db.execute(q.order_by(Ship.delivery_date, ShipItem.id).limit(dashboard_settings.in_transit_list_limit)).all()
        out = []
        for r in rows:
            eta = r.eta if with_eta else None
            out.append({
                "ship_item_id": r.id, "ship_id": r.ship_id, "tracking_number": r.tracking_number,
                "origin": _ev(r.origin), "destination": _ev(r.destination), "status": _ev(r.status),
                "delivery_date": r.delivery_date, "eta": eta,
                "remaining_km": round(float(r.remaining_km), 1) if with_eta and r.remaining_km is not None else None,
                "late": bool((r.delivery_date is not None and r.delivery_date < ctx.now)
                             or (eta is not None and r.delivery_date is not None and eta > r.delivery_date)),
            })
        return out

    def spend():
        acc = and_(ShipItem.deleted == false(), ShipItem.status.in_(ACCEPTED_ITEM_STATUSES),
                   ctx.in_period(ShipItem.created_at))
        r = db.execute(
            select(func.count().label("n"), func.sum(ShipItem.computed_price).label("freight"),
                   func.sum(ShipItem.returning_price).label("ret"))
            .join(Ship, Ship.id == ShipItem.ship_id).where(mine, acc)
        ).one()
        freight, ret = _money(r.freight), _money(r.ret)
        return {"accepted_items": _int(r.n), "freight": freight, "returning_fees": ret, "total": freight + ret,
                "currency": "ETB"}

    def delivered():
        on_time = _on_time_block(ctx, ship_org_id=org_id)
        return on_time

    try:
        result = {
            "period": ctx.period(),
            "shipments": _section(ctx, "shipments", {
                "ships": shipments,
                "items_by_status": items_by_status,
            }),
            "in_transit": _block_with_fallback(ctx, "in_transit", lambda: _in_transit_query(True),
                                               lambda: _in_transit_query(False)),
            "late": _section(ctx, "late", {
                "past_delivery_date": lambda: _late_items_block(ctx, ship_org_id=org_id),
                "eta": lambda: _eta_late_block(ctx, ship_org_id=org_id),
            }),
            "delivered": _block(ctx, "delivered", delivered),
            "spend": _block(ctx, "spend", spend),
            "invoices": _block(ctx, "invoices", lambda: _invoices_block(ctx, shipper_org_id=org_id)),
            "demurrage": _block(ctx, "demurrage", lambda: _demurrage_block(ctx, ship_org_id=org_id)),
            "customs": _block(ctx, "customs", lambda: _customs_block(ctx, ship_org_id=org_id)),
            "transit_by_route": _block(ctx, "transit_by_route", lambda: _transit_by_route_block(ctx, ship_org_id=org_id)),
        }
    finally:
        db.rollback()
    result["errors"] = ctx.errors
    return result


def shipper_dashboard(db: Session, org_id: int, date_from: date, date_to: date) -> Dict[str, Any]:
    return cache.get_or_compute(("shipper", org_id, date_from, date_to),
                                lambda: _shipper_compute(db, org_id, date_from, date_to))


# ---------------------------------------------------------------------------
# Transporter dashboard
# ---------------------------------------------------------------------------
def _transporter_compute(db: Session, org_id: int, date_from: date, date_to: date) -> Dict[str, Any]:
    ctx = DashboardContext.build(db, date_from, date_to)

    def trips():
        st = ShipItem.status
        r = db.execute(
            select(
                func.count().filter(st == ShipItemStatusEnum.ACCEPTED_BY_SHIPPER).label("unpaid"),
                func.count().filter(st == ShipItemStatusEnum.STARTED).label("started"),
                func.count().filter(st == ShipItemStatusEnum.PICKED_UP).label("picked"),
                func.count().filter(and_(st.in_(TRIP_ITEM_STATUSES), ShipItem.truck_id.is_(None))).label("no_truck"),
            ).where(ShipItem.deleted == false(), ShipItem.transporter_id == org_id, st.in_(OPEN_ITEM_STATUSES))
        ).one()
        return {"awaiting_commission_payment": _int(r.unpaid), "awaiting_pickup": _int(r.started),
                "in_transit": _int(r.picked), "active_trips": _int(r.started) + _int(r.picked),
                "without_truck": _int(r.no_truck)}

    def trucks():
        active = Truck.status == TruckStatusEnum.ACTIVE
        r = db.execute(
            select(
                func.count().label("total"),
                func.count().filter(active).label("active"),
                func.count().filter(and_(active, Truck.assigend == true())).label("assigned"),
            ).where(Truck.deleted == false(), Truck.organization_id == org_id)
        ).one()
        by_status = _status_counts(ctx, Truck.status, Truck.deleted == false(), Truck.organization_id == org_id)
        return {"total": _int(r.total), "active": _int(r.active), "assigned": _int(r.assigned),
                "free": _int(r.active) - _int(r.assigned), "utilisation": _rate(r.assigned, r.active),
                "by_status": by_status}

    def offers():
        mine = and_(LoadOffer.deleted == false(), LoadOffer.transporter_id == org_id)
        is_open = and_(LoadOffer.status == LoadOfferStatusEnum.OFFERED, LoadOffer.expires_at > ctx.now)
        in_p = ctx.in_period(LoadOffer.created_at)
        r = db.execute(
            select(
                func.count().filter(is_open).label("open_n"),
                func.sum(LoadOffer.offered_price).filter(is_open).label("open_amt"),
                func.min(LoadOffer.expires_at).filter(is_open).label("next_exp"),
                func.count().filter(in_p).label("recv"),
                func.count().filter(and_(in_p, LoadOffer.status == LoadOfferStatusEnum.ACCEPTED)).label("acc"),
                func.count().filter(and_(in_p, LoadOffer.status == LoadOfferStatusEnum.DECLINED)).label("dec"),
                func.count().filter(and_(in_p, LoadOffer.status == LoadOfferStatusEnum.EXPIRED)).label("exp"),
            ).where(mine, or_(is_open, in_p))
        ).one()
        return {"open_count": _int(r.open_n), "open_value": _money(r.open_amt), "next_expires_at": r.next_exp,
                "received_in_period": _int(r.recv), "accepted_in_period": _int(r.acc),
                "declined_in_period": _int(r.dec), "expired_in_period": _int(r.exp),
                "acceptance_rate": _rate(r.acc, r.recv)}

    def next_payout():
        ready = and_(TransporterPayable.status == PayableStatusEnum.APPROVED, TransporterPayable.payout_id.is_(None))
        pending = TransporterPayable.status == PayableStatusEnum.PENDING
        r = db.execute(
            select(
                func.count().filter(ready).label("n"),
                func.sum(TransporterPayable.net_amount).filter(ready).label("amt"),
                func.min(TransporterPayable.due_at).filter(or_(ready, pending)).label("due"),
                func.sum(TransporterPayable.net_amount).filter(pending).label("pending_amt"),
            ).where(TransporterPayable.deleted == false(), TransporterPayable.organization_id == org_id,
                    or_(ready, pending))
        ).one()
        return {"approved_payables": _int(r.n), "estimated_amount": _money(r.amt),
                "awaiting_approval_amount": _money(r.pending_amt), "earliest_due_at": r.due,
                "sla_hours": _payout_sla_hours()}

    def compliance():
        horizon = ctx.now + timedelta(days=dashboard_settings.compliance_expiry_days)
        base = and_(ComplianceItem.deleted == false(), ComplianceItem.organization_id == org_id,
                    ComplianceItem.expires_at < horizon)
        rows = db.execute(
            select(ComplianceItem.item_type,
                   func.count().filter(ComplianceItem.expires_at < ctx.now).label("expired"),
                   func.count().filter(ComplianceItem.expires_at >= ctx.now).label("expiring"))
            .where(base).group_by(ComplianceItem.item_type).order_by(ComplianceItem.item_type)
        ).all()
        soonest = db.execute(
            select(ComplianceItem.id, ComplianceItem.entity_type, ComplianceItem.entity_id, ComplianceItem.item_type,
                   ComplianceItem.title, ComplianceItem.expires_at)
            .where(base, ComplianceItem.expires_at >= ctx.now)
            .order_by(ComplianceItem.expires_at).limit(dashboard_settings.top_n)
        ).all()
        return {
            "window_days": dashboard_settings.compliance_expiry_days,
            "expired": sum(_int(r.expired) for r in rows),
            "expiring": sum(_int(r.expiring) for r in rows),
            "by_type": [{"key": _ev(r.item_type), "expired": _int(r.expired), "expiring": _int(r.expiring)} for r in rows],
            "soonest": [{"id": r.id, "entity_type": _ev(r.entity_type), "entity_id": r.entity_id,
                         "item_type": _ev(r.item_type), "title": r.title, "expires_at": r.expires_at} for r in soonest],
        }

    def driver_scores():
        mine = and_(DriverTripScore.deleted == false(), DriverTripScore.transporter_id == org_id,
                    ctx.in_period(DriverTripScore.computed_at))
        r = db.execute(
            select(
                func.count().label("trips"),
                func.count(distinct(DriverTripScore.driver_id)).label("drivers"),
                func.avg(DriverTripScore.score).label("avg"),
                func.min(DriverTripScore.score).label("min"),
                func.max(DriverTripScore.score).label("max"),
                func.sum(DriverTripScore.total_km).label("km"),
                func.count().filter(DriverTripScore.on_time == true()).label("on_time"),
                func.count().filter(DriverTripScore.on_time.isnot(None)).label("judged"),
            ).where(mine)
        ).one()
        per_driver_avg = func.avg(DriverTripScore.score)
        lowest = db.execute(
            select(DriverTripScore.driver_id, per_driver_avg.label("avg"), func.count().label("trips"))
            .where(mine).group_by(DriverTripScore.driver_id).order_by(per_driver_avg.asc())
            .limit(dashboard_settings.top_n)
        ).all()
        return {
            "trips_scored": _int(r.trips), "drivers": _int(r.drivers),
            "avg_score": round(float(r.avg), 1) if r.avg is not None else None,
            "min_score": round(float(r.min), 1) if r.min is not None else None,
            "max_score": round(float(r.max), 1) if r.max is not None else None,
            "total_km": round(float(r.km), 1) if r.km is not None else 0.0,
            "on_time_rate": _rate(r.on_time, r.judged),
            "lowest_drivers": [{"driver_id": x.driver_id, "avg_score": round(float(x.avg), 1) if x.avg is not None else None,
                                "trips": _int(x.trips)} for x in lowest],
        }

    def ratings():
        rows = db.execute(
            select(Rating.stars, func.count().label("n"))
            .where(Rating.deleted == false(), Rating.ratee_organization_id == org_id)
            .group_by(Rating.stars).order_by(Rating.stars)
        ).all()
        total = sum(_int(r.n) for r in rows)
        stars_sum = sum(_int(r.stars) * _int(r.n) for r in rows)
        in_p = db.execute(
            select(func.count().label("n"), func.avg(Rating.stars).label("avg"))
            .where(Rating.deleted == false(), Rating.ratee_organization_id == org_id, ctx.in_period(Rating.created_at))
        ).one()
        return {
            "count": total,
            "avg_stars": round(stars_sum / total, 2) if total else None,
            "distribution": [{"stars": _int(r.stars), "count": _int(r.n)} for r in rows],
            "in_period_count": _int(in_p.n),
            "in_period_avg_stars": round(float(in_p.avg), 2) if in_p.avg is not None else None,
        }

    try:
        result = {
            "period": ctx.period(),
            "trips": _block(ctx, "trips", trips),
            "trucks": _block(ctx, "trucks", trucks),
            "offers": _block(ctx, "offers", offers),
            "earnings": _block(ctx, "earnings", lambda: _payables_block(ctx, transporter_id=org_id)),
            "next_payout": _block(ctx, "next_payout", next_payout),
            "fuel_advances": _block(ctx, "fuel_advances", lambda: _fuel_advances_block(ctx, transporter_id=org_id)),
            "open_alerts": _block(ctx, "open_alerts", lambda: _open_alerts_block(ctx, transporter_id=org_id)),
            "on_time": _block(ctx, "on_time", lambda: _on_time_block(ctx, transporter_id=org_id)),
            "compliance": _block(ctx, "compliance", compliance),
            "driver_scores": _block(ctx, "driver_scores", driver_scores),
            "ratings": _block(ctx, "ratings", ratings),
        }
    finally:
        db.rollback()
    result["errors"] = ctx.errors
    return result


def transporter_dashboard(db: Session, org_id: int, date_from: date, date_to: date) -> Dict[str, Any]:
    return cache.get_or_compute(("transporter", org_id, date_from, date_to),
                                lambda: _transporter_compute(db, org_id, date_from, date_to))


# ---------------------------------------------------------------------------
# CSV export
# ---------------------------------------------------------------------------
_ROW_LABEL_KEYS = ("route", "key", "currency", "date", "organization_id")


def _flatten(prefix: str, value: Any, out: List[Tuple[str, Any]]) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _flatten(f"{prefix}.{k}" if prefix else str(k), v, out)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            label = str(i)
            if isinstance(item, dict):
                label = next((str(item[k]) for k in _ROW_LABEL_KEYS if k in item and item[k] is not None), label)
                item = {k: v for k, v in item.items() if k not in ("route",)}
            _flatten(f"{prefix}[{label}]", item, out)
    else:
        out.append((prefix, value))


def cs_export_csv(db: Session, section: str, date_from: date, date_to: date) -> str:
    data = cs_dashboard(db, date_from, date_to)
    rows: List[Tuple[str, Any]] = []
    _flatten("", data.get(section) or {}, rows)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["section", "metric", "value", "date_from", "date_to"])
    for metric, value in rows:
        if isinstance(value, datetime):
            value = value.isoformat()
        w.writerow([section, metric, "" if value is None else value, date_from.isoformat(), date_to.isoformat()])
    for err in data.get("errors") or []:
        if err.startswith(section + "."):
            w.writerow([section, "error", err, date_from.isoformat(), date_to.isoformat()])
    return buf.getvalue()
