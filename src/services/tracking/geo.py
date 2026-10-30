"""Small, dependency-free geometry helpers (no shapely in this project)."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from typing import List, Optional, Sequence, Tuple

from src.core.settings.tracking_settings import tracking_settings

EARTH_RADIUS_KM = 6371.0088

LatLng = Tuple[float, float]  # (latitude, longitude)


def haversine_km(a: LatLng, b: LatLng) -> float:
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(h)))


def point_wkt(lat: float, lng: float) -> str:
    return f"POINT({lng} {lat})"


def polygon_wkt(coords: Sequence[LatLng]) -> str:
    """coords as (lat, lng); ring is closed automatically."""
    ring = list(coords)
    if ring[0] != ring[-1]:
        ring.append(ring[0])
    return "POLYGON((" + ", ".join(f"{lng} {lat}" for lat, lng in ring) + "))"


def polygon_centroid(coords: Sequence[LatLng]) -> LatLng:
    """Planar centroid of a small polygon (fine at geofence scale)."""
    ring = list(coords)
    if ring[0] != ring[-1]:
        ring.append(ring[0])
    area = cx = cy = 0.0
    for (y0, x0), (y1, x1) in zip(ring, ring[1:]):
        cross = x0 * y1 - x1 * y0
        area += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    if abs(area) < 1e-12:
        lats = [p[0] for p in ring[:-1]]
        lngs = [p[1] for p in ring[:-1]]
        return sum(lats) / len(lats), sum(lngs) / len(lngs)
    area *= 0.5
    return cy / (6 * area), cx / (6 * area)


def line_wkt(paths: Sequence[Sequence[LatLng]]) -> Optional[str]:
    """LINESTRING / MULTILINESTRING WKT from one or more paths of (lat, lng)."""
    paths = [p for p in paths if len(p) >= 2]
    if not paths:
        return None
    parts = ["(" + ", ".join(f"{lng} {lat}" for lat, lng in p) + ")" for p in paths]
    if len(parts) == 1:
        return "LINESTRING" + parts[0]
    return "MULTILINESTRING(" + ", ".join(parts) + ")"


# ---------------------------------------------------------------------------
# Distance along a polyline (local equirectangular projection; good to ~1% here)
# ---------------------------------------------------------------------------

def _to_xy(p: LatLng, lat0: float) -> Tuple[float, float]:
    k = math.pi / 180 * EARTH_RADIUS_KM
    return p[1] * k * math.cos(math.radians(lat0)), p[0] * k


@dataclass
class Projection:
    along_km: float       # distance from the start of the polyline to the projected point
    offset_km: float      # perpendicular distance from the polyline
    segment_index: int    # index i of segment (v[i], v[i+1])


def project_on_polyline(p: LatLng, vertices: Sequence[LatLng]) -> Optional[Projection]:
    if len(vertices) < 2:
        return None
    lat0 = sum(v[0] for v in vertices) / len(vertices)
    px, py = _to_xy(p, lat0)
    best: Optional[Projection] = None
    along = 0.0
    for i in range(len(vertices) - 1):
        ax, ay = _to_xy(vertices[i], lat0)
        bx, by = _to_xy(vertices[i + 1], lat0)
        dx, dy = bx - ax, by - ay
        seg_len = math.hypot(dx, dy)
        t = 0.0 if seg_len == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (seg_len ** 2)))
        qx, qy = ax + t * dx, ay + t * dy
        off = math.hypot(px - qx, py - qy)
        if best is None or off < best.offset_km:
            best = Projection(along_km=along + t * seg_len, offset_km=off, segment_index=i)
        along += seg_len
    return best


def polyline_length_km(vertices: Sequence[LatLng]) -> float:
    return sum(haversine_km(a, b) for a, b in zip(vertices, vertices[1:]))


# ---------------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------------

def local_tz() -> tzinfo:
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(tracking_settings.local_timezone)
    except Exception:  # no tz database (e.g. Windows without tzdata): Ethiopia has no DST
        return timezone(timedelta(hours=tracking_settings.local_utc_offset_hours))


def is_night(ts: datetime) -> bool:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    hour = ts.astimezone(local_tz()).hour
    start, end = tracking_settings.night_start_hour, tracking_settings.night_end_hour
    if start <= end:
        return start <= hour < end
    return hour >= start or hour < end


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_aware(ts: Optional[datetime]) -> Optional[datetime]:
    if ts is None:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def speed_kmh(raw_speed: Optional[float]) -> Optional[float]:
    if raw_speed is None:
        return None
    return float(raw_speed) * tracking_settings.speed_to_kmh


def median(values: List[float]) -> Optional[float]:
    if not values:
        return None
    s = sorted(values)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2
