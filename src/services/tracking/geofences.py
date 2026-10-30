"""Geofence seed data, lookups and corridor construction."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from geoalchemy2.elements import WKTElement
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.core.app_logging import logger
from src.core.location_utils import get_location_coordinates
from src.core.settings.tracking_settings import tracking_settings
from src.domain.enums.tracking import GeofenceTypeEnum
from src.models.tracking import Geofence
from src.services.tracking.geo import (
    LatLng,
    haversine_km,
    line_wkt,
    point_wkt,
    polygon_centroid,
    polygon_wkt,
    project_on_polyline,
)

# ---------------------------------------------------------------------------
# Default corridor geofences: Djibouti port -> Galafi -> Awash -> Modjo -> Addis.
# ALL COORDINATES ARE APPROXIMATE (town / facility centres from public maps) and are
# circles (centre + radius). CS should refine them, ideally with real polygons, via
# PATCH /cs/tracking/geofences/{id}. Checkpoints only shape the corridor line so the
# deviation check follows the road instead of a straight line between towns.
# ---------------------------------------------------------------------------
DEFAULT_GEOFENCES: List[dict] = [
    # code, name, type, lat, lng, radius_m
    dict(code="DJIBOUTI_PORT", name="Djibouti Port (incl. Doraleh)", type=GeofenceTypeEnum.PORT, lat=11.5920, lng=43.0950, radius_m=6000),
    dict(code="GRAND_BARA", name="Grand Bara (Djibouti N1)", type=GeofenceTypeEnum.CHECKPOINT, lat=11.3300, lng=42.7000, radius_m=3000),
    dict(code="YOBOKI", name="Yoboki (Djibouti N1)", type=GeofenceTypeEnum.CHECKPOINT, lat=11.4700, lng=42.1000, radius_m=3000),
    dict(code="GALAFI", name="Galafi border (Ethiopia-Djibouti)", type=GeofenceTypeEnum.BORDER, lat=11.7167, lng=41.8361, radius_m=2500),
    dict(code="DEWELE", name="Dewele border (alternative route)", type=GeofenceTypeEnum.BORDER, lat=11.0500, lng=42.6300, radius_m=2500),
    dict(code="SERDO", name="Serdo", type=GeofenceTypeEnum.CHECKPOINT, lat=11.9600, lng=41.3000, radius_m=3000),
    dict(code="SEMERA", name="Semera / Logia", type=GeofenceTypeEnum.CHECKPOINT, lat=11.7930, lng=41.0060, radius_m=5000),
    dict(code="MILLE", name="Mille", type=GeofenceTypeEnum.CHECKPOINT, lat=11.4170, lng=40.7590, radius_m=3000),
    dict(code="GEWANE", name="Gewane", type=GeofenceTypeEnum.CHECKPOINT, lat=10.1660, lng=40.6450, radius_m=3000),
    dict(code="AWASH", name="Awash", type=GeofenceTypeEnum.CHECKPOINT, lat=8.9870, lng=40.1630, radius_m=3000),
    dict(code="ADAMA", name="Adama", type=GeofenceTypeEnum.CHECKPOINT, lat=8.5400, lng=39.2700, radius_m=6000),
    dict(code="MODJO_DRY_PORT", name="Modjo dry port", type=GeofenceTypeEnum.DRY_PORT, lat=8.6050, lng=39.1150, radius_m=2500),
    dict(code="KALITY", name="Kality / Addis Ababa", type=GeofenceTypeEnum.DRY_PORT, lat=8.9150, lng=38.7650, radius_m=3000),
]


def seed_default_geofences(db: Session, commit: bool = True) -> int:
    """Insert the default corridor geofences that don't exist yet (matched by code). Returns inserted count."""
    existing = set(db.scalars(select(Geofence.code).where(Geofence.code.is_not(None))).all())
    inserted = 0
    for g in DEFAULT_GEOFENCES:
        if g["code"] in existing:
            continue
        db.add(Geofence(
            code=g["code"],
            name=g["name"],
            type=g["type"],
            center=WKTElement(point_wkt(g["lat"], g["lng"]), srid=4326),
            latitude=g["lat"],
            longitude=g["lng"],
            radius_m=g["radius_m"],
            organization_id=None,
            active=True,
            is_approximate=True,
            notes="Seeded default; coordinates are approximate",
        ))
        inserted += 1
    if commit:
        db.commit()
    else:
        db.flush()
    return inserted


def geometry_fields(
    center: Optional[LatLng],
    polygon: Optional[Sequence[LatLng]],
    radius_m: Optional[int],
) -> dict:
    """Column values for a geofence defined by a polygon or by centre + radius."""
    out: dict = {}
    if polygon:
        lat, lng = polygon_centroid(polygon)
        out["area"] = WKTElement(polygon_wkt(polygon), srid=4326)
        out["radius_m"] = radius_m
    else:
        lat, lng = center
        out["area"] = None
        out["radius_m"] = radius_m
    out["center"] = WKTElement(point_wkt(lat, lng), srid=4326)
    out["latitude"] = lat
    out["longitude"] = lng
    return out


# ---------------------------------------------------------------------------
# Lookups used by the pipeline (geofence table is tiny: load once per run)
# ---------------------------------------------------------------------------

@dataclass
class GeofenceInfo:
    id: int
    code: Optional[str]
    name: str
    type: GeofenceTypeEnum
    lat: float
    lng: float
    organization_id: Optional[int]


@dataclass
class GeofenceCatalog:
    by_id: Dict[int, GeofenceInfo] = field(default_factory=dict)
    by_code: Dict[str, GeofenceInfo] = field(default_factory=dict)

    def chain(self) -> List[GeofenceInfo]:
        """Ordered corridor geofences that exist and are active."""
        return [self.by_code[c] for c in tracking_settings.corridor_geofence_codes if c in self.by_code]


def load_catalog(db: Session) -> GeofenceCatalog:
    rows = db.execute(
        select(
            Geofence.id, Geofence.code, Geofence.name, Geofence.type,
            Geofence.latitude, Geofence.longitude, Geofence.organization_id,
        ).where(Geofence.active.is_(True), Geofence.deleted.is_(False))
    ).all()
    cat = GeofenceCatalog()
    for r in rows:
        info = GeofenceInfo(r.id, r.code, r.name, r.type, r.latitude, r.longitude, r.organization_id)
        cat.by_id[r.id] = info
        if r.code and r.organization_id is None:
            cat.by_code[r.code] = info
    return cat


# ---------------------------------------------------------------------------
# Route corridor for one shipment
# ---------------------------------------------------------------------------

@dataclass
class RoutePath:
    vertices: List[LatLng]                 # origin -> ... -> destination
    geofence_ids: List[Optional[int]]      # geofence id per vertex (None for origin/destination points)
    wkt: Optional[str]

    @property
    def destination(self) -> LatLng:
        return self.vertices[-1]


def _location_point(location) -> Optional[LatLng]:
    if location is None:
        return None
    try:
        name = location.name if hasattr(location, "name") else str(location)
        return get_location_coordinates(name)
    except ValueError:
        logger.warning(f"tracking: no coordinates configured for location {location!r}")
        return None


def build_route_path(catalog: GeofenceCatalog, origin, destination) -> Optional[RoutePath]:
    """
    Corridor polyline for a shipment: origin, the corridor geofences between the origin's and
    destination's projections (in travel direction), destination. Works for return trips too.
    Returns None when origin/destination coordinates are unknown.
    """
    o = _location_point(origin)
    d = _location_point(destination)
    if not o or not d:
        return None

    chain = catalog.chain()
    if len(chain) < 2:
        verts = [o, d]
        return RoutePath(verts, [None, None], line_wkt([verts]))

    chain_pts = [(g.lat, g.lng) for g in chain]
    po = project_on_polyline(o, chain_pts)
    pd = project_on_polyline(d, chain_pts)

    # cumulative distance of each chain vertex
    cum = [0.0]
    for a, b in zip(chain_pts, chain_pts[1:]):
        cum.append(cum[-1] + haversine_km(a, b))

    lo, hi = sorted((po.along_km, pd.along_km))
    # vertices strictly between the two projections (with a small margin so we don't
    # duplicate a vertex the origin/destination sits on)
    margin = 1.0
    inner = [i for i, s in enumerate(cum) if lo + margin < s < hi - margin]
    if po.along_km > pd.along_km:
        inner = list(reversed(inner))

    verts: List[LatLng] = [o] + [chain_pts[i] for i in inner] + [d]
    ids: List[Optional[int]] = [None] + [chain[i].id for i in inner] + [None]

    # Origin / destination that sit inside a corridor geofence get that geofence id
    for idx, pt in ((0, o), (len(verts) - 1, d)):
        nearest = min(chain, key=lambda g: haversine_km(pt, (g.lat, g.lng)))
        if haversine_km(pt, (nearest.lat, nearest.lng)) <= 10:
            ids[idx] = nearest.id
    return RoutePath(verts, ids, line_wkt([verts]))
