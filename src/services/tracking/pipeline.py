"""
GPS post-processing pipeline. Runs right after the GPS tracker inserts LocationLog rows.

Bounded and set-based:
  * only trucks assigned to active ship items (item started / picked_up, ship in an active status)
  * only LocationLog rows after the per-truck cursor (truck_tracking_state.last_location_log_id),
    at most `max_points_per_truck_per_run` per truck (the rest is picked up next run)
  * one SQL query returns the new points with their geofence (LATERAL) and the corridor check
    (ST_DWithin on geography); milestones / state / ETAs are written with multi-row upserts.

Returns the notification SQS messages; the caller publishes them after this commits.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from src.core.app_logging import logger
from src.core.settings.tracking_settings import tracking_settings
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.tracking import (
    AlertSeverityEnum,
    MilestoneSourceEnum,
    MilestoneTypeEnum,
    TruckAlertTypeEnum,
)
from src.domain.ship_status import ACTIVE_SHIP_STATUSES
from src.models.models import Ship, ShipItem, Truck
from src.models.tracking import ShipItemEta, ShipmentMilestone, TruckTrackingState
from src.services.tracking.alerts import ActiveItem, AlertBook, alert_notification, milestone_notification
from src.services.tracking.eta import (
    TruckPosition,
    estimate_eta,
    load_recent_speeds,
    load_segment_history,
    store_eta,
)
from src.services.tracking.geo import as_aware, haversine_km, is_night, speed_kmh, utcnow
from src.services.tracking.geofences import GeofenceCatalog, RoutePath, build_route_path, load_catalog

ACTIVE_ITEM_STATUSES = [ShipItemStatusEnum.STARTED, ShipItemStatusEnum.PICKED_UP]
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

_POINTS_SQL = text("""
WITH v AS (
    SELECT u.truck_id, u.cursor_id, u.since_ts, u.shipper_org_id,
           CASE WHEN u.corridor_wkt IS NULL THEN NULL ELSE ST_GeogFromText(u.corridor_wkt) END AS corridor
    FROM unnest(
        CAST(:truck_ids AS bigint[]),
        CAST(:cursors AS bigint[]),
        CAST(:sinces AS timestamptz[]),
        CAST(:orgs AS bigint[]),
        CAST(:wkts AS text[])
    ) AS u(truck_id, cursor_id, since_ts, shipper_org_id, corridor_wkt)
),
pts AS (
    SELECT ll.id, ll.truck_id, ll.latitude, ll.longitude, ll.speed, ll.is_moving, ll.gps_time, ll.coords,
           v.shipper_org_id, v.corridor,
           row_number() OVER (PARTITION BY ll.truck_id ORDER BY ll.id) AS rn
    FROM v
    JOIN location_log ll
      ON ll.truck_id = v.truck_id
     AND ll.id > v.cursor_id
     AND ll.gps_time >= v.since_ts
     AND ll.deleted = false
),
lim AS (
    SELECT * FROM pts WHERE rn <= :max_points
)
SELECT p.id, p.truck_id, p.latitude, p.longitude, p.speed, p.is_moving, p.gps_time,
       gf.id AS geofence_id,
       CASE WHEN p.corridor IS NULL THEN NULL
            ELSE ST_DWithin(p.coords::geography, p.corridor, :deviation_m) END AS on_corridor,
       CASE WHEN p.corridor IS NULL OR ST_DWithin(p.coords::geography, p.corridor, :deviation_m) THEN NULL
            ELSE ST_Distance(p.coords::geography, p.corridor) END AS corridor_distance_m
FROM lim p
LEFT JOIN LATERAL (
    SELECT g.id
    FROM geofence g
    WHERE g.active = true AND g.deleted = false
      AND (g.organization_id IS NULL OR g.organization_id = p.shipper_org_id)
      AND (
            (g.area IS NOT NULL AND ST_Intersects(g.area, p.coords))
         OR (g.area IS NULL AND g.radius_m IS NOT NULL
             AND ST_DWithin(g.center::geography, p.coords::geography, g.radius_m))
      )
    ORDER BY (g.organization_id IS NULL), ST_Distance(g.center::geography, p.coords::geography)
    LIMIT 1
) gf ON true
ORDER BY p.truck_id, p.gps_time, p.id
""")

_STATE_COLUMNS = (
    "ship_item_id", "last_location_log_id", "last_gps_time", "last_latitude", "last_longitude",
    "current_geofence_id", "geofence_entered_at", "outside_count", "outside_since", "outside_latitude",
    "outside_longitude", "stationary_since", "stationary_latitude", "stationary_longitude",
    "stationary_in_geofence", "off_corridor_count", "off_corridor_since", "trip_started_at",
)

# Latest GPS time per truck (index ix_location_log_truck_id_gps_time: one backward index probe per truck)
_LAST_GPS_SQL = text("""
SELECT t.truck_id,
       (SELECT max(ll.gps_time) FROM location_log ll
         WHERE ll.truck_id = t.truck_id AND ll.deleted = false) AS last_gps_time
FROM unnest(CAST(:truck_ids AS bigint[])) AS t(truck_id)
""")


@dataclass
class _State:
    truck_id: int
    ship_item_id: Optional[int] = None
    last_location_log_id: int = 0
    last_gps_time: Optional[datetime] = None
    last_latitude: Optional[float] = None
    last_longitude: Optional[float] = None
    current_geofence_id: Optional[int] = None
    geofence_entered_at: Optional[datetime] = None
    outside_count: int = 0
    outside_since: Optional[datetime] = None
    outside_latitude: Optional[float] = None
    outside_longitude: Optional[float] = None
    stationary_since: Optional[datetime] = None
    stationary_latitude: Optional[float] = None
    stationary_longitude: Optional[float] = None
    stationary_in_geofence: bool = False
    off_corridor_count: int = 0
    off_corridor_since: Optional[datetime] = None
    trip_started_at: Optional[datetime] = None

    def as_row(self) -> Dict[str, Any]:
        return {"truck_id": self.truck_id, **{c: getattr(self, c) for c in _STATE_COLUMNS}}

    def reset_trip(self, ship_item_id: int) -> None:
        cursor = self.last_location_log_id
        self.__init__(truck_id=self.truck_id)  # type: ignore[misc]
        self.ship_item_id = ship_item_id
        self.last_location_log_id = cursor


@dataclass
class _RunContext:
    db: Session
    now: datetime
    catalog: GeofenceCatalog
    alerts: AlertBook
    milestones: List[Dict[str, Any]] = field(default_factory=list)
    messages: List[dict] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def load_active_items(db: Session) -> List[ActiveItem]:
    rows = db.execute(
        select(
            ShipItem.id, ShipItem.ship_id, ShipItem.truck_id, ShipItem.driver_id, ShipItem.transporter_id,
            ShipItem.status, Ship.organization_id, Ship.tracking_number, Ship.delivery_date, Ship.origin, Ship.destination,
            Truck.plate_number,
        )
        .join(Ship, Ship.id == ShipItem.ship_id)
        .outerjoin(Truck, Truck.id == ShipItem.truck_id)
        .where(
            ShipItem.status.in_(ACTIVE_ITEM_STATUSES),
            ShipItem.truck_id.is_not(None),
            ShipItem.deleted.is_(False),
            Ship.deleted.is_(False),
            Ship.status.in_(ACTIVE_SHIP_STATUSES),
        )
    ).all()
    return [
        ActiveItem(
            ship_item_id=r.id, ship_id=r.ship_id, truck_id=r.truck_id, driver_id=r.driver_id,
            transporter_id=r.transporter_id, shipper_org_id=r.organization_id, tracking_number=r.tracking_number,
            status=r.status, delivery_date=as_aware(r.delivery_date), origin=r.origin, destination=r.destination,
            plate_number=r.plate_number,
        )
        for r in rows
    ]


def _load_states(db: Session, truck_ids: List[int]) -> Dict[int, _State]:
    rows = db.execute(select(TruckTrackingState).where(TruckTrackingState.truck_id.in_(truck_ids))).scalars().all()
    out: Dict[int, _State] = {}
    for r in rows:
        st = _State(truck_id=r.truck_id)
        for c in _STATE_COLUMNS:
            val = getattr(r, c)
            setattr(st, c, as_aware(val) if isinstance(val, datetime) else val)
        out[r.truck_id] = st
    # States are plain values from here on; don't let the ORM track them
    for r in rows:
        db.expunge(r)
    return out


# ---------------------------------------------------------------------------
# Per-point processing
# ---------------------------------------------------------------------------

def _record_milestone(ctx: _RunContext, items: List[ActiveItem], mtype: MilestoneTypeEnum, geofence_id: int,
                      at: datetime, lat: Optional[float], lng: Optional[float], log_id: Optional[int]) -> None:
    for it in items:
        ctx.milestones.append(dict(
            ship_id=it.ship_id, ship_item_id=it.ship_item_id, truck_id=it.truck_id, geofence_id=geofence_id,
            type=mtype, source=MilestoneSourceEnum.GPS, occurred_at=at, latitude=lat, longitude=lng,
            location_log_id=log_id, deleted=False,
        ))


def _raise(ctx: _RunContext, items: List[ActiveItem], atype: TruckAlertTypeEnum, severity: AlertSeverityEnum,
           at: datetime, lat: Optional[float], lng: Optional[float], details: Dict[str, Any]) -> None:
    for it in items:
        alert_id = ctx.alerts.raise_alert(it, atype, severity, at, lat, lng, details)
        if alert_id:
            ctx.messages.extend(alert_notification(it, atype, alert_id, {**details, "latitude": lat, "longitude": lng}))


def _resolve(ctx: _RunContext, items: List[ActiveItem], atype: TruckAlertTypeEnum, at: datetime) -> None:
    for it in items:
        ctx.alerts.resolve(it.ship_item_id, atype, at)


def _process_point(ctx: _RunContext, st: _State, items: List[ActiveItem], p, check_deviation: bool) -> None:
    s = tracking_settings
    t = as_aware(p.gps_time)
    gf = p.geofence_id

    # --- Geofence enter / exit (exit needs N consecutive outside points: GPS jitter at the edge) ---
    cur = st.current_geofence_id
    if gf is not None:
        if cur is not None and gf != cur:
            _record_milestone(ctx, items, MilestoneTypeEnum.EXITED, cur, t, p.latitude, p.longitude, p.id)
        if gf != cur:
            _record_milestone(ctx, items, MilestoneTypeEnum.ENTERED, gf, t, p.latitude, p.longitude, p.id)
            st.current_geofence_id = gf
            st.geofence_entered_at = t
        st.outside_count, st.outside_since, st.outside_latitude, st.outside_longitude = 0, None, None, None
    elif cur is not None:
        if st.outside_count == 0:
            st.outside_since, st.outside_latitude, st.outside_longitude = t, p.latitude, p.longitude
        st.outside_count += 1
        if st.outside_count >= s.geofence_exit_confirm_points:
            _record_milestone(ctx, items, MilestoneTypeEnum.EXITED, cur, st.outside_since,
                              st.outside_latitude, st.outside_longitude, None)
            st.current_geofence_id = None
            st.geofence_entered_at = None
            st.outside_count, st.outside_since, st.outside_latitude, st.outside_longitude = 0, None, None, None

    # --- Stops ---
    v = speed_kmh(p.speed)
    stationary = (v < s.stationary_speed_kmh) if v is not None else (not p.is_moving)
    if stationary and st.stationary_since is not None and st.stationary_latitude is not None:
        if haversine_km((st.stationary_latitude, st.stationary_longitude), (p.latitude, p.longitude)) * 1000 > s.stationary_drift_m:
            stationary = False  # crept away from the stop anchor: treat as moving

    if stationary:
        if st.stationary_since is None:
            st.stationary_since = t
            st.stationary_latitude, st.stationary_longitude = p.latitude, p.longitude
            st.stationary_in_geofence = gf is not None
        else:
            st.stationary_in_geofence = st.stationary_in_geofence or gf is not None
        minutes = (t - st.stationary_since).total_seconds() / 60
        if not st.stationary_in_geofence:
            details = {"stopped_since": st.stationary_since.isoformat(), "stopped_minutes": round(minutes)}
            if minutes >= s.unusual_stop_minutes:
                sev = AlertSeverityEnum.HIGH if minutes >= 3 * s.unusual_stop_minutes else AlertSeverityEnum.MEDIUM
                _raise(ctx, items, TruckAlertTypeEnum.UNUSUAL_STOP, sev, st.stationary_since,
                       st.stationary_latitude, st.stationary_longitude, details)
            if minutes >= s.night_stop_min_minutes and (is_night(t) or is_night(st.stationary_since)):
                _raise(ctx, items, TruckAlertTypeEnum.NIGHT_STOP, AlertSeverityEnum.HIGH, st.stationary_since,
                       st.stationary_latitude, st.stationary_longitude, details)
    else:
        if st.stationary_since is not None:
            _resolve(ctx, items, TruckAlertTypeEnum.UNUSUAL_STOP, t)
            _resolve(ctx, items, TruckAlertTypeEnum.NIGHT_STOP, t)
        st.stationary_since = None
        st.stationary_latitude = st.stationary_longitude = None
        st.stationary_in_geofence = False

    # --- Route deviation ---
    if check_deviation and p.on_corridor is not None:
        if p.on_corridor:
            if st.off_corridor_count:
                _resolve(ctx, items, TruckAlertTypeEnum.ROUTE_DEVIATION, t)
            st.off_corridor_count, st.off_corridor_since = 0, None
        else:
            st.off_corridor_count += 1
            st.off_corridor_since = st.off_corridor_since or t
            if st.off_corridor_count >= s.deviation_consecutive_points:
                dist_km = round((p.corridor_distance_m or 0) / 1000, 1)
                _raise(ctx, items, TruckAlertTypeEnum.ROUTE_DEVIATION, AlertSeverityEnum.HIGH, st.off_corridor_since,
                       p.latitude, p.longitude,
                       {"distance_from_corridor_km": dist_km, "off_corridor_points": st.off_corridor_count,
                        "threshold_km": s.deviation_distance_km})

    st.last_gps_time = t
    st.last_latitude, st.last_longitude = p.latitude, p.longitude


# ---------------------------------------------------------------------------
# GPS offline
# ---------------------------------------------------------------------------

@dataclass
class GpsOfflineCheck:
    offline: bool
    since: Optional[datetime]          # last GPS point, or trip start when nothing came since then
    never_reported: bool               # no point at all since the trip started
    minutes: float                     # minutes since the last point (or since trip start)


def gps_offline_status(now: datetime, last_gps: Optional[datetime], trip_started_at: Optional[datetime],
                       threshold_minutes: float) -> GpsOfflineCheck:
    """
    Pure decision. The clock starts at the later of the last GPS point and the trip start, so a
    freshly started item gets the full grace period and a truck that never reported since the
    trip started is caught too.
    """
    never = last_gps is None or (trip_started_at is not None and last_gps < trip_started_at)
    refs = [t for t in (last_gps, trip_started_at) if t is not None]
    if not refs:
        return GpsOfflineCheck(False, None, never, 0.0)
    ref = max(refs)
    since = trip_started_at if (never and trip_started_at is not None) else last_gps
    minutes = max((now - (last_gps or trip_started_at)).total_seconds() / 60, 0.0)
    offline = (now - ref).total_seconds() / 60 >= threshold_minutes
    return GpsOfflineCheck(offline, since or ref, never, minutes)


def _check_gps_offline(ctx: "_RunContext", by_truck: Dict[int, List[ActiveItem]], states: Dict[int, "_State"]) -> int:
    """Raise / resolve GPS_OFFLINE alerts for every active truck. Returns how many trucks are offline."""
    s = tracking_settings
    if not s.gps_offline_enabled or not by_truck:
        return 0
    truck_ids = list(by_truck)
    latest = {
        r.truck_id: as_aware(r.last_gps_time)
        for r in ctx.db.execute(_LAST_GPS_SQL, {"truck_ids": truck_ids}).all()
    }

    checks: Dict[int, GpsOfflineCheck] = {}
    for truck_id in truck_ids:
        st = states[truck_id]
        last = max([t for t in (latest.get(truck_id), st.last_gps_time) if t is not None], default=None)
        checks[truck_id] = gps_offline_status(ctx.now, last, st.trip_started_at, s.gps_offline_minutes)

    offline_ids = [t for t, c in checks.items() if c.offline]
    guard = s.gps_offline_outage_min_trucks
    if guard and len(truck_ids) >= guard and len(offline_ids) == len(truck_ids):
        logger.warning(f"tracking pipeline: all {len(truck_ids)} active trucks look offline; "
                       f"assuming a GPS provider / poller outage, no GPS_OFFLINE alerts raised")
        return len(offline_ids)

    for truck_id, check in checks.items():
        items = by_truck[truck_id]
        if check.offline:
            st = states[truck_id]
            sev = AlertSeverityEnum.HIGH if check.minutes >= s.gps_offline_high_minutes else AlertSeverityEnum.MEDIUM
            last = latest.get(truck_id)
            details = {
                "last_gps_time": last.isoformat() if last else None,
                "trip_started_at": st.trip_started_at.isoformat() if st.trip_started_at else None,
                "never_reported": check.never_reported,
                "minutes": round(check.minutes),
                "threshold_minutes": s.gps_offline_minutes,
            }
            lat, lng = (None, None) if check.never_reported else (st.last_latitude, st.last_longitude)
            _raise(ctx, items, TruckAlertTypeEnum.GPS_OFFLINE, sev, check.since or ctx.now, lat, lng, details)
        else:
            back_at = latest.get(truck_id) or ctx.now
            for it in items:
                if ctx.alerts.has_open(it.ship_item_id, TruckAlertTypeEnum.GPS_OFFLINE):
                    ctx.alerts.resolve(it.ship_item_id, TruckAlertTypeEnum.GPS_OFFLINE, back_at)
    return len(offline_ids)


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------

def _flush_milestones(ctx: _RunContext) -> list:
    if not ctx.milestones:
        return []
    stmt = (
        pg_insert(ShipmentMilestone)
        .values(ctx.milestones)
        .on_conflict_do_nothing(constraint="uq_shipment_milestone_event")
        .returning(ShipmentMilestone.ship_item_id, ShipmentMilestone.type, ShipmentMilestone.geofence_id,
                   ShipmentMilestone.occurred_at)
    )
    return ctx.db.execute(stmt).all()


def _upsert_states(db: Session, states: List[_State]) -> None:
    if not states:
        return
    stmt = pg_insert(TruckTrackingState).values([s.as_row() for s in states])
    stmt = stmt.on_conflict_do_update(
        index_elements=[TruckTrackingState.truck_id],
        set_={c: stmt.excluded[c] for c in _STATE_COLUMNS} | {"updated_at": text("now()")},
    )
    db.execute(stmt)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def process_new_locations(db: Session) -> List[dict]:
    """
    Process LocationLog rows inserted since the last run. Commits on success.
    Returns SQS notification messages to publish (after commit).
    """
    s = tracking_settings
    if not s.pipeline_enabled:
        return []
    now = utcnow()

    items = load_active_items(db)
    if not items:
        return []

    by_truck: Dict[int, List[ActiveItem]] = {}
    for it in sorted(items, key=lambda i: i.ship_item_id, reverse=True):
        by_truck.setdefault(it.truck_id, []).append(it)
    truck_ids = list(by_truck)

    catalog = load_catalog(db)
    states = _load_states(db, truck_ids)
    route_cache: Dict[Tuple[Any, Any], Optional[RoutePath]] = {}

    def route_for(it: ActiveItem) -> Optional[RoutePath]:
        key = (it.origin, it.destination)
        if key not in route_cache:
            route_cache[key] = build_route_path(catalog, it.origin, it.destination)
        return route_cache[key]

    cursors, sinces, orgs, wkts = [], [], [], []
    lookback_since = now - timedelta(minutes=s.initial_lookback_minutes)
    for truck_id in truck_ids:
        primary = by_truck[truck_id][0]
        st = states.get(truck_id)
        if st is None:
            st = states[truck_id] = _State(truck_id=truck_id, ship_item_id=primary.ship_item_id, trip_started_at=now)
            since = lookback_since
        elif st.ship_item_id != primary.ship_item_id:
            st.reset_trip(primary.ship_item_id)      # new trip: fresh detectors, keep cursor
            st.trip_started_at = now
            since = lookback_since
        else:
            since = _EPOCH
        if st.trip_started_at is None:               # rows created before trip_started_at existed
            st.trip_started_at = now
        route = route_for(primary)
        cursors.append(st.last_location_log_id or 0)
        sinces.append(since)
        orgs.append(primary.shipper_org_id)
        wkts.append(route.wkt if route else None)

    points = db.execute(_POINTS_SQL, {
        "truck_ids": truck_ids, "cursors": cursors, "sinces": sinces, "orgs": orgs, "wkts": wkts,
        "max_points": s.max_points_per_truck_per_run, "deviation_m": s.deviation_distance_km * 1000,
    }).all()

    points_by_truck: Dict[int, list] = {}
    for p in points:
        points_by_truck.setdefault(p.truck_id, []).append(p)

    ctx = _RunContext(db=db, now=now, catalog=catalog, alerts=AlertBook(db, [i.ship_item_id for i in items], now))

    touched: List[_State] = []
    last_positions: Dict[int, TruckPosition] = {}
    for truck_id, pts in points_by_truck.items():
        st = states[truck_id]
        truck_items = by_truck[truck_id]
        for p in pts:
            if st.last_gps_time is None or as_aware(p.gps_time) > st.last_gps_time:
                _process_point(ctx, st, truck_items, p, check_deviation=True)
            st.last_location_log_id = max(st.last_location_log_id or 0, p.id)
        touched.append(st)
        if st.last_gps_time is not None:
            last_positions[truck_id] = TruckPosition(st.last_latitude, st.last_longitude, st.last_gps_time)

    # Brand-new states without points still get a row (so their cursor/trip is remembered)
    for truck_id, st in states.items():
        if truck_id not in points_by_truck:
            touched.append(st)

    # --- Milestones (idempotent) + notifications for the rows actually inserted ---
    inserted = _flush_milestones(ctx)
    notify_types = set(s.milestone_notify_geofence_types)
    items_by_id = {i.ship_item_id: i for i in items}
    for row in inserted:
        gf = catalog.by_id.get(row.geofence_id)
        if gf and gf.type.value in notify_types and row.ship_item_id in items_by_id:
            ctx.messages.append(milestone_notification(items_by_id[row.ship_item_id], {
                "milestone": row.type.value, "geofence": gf.name, "geofence_type": gf.type.value,
                "occurred_at": as_aware(row.occurred_at).isoformat(),
            }))

    offline = _check_gps_offline(ctx, by_truck, states)

    _upsert_states(db, touched)

    # --- ETA for items whose truck reported new points; late check for every active item ---
    etas: Dict[int, datetime] = {}
    if last_positions:
        history = load_segment_history(db, now)
        speeds = load_recent_speeds(db, list(last_positions), now)
        for truck_id, pos in last_positions.items():
            for it in by_truck[truck_id]:
                result = estimate_eta(
                    db, _ItemView(it), catalog=catalog, position=pos, history=history,
                    recent_speed=speeds.get(truck_id), route=route_for(it), now=now,
                )
                if result:
                    store_eta(db, it.ship_item_id, it.ship_id, result, now)
                    etas[it.ship_item_id] = result.eta

    missing = [i.ship_item_id for i in items if i.ship_item_id not in etas]
    if missing:
        for r in db.execute(select(ShipItemEta.ship_item_id, ShipItemEta.eta).where(ShipItemEta.ship_item_id.in_(missing))).all():
            etas[r.ship_item_id] = as_aware(r.eta)

    grace = timedelta(hours=s.late_grace_hours)
    for it in items:
        if not it.delivery_date:
            continue
        deadline = it.delivery_date + grace
        eta = etas.get(it.ship_item_id)
        late = (eta is not None and eta > deadline) or now > deadline
        if late:
            hours_late = max(((eta or now) - it.delivery_date).total_seconds() / 3600, 0)
            sev = AlertSeverityEnum.HIGH if hours_late >= 24 else AlertSeverityEnum.MEDIUM
            details = {"eta": eta.isoformat() if eta else None, "delivery_date": it.delivery_date.isoformat(),
                       "hours_late": round(hours_late, 1)}
            alert_id = ctx.alerts.raise_alert(it, TruckAlertTypeEnum.LATE, sev, now, None, None, details)
            if alert_id:
                ctx.messages.extend(alert_notification(it, TruckAlertTypeEnum.LATE, alert_id, details))
        elif ctx.alerts.has_open(it.ship_item_id, TruckAlertTypeEnum.LATE):
            ctx.alerts.resolve(it.ship_item_id, TruckAlertTypeEnum.LATE, now)

    db.commit()
    logger.info(
        f"tracking pipeline: trucks={len(truck_ids)} points={len(points)} milestones={len(inserted)} "
        f"etas={len(last_positions)} gps_offline={offline} notifications={len(ctx.messages)}"
    )
    return ctx.messages


class _ItemView:
    """Adapter so estimate_eta can take an ActiveItem (it expects ship_item.ship.<field>)."""

    def __init__(self, it: ActiveItem):
        self.truck_id = it.truck_id
        self.status = it.status
        self.ship = _ShipView(it)


class _ShipView:
    def __init__(self, it: ActiveItem):
        self.origin = it.origin
        self.destination = it.destination
        self.pickup_date = None
        self.delivery_date = it.delivery_date
