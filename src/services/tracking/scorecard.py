"""Driver trip scorecards computed from LocationLog for one delivered ship item."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from src.core.app_logging import logger
from src.core.settings.tracking_settings import tracking_settings
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.tracking import MilestoneTypeEnum, TruckAlertTypeEnum
from src.models.models import LocationLog, Ship, ShipItem
from src.models.tracking import DriverTripScore, ShipmentMilestone, TruckAlert
from src.services.tracking.geo import as_aware, haversine_km, is_night, speed_kmh, utcnow

MAX_TRIP_DAYS = 21

_IN_GEOFENCE_SQL = text("""
SELECT u.idx,
       EXISTS (
         SELECT 1 FROM geofence g
         WHERE g.active = true AND g.deleted = false
           AND (g.organization_id IS NULL OR g.organization_id = :org_id)
           AND (
                 (g.area IS NOT NULL AND ST_Intersects(g.area, ST_SetSRID(ST_MakePoint(u.lng, u.lat), 4326)))
              OR (g.area IS NULL AND g.radius_m IS NOT NULL AND
                  ST_DWithin(g.center::geography, ST_SetSRID(ST_MakePoint(u.lng, u.lat), 4326)::geography, g.radius_m))
           )
       ) AS inside
FROM unnest(CAST(:idx AS int[]), CAST(:lats AS float8[]), CAST(:lngs AS float8[])) AS u(idx, lat, lng)
""")


def _trip_window(db: Session, item: ShipItem) -> Tuple[datetime, datetime, Optional[datetime]]:
    """(start, end, delivered_at)"""
    rows = db.execute(
        select(ShipmentMilestone.type, func.min(ShipmentMilestone.occurred_at), func.max(ShipmentMilestone.occurred_at))
        .where(ShipmentMilestone.ship_item_id == item.id, ShipmentMilestone.deleted.is_(False))
        .group_by(ShipmentMilestone.type)
    ).all()
    first = {r[0]: as_aware(r[1]) for r in rows}
    last = {r[0]: as_aware(r[2]) for r in rows}
    start = first.get(MilestoneTypeEnum.PICKED_UP) or (min(first.values()) if first else None) or as_aware(item.ship.pickup_date)
    delivered_at = last.get(MilestoneTypeEnum.DELIVERED)
    if delivered_at is None and item.status == ShipItemStatusEnum.DELIVERED:
        delivered_at = as_aware(item.updated_at)
    end = delivered_at or utcnow()
    if end - start > timedelta(days=MAX_TRIP_DAYS):
        start = end - timedelta(days=MAX_TRIP_DAYS)
    return start, end, delivered_at


def _score(metrics: Dict[str, Any]) -> float:
    s = tracking_settings
    penalty = (
        min(s.score_cap_speeding, s.score_penalty_speeding * metrics["speeding_events"])
        + min(s.score_cap_harsh, s.score_penalty_harsh * (metrics["harsh_braking_events"] + metrics["harsh_acceleration_events"]))
        + min(s.score_cap_long_stop, s.score_penalty_long_stop * metrics["long_unplanned_stops"])
        + min(s.score_cap_night_stop, s.score_penalty_night_stop * metrics["night_stops"])
        + min(s.score_cap_deviation, s.score_penalty_deviation * metrics["route_deviation_alerts"])
        + min(s.score_cap_late, s.score_penalty_late_per_hour * max(0.0, metrics.get("hours_late") or 0.0))
    )
    return round(max(0.0, min(100.0, 100.0 - penalty)), 1)


def compute_trip_score(db_session: Session, ship_item_id: int, commit: bool = True) -> Optional[DriverTripScore]:
    """
    Compute (or recompute) the driver's score for one trip and upsert driver_trip_score.
    The driver is ship_item.driver_id (kept on the item after delivery). Returns None when the item
    has no driver/truck. Bounded to one truck over the trip window (max 21 days).
    """
    db = db_session
    s = tracking_settings
    item: Optional[ShipItem] = db.get(ShipItem, ship_item_id)
    if item is None or item.deleted or not item.driver_id or not item.truck_id:
        return None
    ship: Ship = item.ship
    start, end, delivered_at = _trip_window(db, item)

    rows = db.execute(
        select(LocationLog.gps_time, LocationLog.latitude, LocationLog.longitude, LocationLog.speed, LocationLog.is_moving)
        .where(
            LocationLog.truck_id == item.truck_id,
            LocationLog.gps_time >= start,
            LocationLog.gps_time <= end,
            LocationLog.deleted.is_(False),
        )
        .order_by(LocationLog.gps_time, LocationLog.id)
    ).all()

    total_km = 0.0
    speeding_events = 0
    speeding_seconds = 0.0
    max_speed = 0.0
    harsh_brake = harsh_accel = 0
    in_speeding = False
    stops: List[Tuple[datetime, datetime, float, float]] = []   # (since, until, lat, lng)
    stop_since: Optional[datetime] = None
    stop_anchor: Optional[Tuple[float, float]] = None
    prev = None
    prev_t: Optional[datetime] = None

    for r in rows:
        t = as_aware(r.gps_time)
        v = speed_kmh(r.speed)
        if v is not None:
            max_speed = max(max_speed, v)
        if prev is not None:
            dt = (t - prev_t).total_seconds()
            if dt > 0:
                step = haversine_km((prev.latitude, prev.longitude), (r.latitude, r.longitude))
                if step / (dt / 3600) <= s.max_plausible_speed_kmh:
                    total_km += step
                pv = speed_kmh(prev.speed)
                if v is not None and pv is not None and dt <= s.harsh_max_gap_seconds:
                    rate = (v - pv) / dt
                    if rate <= -s.harsh_brake_kmh_per_s:
                        harsh_brake += 1
                    elif rate >= s.harsh_accel_kmh_per_s:
                        harsh_accel += 1
                if in_speeding:
                    speeding_seconds += dt
        speeding = v is not None and v > s.speed_limit_kmh
        if speeding and not in_speeding:
            speeding_events += 1
        in_speeding = speeding

        stationary = (v < s.stationary_speed_kmh) if v is not None else (not r.is_moving)
        if stationary and stop_anchor is not None and \
                haversine_km(stop_anchor, (r.latitude, r.longitude)) * 1000 > s.stationary_drift_m:
            stationary = False
        if stationary:
            if stop_since is None:
                stop_since, stop_anchor = t, (r.latitude, r.longitude)
        elif stop_since is not None:
            stops.append((stop_since, t, stop_anchor[0], stop_anchor[1]))
            stop_since, stop_anchor = None, None
        prev, prev_t = r, t
    if stop_since is not None and prev_t is not None:
        stops.append((stop_since, prev_t, stop_anchor[0], stop_anchor[1]))

    # Long stops / night stops outside every geofence (one SQL round trip)
    candidates = [st for st in stops if (st[1] - st[0]).total_seconds() / 60 >= min(s.long_stop_minutes, s.night_stop_min_minutes)]
    inside: Dict[int, bool] = {}
    if candidates:
        res = db.execute(_IN_GEOFENCE_SQL, {
            "org_id": ship.organization_id,
            "idx": list(range(len(candidates))),
            "lats": [c[2] for c in candidates],
            "lngs": [c[3] for c in candidates],
        }).all()
        inside = {r.idx: bool(r.inside) for r in res}
    long_unplanned = night_stops = 0
    for i, (since, until, _, _) in enumerate(candidates):
        if inside.get(i):
            continue
        minutes = (until - since).total_seconds() / 60
        if minutes >= s.long_stop_minutes:
            long_unplanned += 1
        if minutes >= s.night_stop_min_minutes and (is_night(since) or is_night(until)):
            night_stops += 1

    alert_counts = dict(db.execute(
        select(TruckAlert.type, func.count())
        .where(TruckAlert.ship_item_id == item.id, TruckAlert.deleted.is_(False))
        .group_by(TruckAlert.type)
    ).all())

    on_time: Optional[bool] = None
    hours_late: Optional[float] = None
    if delivered_at and ship.delivery_date:
        deadline = as_aware(ship.delivery_date) + timedelta(hours=s.on_time_grace_hours)
        on_time = delivered_at <= deadline
        hours_late = round(max(0.0, (delivered_at - deadline).total_seconds() / 3600), 1)

    metrics: Dict[str, Any] = {
        "points": len(rows),
        "total_km": round(total_km, 1),
        "max_speed_kmh": round(max_speed, 1),
        "speed_limit_kmh": s.speed_limit_kmh,
        "speeding_events": speeding_events,
        "speeding_minutes": round(speeding_seconds / 60, 1),
        "harsh_braking_events": harsh_brake,
        "harsh_acceleration_events": harsh_accel,
        "long_unplanned_stops": long_unplanned,
        "night_stops": night_stops,
        "route_deviation_alerts": int(alert_counts.get(TruckAlertTypeEnum.ROUTE_DEVIATION, 0)),
        "unusual_stop_alerts": int(alert_counts.get(TruckAlertTypeEnum.UNUSUAL_STOP, 0)),
        "on_time": on_time,
        "hours_late": hours_late,
        "duration_hours": round((end - start).total_seconds() / 3600, 1),
        "speed_unit": s.gps_speed_unit,
    }
    score = _score(metrics)
    now = utcnow()

    values = dict(
        ship_item_id=item.id, ship_id=item.ship_id, driver_id=item.driver_id, truck_id=item.truck_id,
        transporter_id=item.transporter_id, trip_started_at=start, trip_ended_at=end, total_km=round(total_km, 1),
        on_time=on_time, metrics=metrics, score=score, computed_at=now, deleted=False,
    )
    stmt = pg_insert(DriverTripScore).values(**values)
    stmt = stmt.on_conflict_do_update(
        index_elements=[DriverTripScore.ship_item_id],
        set_={k: stmt.excluded[k] for k in values if k not in ("ship_item_id", "deleted")} | {"updated_at": func.now()},
    ).returning(DriverTripScore.id)
    score_id = db.execute(stmt).scalar_one()
    if commit:
        db.commit()
    logger.info(f"driver scorecard: ship_item={item.id} driver={item.driver_id} score={score}")
    return db.get(DriverTripScore, score_id, populate_existing=True)
