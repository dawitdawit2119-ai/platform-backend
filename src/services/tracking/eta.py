"""ETA prediction for ship items on the road."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from src.core.settings.tracking_settings import tracking_settings
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.tracking import EtaMethodEnum, MilestoneSourceEnum, MilestoneTypeEnum
from src.models.models import LocationLog
from src.models.tracking import ShipItemEta, ShipmentMilestone
from src.services.tracking.geo import (
    LatLng,
    as_aware,
    haversine_km,
    project_on_polyline,
    speed_kmh,
    utcnow,
)
from src.services.tracking.geofences import GeofenceCatalog, RoutePath, build_route_path, load_catalog


_MISSING: Any = object()  # "not provided" (query it) vs None ("no recent speed available")


@dataclass
class SegmentHistory:
    travel: Dict[Tuple[int, int], Tuple[float, int]] = field(default_factory=dict)  # (from_gf, to_gf) -> (median s, n)
    dwell: Dict[int, Tuple[float, int]] = field(default_factory=dict)               # gf -> (median s, n)


@dataclass
class TruckPosition:
    lat: float
    lng: float
    gps_time: datetime


@dataclass
class EtaResult:
    eta: datetime
    method: EtaMethodEnum
    confidence: float
    remaining_km: float
    speed_kmh: float
    details: Dict[str, Any]


# ---------------------------------------------------------------------------
# Inputs (bulk, once per pipeline run)
# ---------------------------------------------------------------------------

def load_segment_history(db: Session, now: Optional[datetime] = None) -> SegmentHistory:
    """Median travel time between consecutive geofences and median dwell inside them, from past GPS milestones."""
    now = now or utcnow()
    since = now - timedelta(days=tracking_settings.eta_history_days)
    m = ShipmentMilestone
    window = dict(partition_by=m.ship_item_id, order_by=(m.occurred_at, m.id))
    sub = (
        select(
            m.geofence_id.label("gf"),
            m.type.label("type"),
            m.occurred_at.label("at"),
            func.lead(m.geofence_id).over(**window).label("next_gf"),
            func.lead(m.type).over(**window).label("next_type"),
            func.lead(m.occurred_at).over(**window).label("next_at"),
        )
        .where(
            m.source == MilestoneSourceEnum.GPS,
            m.type.in_([MilestoneTypeEnum.ENTERED, MilestoneTypeEnum.EXITED]),
            m.geofence_id.is_not(None),
            m.occurred_at >= since,
            m.deleted.is_(False),
        )
        .subquery()
    )
    seconds = func.extract("epoch", sub.c.next_at - sub.c.at)
    median = func.percentile_cont(0.5).within_group(seconds)

    hist = SegmentHistory()
    travel_rows = db.execute(
        select(sub.c.gf, sub.c.next_gf, median.label("med"), func.count().label("n"))
        .where(sub.c.type == MilestoneTypeEnum.EXITED, sub.c.next_type == MilestoneTypeEnum.ENTERED, sub.c.next_gf != sub.c.gf)
        .group_by(sub.c.gf, sub.c.next_gf)
    ).all()
    for r in travel_rows:
        if r.n >= tracking_settings.eta_min_history_samples:
            hist.travel[(r.gf, r.next_gf)] = (float(r.med), int(r.n))

    dwell_rows = db.execute(
        select(sub.c.gf, median.label("med"), func.count().label("n"))
        .where(sub.c.type == MilestoneTypeEnum.ENTERED, sub.c.next_type == MilestoneTypeEnum.EXITED, sub.c.next_gf == sub.c.gf)
        .group_by(sub.c.gf)
    ).all()
    for r in dwell_rows:
        if r.n >= tracking_settings.eta_min_history_samples:
            hist.dwell[r.gf] = (float(r.med), int(r.n))
    return hist


def load_recent_speeds(db: Session, truck_ids: List[int], now: Optional[datetime] = None) -> Dict[int, Tuple[float, int]]:
    """
    Recent *effective* speed per truck (path distance / elapsed time over the last N points in the window,
    so short stops are included). Returns {truck_id: (km/h, points)}; trucks without enough data are absent.
    One bounded query for all trucks.
    """
    if not truck_ids:
        return {}
    now = now or utcnow()
    ll = LocationLog
    rn = func.row_number().over(partition_by=ll.truck_id, order_by=(ll.gps_time.desc(), ll.id.desc())).label("rn")
    sub = (
        select(ll.truck_id, ll.latitude, ll.longitude, ll.gps_time, ll.speed, rn)
        .where(
            ll.truck_id.in_(truck_ids),
            ll.gps_time >= now - timedelta(minutes=tracking_settings.eta_recent_window_minutes),
            ll.deleted.is_(False),
        )
        .subquery()
    )
    rows = db.execute(
        select(sub.c.truck_id, sub.c.latitude, sub.c.longitude, sub.c.gps_time, sub.c.speed)
        .where(sub.c.rn <= tracking_settings.eta_recent_points)
        .order_by(sub.c.truck_id, sub.c.gps_time)
    ).all()
    by_truck: Dict[int, list] = {}
    for r in rows:
        by_truck.setdefault(r.truck_id, []).append(r)
    out: Dict[int, Tuple[float, int]] = {}
    for truck_id, pts in by_truck.items():
        if len(pts) < 2:
            continue
        dist = sum(haversine_km((a.latitude, a.longitude), (b.latitude, b.longitude)) for a, b in zip(pts, pts[1:]))
        hours = (as_aware(pts[-1].gps_time) - as_aware(pts[0].gps_time)).total_seconds() / 3600
        if hours >= 0.25 and dist >= 1.0:
            out[truck_id] = (dist / hours, len(pts))
        else:
            moving = [speed_kmh(p.speed) for p in pts if p.speed and speed_kmh(p.speed) > tracking_settings.stationary_speed_kmh]
            if len(moving) >= 3:
                out[truck_id] = (sum(moving) / len(moving), len(pts))
    return out


def _latest_position(db: Session, truck_id: int) -> Optional[TruckPosition]:
    row = db.execute(
        select(LocationLog.latitude, LocationLog.longitude, LocationLog.gps_time)
        .where(LocationLog.truck_id == truck_id, LocationLog.deleted.is_(False))
        .order_by(LocationLog.gps_time.desc(), LocationLog.id.desc())
        .limit(1)
    ).first()
    return TruckPosition(row.latitude, row.longitude, as_aware(row.gps_time)) if row else None


# ---------------------------------------------------------------------------
# Estimation
# ---------------------------------------------------------------------------

def _clamp_speed(v: float) -> float:
    return max(tracking_settings.eta_min_effective_speed_kmh, min(tracking_settings.eta_max_effective_speed_kmh, v))


def estimate_eta(
    db: Session,
    ship_item,
    *,
    catalog: Optional[GeofenceCatalog] = None,
    position: Optional[TruckPosition] = None,
    history: Optional[SegmentHistory] = None,
    recent_speed: Optional[Tuple[float, int]] = _MISSING,
    route: Optional[RoutePath] = None,
    now: Optional[datetime] = None,
) -> Optional[EtaResult]:
    """
    ETA for one ship item (ORM ShipItem with .ship loaded, or anything with the same attributes).

    remaining distance: along the corridor polyline from the current GPS position to the destination
                        (x road_winding_factor); for items not yet picked up, current -> origin -> destination.
    speed:              recent effective speed of the truck (last N logs), clamped; else default corridor speed.
    history:            for the geofences still ahead, median past travel time between consecutive geofences
                        and median dwell inside them replace distance/speed where samples exist.
    Pass the optional bulk inputs from the pipeline; anything missing is queried.
    """
    now = now or utcnow()
    ship = ship_item.ship
    s = tracking_settings
    catalog = catalog or load_catalog(db)
    route = route or build_route_path(catalog, ship.origin, ship.destination)
    if route is None:
        return None
    if position is None and ship_item.truck_id:
        position = _latest_position(db, ship_item.truck_id)
    if history is None:
        history = load_segment_history(db, now)
    if recent_speed is _MISSING:
        recent_speed = (load_recent_speeds(db, [ship_item.truck_id], now).get(ship_item.truck_id)
                        if ship_item.truck_id else None)

    speed = _clamp_speed(recent_speed[0]) if recent_speed else s.default_corridor_speed_kmh
    method = EtaMethodEnum.RECENT_SPEED if recent_speed else EtaMethodEnum.DEFAULT_SPEED
    confidence = 0.55 if recent_speed else 0.25
    details: Dict[str, Any] = {"speed_source": method.value}

    verts = route.vertices
    route_len = sum(haversine_km(a, b) for a, b in zip(verts, verts[1:]))

    # --- no GPS yet: from origin at the later of now / pickup date ---
    if position is None:
        start = max(now, as_aware(ship.pickup_date) or now)
        remaining = route_len * s.road_winding_factor
        hours = remaining / s.default_corridor_speed_kmh
        return EtaResult(start + timedelta(hours=hours), EtaMethodEnum.DEFAULT_SPEED, 0.15, round(remaining, 1),
                         s.default_corridor_speed_kmh, {"reason": "no_gps_position"})

    here: LatLng = (position.lat, position.lng)
    staleness_h = max(0.0, (now - position.gps_time).total_seconds() / 3600)
    details["position_age_minutes"] = round(staleness_h * 60, 1)

    if ship_item.status == ShipItemStatusEnum.STARTED:
        # Not loaded yet: drive to origin first, then the whole route
        to_origin = haversine_km(here, verts[0]) * s.off_corridor_winding_factor
        remaining = to_origin + route_len * s.road_winding_factor
        total_h = remaining / speed
        details["leg"] = "to_origin_then_route"
    else:
        proj = project_on_polyline(here, verts)
        along_left = max(0.0, route_len - proj.along_km)
        remaining = along_left * s.road_winding_factor + proj.offset_km * s.off_corridor_winding_factor
        total_h = remaining / speed
        details["offset_from_corridor_km"] = round(proj.offset_km, 1)

        # Historical segments for the geofences still ahead
        ahead_idx = [i for i in range(proj.segment_index + 1, len(verts)) if route.geofence_ids[i]]
        if ahead_idx and (history.travel or history.dwell):
            first = ahead_idx[0]
            # current position -> first geofence ahead, at live speed
            to_first = (proj.offset_km * s.off_corridor_winding_factor
                        + max(0.0, _along_to_vertex(verts, first) - proj.along_km) * s.road_winding_factor)
            hours = to_first / speed
            pairs = list(zip(ahead_idx, ahead_idx[1:]))
            covered = 0
            for a, b in pairs:
                ga, gb = route.geofence_ids[a], route.geofence_ids[b]
                hit = history.travel.get((ga, gb))
                if hit:
                    hours += hit[0] / 3600
                    covered += 1
                else:
                    seg_km = (_along_to_vertex(verts, b) - _along_to_vertex(verts, a)) * s.road_winding_factor
                    hours += seg_km / speed
                # dwell in intermediate geofence b (not the final one)
                if b != ahead_idx[-1] and gb in history.dwell:
                    hours += history.dwell[gb][0] / 3600
            last = ahead_idx[-1]
            tail_km = max(0.0, route_len - _along_to_vertex(verts, last)) * s.road_winding_factor
            hours += tail_km / speed
            coverage = covered / len(pairs) if pairs else 0.0
            if pairs and coverage >= 0.5:
                total_h = hours
                method = EtaMethodEnum.HISTORICAL
                confidence = 0.5 + 0.4 * coverage
                details["history_coverage"] = round(coverage, 2)

    if staleness_h > 1:
        confidence -= min(0.3, 0.1 * staleness_h)
    confidence = round(max(0.05, min(0.95, confidence)), 2)

    return EtaResult(
        eta=now + timedelta(hours=total_h),
        method=method,
        confidence=confidence,
        remaining_km=round(remaining, 1),
        speed_kmh=round(speed, 1),
        details=details,
    )


def _along_to_vertex(verts: List[LatLng], idx: int) -> float:
    return sum(haversine_km(a, b) for a, b in zip(verts[:idx], verts[1:idx + 1]))


def store_eta(db: Session, ship_item_id: int, ship_id: int, result: EtaResult, now: Optional[datetime] = None) -> None:
    """Upsert the latest ETA (set-based, no ORM flush)."""
    now = now or utcnow()
    values = dict(
        ship_item_id=ship_item_id, ship_id=ship_id, eta=result.eta, computed_at=now, method=result.method,
        confidence=result.confidence, remaining_km=result.remaining_km, speed_kmh=result.speed_kmh,
        details=result.details, deleted=False,
    )
    stmt = pg_insert(ShipItemEta).values(**values)
    stmt = stmt.on_conflict_do_update(
        index_elements=[ShipItemEta.ship_item_id],
        set_={k: stmt.excluded[k] for k in ("eta", "computed_at", "method", "confidence", "remaining_km", "speed_kmh", "details")}
        | {"updated_at": func.now()},
    )
    db.execute(stmt)
