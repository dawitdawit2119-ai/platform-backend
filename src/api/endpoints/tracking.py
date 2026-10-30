"""
Visibility & fleet-safety endpoints: geofences, milestones, ETA, truck alerts, driver scorecards.

Routers (mount in src/api/router.py):
    cs_router           -> prefix "/cs/tracking"           (CS only)
    shipper_router      -> prefix "/tracking/shipper"      (shipper only; ship.organization_id must match)
    transporter_router  -> prefix "/tracking/transporter"  (transporter only; ship_item.transporter_id must match)
    public_router       -> prefix "/track"                 (no login; GET /track/{tracking_number}/timeline)
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from src.api.schemas.generic import GenericCUDResponse, GenericResponse
from src.api.schemas.tracking import (
    AlertAcknowledgeRequest,
    DriverScorecardSummary,
    DriverTripScoreResponse,
    GeofenceCreate,
    GeofenceResponse,
    GeofenceUpdate,
    LatLngIn,
    ManualMilestoneCreate,
    MilestoneResponse,
    PublicMilestone,
    PublicTimelineItem,
    PublicTimelineResponse,
    ShipItemEtaResponse,
    TruckAlertResponse,
)
from src.core.db.session import get_db
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import cs_only, get_current_user, get_current_user_tenant, shipper_only, transporter_only
from src.core.settings.tracking_settings import tracking_settings
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.tracking import (
    AlertSeverityEnum,
    GeofenceTypeEnum,
    MilestoneSourceEnum,
    MilestoneTypeEnum,
    TruckAlertTypeEnum,
)
from src.models.models import Driver, Ship, ShipItem
from src.models.tracking import DriverTripScore, Geofence, ShipItemEta, ShipmentMilestone, TruckAlert
from src.services.tracking.geo import as_aware, utcnow
from src.services.tracking.geofences import geometry_fields, seed_default_geofences
from src.services.tracking.hooks import record_item_milestone
from src.services.tracking.scorecard import compute_trip_score
from src.validation.public_tracking import validate_tracking_number, validate_tracking_ship_status

cs_router = APIRouter(dependencies=[Depends(cs_only)])
shipper_router = APIRouter(dependencies=[Depends(shipper_only)])
transporter_router = APIRouter(dependencies=[Depends(transporter_only)])
public_router = APIRouter()

# Milestone types shown on the public timeline
PUBLIC_MILESTONE_TYPES = [
    MilestoneTypeEnum.ENTERED, MilestoneTypeEnum.EXITED, MilestoneTypeEnum.PICKED_UP, MilestoneTypeEnum.DELIVERED,
    MilestoneTypeEnum.CUSTOMS_CLEARED, MilestoneTypeEnum.CUSTOMS_HOLD, MilestoneTypeEnum.GATE_OUT,
]
PUBLIC_GEOFENCE_TYPES = [GeofenceTypeEnum.PORT, GeofenceTypeEnum.BORDER, GeofenceTypeEnum.DRY_PORT, GeofenceTypeEnum.WAREHOUSE]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _pages(total: int, per_page: int) -> int:
    return max(1, math.ceil(total / per_page)) if per_page else 1


def _paginate(db: Session, stmt, page: int, per_page: int):
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = db.execute(stmt.offset((page - 1) * per_page).limit(per_page)).all()
    return rows, total


def _not_found(what: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found", code=code)


def _get_ship(db: Session, ship_id: int) -> Ship:
    ship = db.get(Ship, ship_id)
    if ship is None or ship.deleted:
        raise _not_found("Ship", "SHIP_NOT_FOUND")
    return ship


def _shipper_ship(db: Session, ship_id: int, organization_id: int) -> Ship:
    ship = _get_ship(db, ship_id)
    if ship.organization_id != organization_id:
        raise _not_found("Ship", "SHIP_NOT_FOUND")
    return ship


def _transporter_item_ids(db: Session, ship_id: int, organization_id: int) -> List[int]:
    ids = list(db.scalars(
        select(ShipItem.id).where(
            ShipItem.ship_id == ship_id, ShipItem.transporter_id == organization_id, ShipItem.deleted.is_(False)
        )
    ).all())
    if not ids:
        raise _not_found("Ship", "SHIP_NOT_FOUND")
    return ids


def _user_id(user: dict) -> Optional[int]:
    try:
        return int(user.get("sub"))
    except (TypeError, ValueError):
        return None


def _polygon_from_geojson(raw: Optional[str]) -> Optional[List[LatLngIn]]:
    if not raw:
        return None
    ring = json.loads(raw)["coordinates"][0]
    return [LatLngIn(latitude=lat, longitude=lng) for lng, lat in ring]


def _geofence_response(g: Geofence, geojson: Optional[str]) -> GeofenceResponse:
    return GeofenceResponse(
        id=g.id, code=g.code, name=g.name, type=g.type, latitude=g.latitude, longitude=g.longitude,
        radius_m=g.radius_m, polygon=_polygon_from_geojson(geojson), organization_id=g.organization_id,
        active=g.active, is_approximate=g.is_approximate, notes=g.notes, created_at=g.created_at,
        updated_at=g.updated_at,
    )


def _load_geofence(db: Session, geofence_id: int) -> Tuple[Geofence, Optional[str]]:
    row = db.execute(
        select(Geofence, func.ST_AsGeoJSON(Geofence.area)).where(Geofence.id == geofence_id, Geofence.deleted.is_(False))
    ).first()
    if row is None:
        raise _not_found("Geofence", "GEOFENCE_NOT_FOUND")
    return row[0], row[1]


def _milestones(db: Session, ship_id: int, item_ids: Optional[List[int]] = None) -> List[MilestoneResponse]:
    stmt = (
        select(ShipmentMilestone, Geofence.name, Geofence.type)
        .outerjoin(Geofence, Geofence.id == ShipmentMilestone.geofence_id)
        .where(ShipmentMilestone.ship_id == ship_id, ShipmentMilestone.deleted.is_(False))
        .order_by(ShipmentMilestone.occurred_at, ShipmentMilestone.id)
    )
    if item_ids is not None:
        stmt = stmt.where(ShipmentMilestone.ship_item_id.in_(item_ids))
    out = []
    for m, gname, gtype in db.execute(stmt).all():
        out.append(MilestoneResponse(
            id=m.id, ship_id=m.ship_id, ship_item_id=m.ship_item_id, truck_id=m.truck_id, geofence_id=m.geofence_id,
            geofence_name=gname, geofence_type=gtype, type=m.type, source=m.source, occurred_at=m.occurred_at,
            latitude=m.latitude, longitude=m.longitude, note=m.note,
        ))
    return out


def _etas(db: Session, ship: Ship, item_ids: Optional[List[int]] = None) -> List[ShipItemEtaResponse]:
    stmt = (
        select(ShipItem.id, ShipItem.status, ShipItemEta)
        .outerjoin(ShipItemEta, ShipItemEta.ship_item_id == ShipItem.id)
        .where(ShipItem.ship_id == ship.id, ShipItem.deleted.is_(False))
        .order_by(ShipItem.id)
    )
    if item_ids is not None:
        stmt = stmt.where(ShipItem.id.in_(item_ids))
    deadline = None
    if ship.delivery_date:
        from datetime import timedelta
        deadline = as_aware(ship.delivery_date) + timedelta(hours=tracking_settings.late_grace_hours)
    out = []
    for item_id, item_status, eta in db.execute(stmt).all():
        late = None
        if eta and deadline and item_status != ShipItemStatusEnum.DELIVERED:
            late = as_aware(eta.eta) > deadline
        out.append(ShipItemEtaResponse(
            ship_item_id=item_id, status=item_status,
            eta=eta.eta if eta else None, computed_at=eta.computed_at if eta else None,
            method=eta.method if eta else None, confidence=eta.confidence if eta else None,
            remaining_km=eta.remaining_km if eta else None, speed_kmh=eta.speed_kmh if eta else None,
            delivery_date=ship.delivery_date, late=late,
        ))
    return out


def _alert_query(
    transporter_id: Optional[int], ship_id: Optional[int], ship_item_id: Optional[int], truck_id: Optional[int],
    alert_type: Optional[TruckAlertTypeEnum], severity: Optional[AlertSeverityEnum], open_only: bool,
    acknowledged: Optional[bool],
):
    stmt = select(TruckAlert).where(TruckAlert.deleted.is_(False))
    if transporter_id is not None:
        stmt = stmt.where(TruckAlert.transporter_id == transporter_id)
    if ship_id is not None:
        stmt = stmt.where(TruckAlert.ship_id == ship_id)
    if ship_item_id is not None:
        stmt = stmt.where(TruckAlert.ship_item_id == ship_item_id)
    if truck_id is not None:
        stmt = stmt.where(TruckAlert.truck_id == truck_id)
    if alert_type is not None:
        stmt = stmt.where(TruckAlert.type == alert_type)
    if severity is not None:
        stmt = stmt.where(TruckAlert.severity == severity)
    if open_only:
        stmt = stmt.where(TruckAlert.resolved_at.is_(None))
    if acknowledged is True:
        stmt = stmt.where(TruckAlert.acknowledged_at.is_not(None))
    elif acknowledged is False:
        stmt = stmt.where(TruckAlert.acknowledged_at.is_(None))
    return stmt.order_by(TruckAlert.started_at.desc(), TruckAlert.id.desc())


def _list_alerts(db: Session, stmt, page: int, per_page: int) -> GenericResponse[TruckAlertResponse]:
    rows, total = _paginate(db, stmt, page, per_page)
    return GenericResponse[TruckAlertResponse](
        items=[TruckAlertResponse.model_validate(r[0]) for r in rows],
        total=total, page=page, per_page=per_page, pages=_pages(total, per_page),
    )


def _acknowledge(db: Session, alert_id: int, user: dict, req: AlertAcknowledgeRequest,
                 transporter_id: Optional[int] = None) -> GenericCUDResponse[TruckAlertResponse]:
    alert = db.get(TruckAlert, alert_id)
    if alert is None or alert.deleted or (transporter_id is not None and alert.transporter_id != transporter_id):
        raise _not_found("Alert", "ALERT_NOT_FOUND")
    if alert.acknowledged_at is not None:
        raise CustomHTTPException(status.HTTP_409_CONFLICT, "Alert is already acknowledged", code="ALERT_ALREADY_ACKNOWLEDGED")
    db.info["current_user_id"] = _user_id(user)
    alert.acknowledged_by = _user_id(user)
    alert.acknowledged_at = utcnow()
    alert.acknowledgement_note = req.note
    db.commit()
    db.refresh(alert)
    return GenericCUDResponse(status=True, success_message="Alert acknowledged", result=TruckAlertResponse.model_validate(alert))


def _driver_summaries(db: Session, transporter_id: Optional[int], driver_id: Optional[int],
                      page: int, per_page: int) -> GenericResponse[DriverScorecardSummary]:
    s = DriverTripScore
    metric = lambda k: func.coalesce(func.sum(s.metrics[k].as_integer()), 0)  # noqa: E731
    stmt = (
        select(
            s.driver_id, s.transporter_id, Driver.first_name, Driver.last_name,
            func.count(s.id).label("trips"),
            func.avg(s.score).label("avg_score"),
            func.coalesce(func.sum(s.total_km), 0).label("total_km"),
            func.avg(case((s.on_time.is_(True), 1.0), (s.on_time.is_(False), 0.0), else_=None)).label("on_time_rate"),
            metric("speeding_events").label("speeding"),
            (metric("harsh_braking_events") + metric("harsh_acceleration_events")).label("harsh"),
            metric("long_unplanned_stops").label("long_stops"),
            func.max(s.computed_at).label("last_computed_at"),
        )
        .join(Driver, Driver.id == s.driver_id)
        .where(s.deleted.is_(False))
        .group_by(s.driver_id, s.transporter_id, Driver.first_name, Driver.last_name)
        .order_by(func.avg(s.score).desc(), s.driver_id)
    )
    if transporter_id is not None:
        stmt = stmt.where(s.transporter_id == transporter_id)
    if driver_id is not None:
        stmt = stmt.where(s.driver_id == driver_id)
    rows, total = _paginate(db, stmt, page, per_page)
    items = [
        DriverScorecardSummary(
            driver_id=r.driver_id, transporter_id=r.transporter_id,
            driver_name=" ".join(x for x in (r.first_name, r.last_name) if x) or None,
            trips=r.trips, average_score=round(float(r.avg_score or 0), 1), total_km=round(float(r.total_km or 0), 1),
            on_time_rate=round(float(r.on_time_rate), 2) if r.on_time_rate is not None else None,
            speeding_events=int(r.speeding), harsh_events=int(r.harsh), long_unplanned_stops=int(r.long_stops),
            last_computed_at=r.last_computed_at,
        )
        for r in rows
    ]
    return GenericResponse[DriverScorecardSummary](items=items, total=total, page=page, per_page=per_page,
                                                   pages=_pages(total, per_page))


def _trip_scores(db: Session, transporter_id: Optional[int], driver_id: Optional[int],
                 page: int, per_page: int) -> GenericResponse[DriverTripScoreResponse]:
    stmt = select(DriverTripScore).where(DriverTripScore.deleted.is_(False))
    if transporter_id is not None:
        stmt = stmt.where(DriverTripScore.transporter_id == transporter_id)
    if driver_id is not None:
        stmt = stmt.where(DriverTripScore.driver_id == driver_id)
    stmt = stmt.order_by(DriverTripScore.computed_at.desc(), DriverTripScore.id.desc())
    rows, total = _paginate(db, stmt, page, per_page)
    return GenericResponse[DriverTripScoreResponse](
        items=[DriverTripScoreResponse.model_validate(r[0]) for r in rows],
        total=total, page=page, per_page=per_page, pages=_pages(total, per_page),
    )


# ===========================================================================
# CS
# ===========================================================================

@cs_router.get("/geofences", response_model=GenericResponse[GeofenceResponse])
def list_geofences(
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=200),
    type: Optional[GeofenceTypeEnum] = Query(None),
    active: Optional[bool] = Query(None),
    organization_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
):
    stmt = select(Geofence, func.ST_AsGeoJSON(Geofence.area)).where(Geofence.deleted.is_(False))
    if type is not None:
        stmt = stmt.where(Geofence.type == type)
    if active is not None:
        stmt = stmt.where(Geofence.active.is_(active))
    if organization_id is not None:
        stmt = stmt.where(Geofence.organization_id == organization_id)
    stmt = stmt.order_by(Geofence.id)
    rows, total = _paginate(db, stmt, page, per_page)
    return GenericResponse[GeofenceResponse](
        items=[_geofence_response(g, gj) for g, gj in rows],
        total=total, page=page, per_page=per_page, pages=_pages(total, per_page),
    )


@cs_router.get("/geofences/{geofence_id}", response_model=GeofenceResponse)
def get_geofence(geofence_id: int, db: Session = Depends(get_db)):
    g, gj = _load_geofence(db, geofence_id)
    return _geofence_response(g, gj)


@cs_router.post("/geofences", response_model=GenericCUDResponse[GeofenceResponse], status_code=status.HTTP_201_CREATED)
def create_geofence(req: GeofenceCreate, db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    if req.code and db.scalar(select(Geofence.id).where(Geofence.code == req.code)):
        raise CustomHTTPException(status.HTTP_409_CONFLICT, f"Geofence code {req.code} already exists", code="GEOFENCE_CODE_EXISTS")
    polygon = [(p.latitude, p.longitude) for p in req.polygon] if req.polygon else None
    center = (req.latitude, req.longitude) if req.latitude is not None and req.longitude is not None else None
    db.info["current_user_id"] = _user_id(user)
    g = Geofence(
        code=req.code, name=req.name, type=req.type, organization_id=req.organization_id, active=req.active,
        is_approximate=req.is_approximate, notes=req.notes, **geometry_fields(center, polygon, req.radius_m),
    )
    db.add(g)
    db.commit()
    g, gj = _load_geofence(db, g.id)
    return GenericCUDResponse(status=True, success_message="Geofence created", result=_geofence_response(g, gj))


@cs_router.patch("/geofences/{geofence_id}", response_model=GenericCUDResponse[GeofenceResponse])
def update_geofence(geofence_id: int, req: GeofenceUpdate, db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    g, gj = _load_geofence(db, geofence_id)
    data = req.model_dump(exclude_unset=True)
    if "code" in data and data["code"] and data["code"] != g.code and \
            db.scalar(select(Geofence.id).where(Geofence.code == data["code"])):
        raise CustomHTTPException(status.HTTP_409_CONFLICT, f"Geofence code {data['code']} already exists", code="GEOFENCE_CODE_EXISTS")
    db.info["current_user_id"] = _user_id(user)
    for field in ("name", "code", "type", "organization_id", "active", "is_approximate", "notes"):
        if field in data:
            setattr(g, field, data[field])

    shape_changed = any(k in data for k in ("latitude", "longitude", "radius_m", "polygon")) or req.clear_polygon
    if shape_changed:
        polygon = [(p.latitude, p.longitude) for p in req.polygon] if req.polygon else None
        has_polygon = gj is not None and not req.clear_polygon
        if polygon is None and has_polygon and not any(k in data for k in ("latitude", "longitude")):
            # only radius changed on a polygon fence: keep polygon
            g.radius_m = data.get("radius_m", g.radius_m)
        else:
            lat = data.get("latitude", g.latitude)
            lng = data.get("longitude", g.longitude)
            radius = data.get("radius_m", g.radius_m)
            if polygon is None and not radius:
                raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "radius_m is required for a circle geofence",
                                          code="GEOFENCE_RADIUS_REQUIRED")
            for k, v in geometry_fields((lat, lng), polygon, radius).items():
                setattr(g, k, v)
    db.commit()
    g, gj = _load_geofence(db, geofence_id)
    return GenericCUDResponse(status=True, success_message="Geofence updated", result=_geofence_response(g, gj))


@cs_router.post("/geofences/seed-defaults", response_model=GenericCUDResponse[int])
def seed_geofences(db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    """Insert the default (approximate) Djibouti-Addis corridor geofences that don't exist yet."""
    db.info["current_user_id"] = _user_id(user)
    inserted = seed_default_geofences(db)
    return GenericCUDResponse(status=True, success_message=f"{inserted} geofences inserted", result=inserted)


@cs_router.get("/ships/{ship_id}/milestones", response_model=GenericCUDResponse[List[MilestoneResponse]])
def cs_ship_milestones(ship_id: int, db: Session = Depends(get_db)):
    _get_ship(db, ship_id)
    return GenericCUDResponse(status=True, success_message="Milestones", result=_milestones(db, ship_id))


@cs_router.post("/ships/{ship_id}/milestones", response_model=GenericCUDResponse[MilestoneResponse],
                status_code=status.HTTP_201_CREATED)
def cs_create_milestone(ship_id: int, req: ManualMilestoneCreate, db: Session = Depends(get_db),
                        user: dict = Depends(get_current_user)):
    """Manual milestone (customs cleared / hold, gate-out, note...)."""
    _get_ship(db, ship_id)
    item = db.get(ShipItem, req.ship_item_id)
    if item is None or item.deleted or item.ship_id != ship_id:
        raise _not_found("Ship item", "SHIP_ITEM_NOT_FOUND")
    if req.geofence_id is not None and db.get(Geofence, req.geofence_id) is None:
        raise _not_found("Geofence", "GEOFENCE_NOT_FOUND")
    new_id = record_item_milestone(
        db, item, req.type, MilestoneSourceEnum.MANUAL, occurred_at=req.occurred_at, geofence_id=req.geofence_id,
        latitude=req.latitude, longitude=req.longitude, note=req.note, created_by=_user_id(user),
        use_truck_position=False,
    )
    if new_id is None:
        raise CustomHTTPException(status.HTTP_409_CONFLICT, "This milestone already exists", code="MILESTONE_EXISTS")
    db.commit()
    created = next(m for m in _milestones(db, ship_id, [item.id]) if m.id == new_id)
    return GenericCUDResponse(status=True, success_message="Milestone created", result=created)


@cs_router.get("/ships/{ship_id}/eta", response_model=GenericCUDResponse[List[ShipItemEtaResponse]])
def cs_ship_eta(ship_id: int, db: Session = Depends(get_db)):
    ship = _get_ship(db, ship_id)
    return GenericCUDResponse(status=True, success_message="ETA", result=_etas(db, ship))


@cs_router.get("/alerts", response_model=GenericResponse[TruckAlertResponse])
def cs_list_alerts(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    transporter_id: Optional[int] = Query(None),
    ship_id: Optional[int] = Query(None),
    ship_item_id: Optional[int] = Query(None),
    truck_id: Optional[int] = Query(None),
    type: Optional[TruckAlertTypeEnum] = Query(None),
    severity: Optional[AlertSeverityEnum] = Query(None),
    open_only: bool = Query(False),
    acknowledged: Optional[bool] = Query(None),
    db: Session = Depends(get_db),
):
    stmt = _alert_query(transporter_id, ship_id, ship_item_id, truck_id, type, severity, open_only, acknowledged)
    return _list_alerts(db, stmt, page, per_page)


@cs_router.patch("/alerts/{alert_id}/acknowledge", response_model=GenericCUDResponse[TruckAlertResponse])
def cs_acknowledge_alert(alert_id: int, req: AlertAcknowledgeRequest, db: Session = Depends(get_db),
                         user: dict = Depends(get_current_user)):
    return _acknowledge(db, alert_id, user, req)


@cs_router.get("/driver-scorecards", response_model=GenericResponse[DriverScorecardSummary])
def cs_driver_scorecards(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    transporter_id: Optional[int] = Query(None),
    driver_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
):
    return _driver_summaries(db, transporter_id, driver_id, page, per_page)


@cs_router.get("/driver-trip-scores", response_model=GenericResponse[DriverTripScoreResponse])
def cs_trip_scores(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    transporter_id: Optional[int] = Query(None),
    driver_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
):
    return _trip_scores(db, transporter_id, driver_id, page, per_page)


@cs_router.post("/ship-items/{ship_item_id}/trip-score", response_model=GenericCUDResponse[DriverTripScoreResponse])
def cs_recompute_trip_score(ship_item_id: int, db: Session = Depends(get_db)):
    score = compute_trip_score(db, ship_item_id)
    if score is None:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "Ship item has no driver/truck or does not exist",
                                  code="TRIP_SCORE_NOT_AVAILABLE")
    return GenericCUDResponse(status=True, success_message="Trip score computed",
                              result=DriverTripScoreResponse.model_validate(score))


# ===========================================================================
# Shipper
# ===========================================================================

@shipper_router.get("/ships/{ship_id}/milestones", response_model=GenericCUDResponse[List[MilestoneResponse]])
def shipper_ship_milestones(ship_id: int, organization_id: int = Depends(get_current_user_tenant),
                            db: Session = Depends(get_db)):
    _shipper_ship(db, ship_id, organization_id)
    return GenericCUDResponse(status=True, success_message="Milestones", result=_milestones(db, ship_id))


@shipper_router.get("/ships/{ship_id}/eta", response_model=GenericCUDResponse[List[ShipItemEtaResponse]])
def shipper_ship_eta(ship_id: int, organization_id: int = Depends(get_current_user_tenant),
                     db: Session = Depends(get_db)):
    ship = _shipper_ship(db, ship_id, organization_id)
    return GenericCUDResponse(status=True, success_message="ETA", result=_etas(db, ship))


# ===========================================================================
# Transporter
# ===========================================================================

@transporter_router.get("/ships/{ship_id}/milestones", response_model=GenericCUDResponse[List[MilestoneResponse]])
def transporter_ship_milestones(ship_id: int, organization_id: int = Depends(get_current_user_tenant),
                                db: Session = Depends(get_db)):
    ids = _transporter_item_ids(db, ship_id, organization_id)
    return GenericCUDResponse(status=True, success_message="Milestones", result=_milestones(db, ship_id, ids))


@transporter_router.get("/ships/{ship_id}/eta", response_model=GenericCUDResponse[List[ShipItemEtaResponse]])
def transporter_ship_eta(ship_id: int, organization_id: int = Depends(get_current_user_tenant),
                         db: Session = Depends(get_db)):
    ids = _transporter_item_ids(db, ship_id, organization_id)
    ship = _get_ship(db, ship_id)
    return GenericCUDResponse(status=True, success_message="ETA", result=_etas(db, ship, ids))


@transporter_router.get("/alerts", response_model=GenericResponse[TruckAlertResponse])
def transporter_list_alerts(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    ship_id: Optional[int] = Query(None),
    ship_item_id: Optional[int] = Query(None),
    truck_id: Optional[int] = Query(None),
    type: Optional[TruckAlertTypeEnum] = Query(None),
    severity: Optional[AlertSeverityEnum] = Query(None),
    open_only: bool = Query(False),
    acknowledged: Optional[bool] = Query(None),
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_db),
):
    stmt = _alert_query(organization_id, ship_id, ship_item_id, truck_id, type, severity, open_only, acknowledged)
    return _list_alerts(db, stmt, page, per_page)


@transporter_router.patch("/alerts/{alert_id}/acknowledge", response_model=GenericCUDResponse[TruckAlertResponse])
def transporter_acknowledge_alert(alert_id: int, req: AlertAcknowledgeRequest,
                                  organization_id: int = Depends(get_current_user_tenant),
                                  db: Session = Depends(get_db), user: dict = Depends(get_current_user)):
    return _acknowledge(db, alert_id, user, req, transporter_id=organization_id)


@transporter_router.get("/driver-scorecards", response_model=GenericResponse[DriverScorecardSummary])
def transporter_driver_scorecards(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    driver_id: Optional[int] = Query(None),
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_db),
):
    return _driver_summaries(db, organization_id, driver_id, page, per_page)


@transporter_router.get("/driver-trip-scores", response_model=GenericResponse[DriverTripScoreResponse])
def transporter_trip_scores(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    driver_id: Optional[int] = Query(None),
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_db),
):
    return _trip_scores(db, organization_id, driver_id, page, per_page)


# ===========================================================================
# Public (no login)
# ===========================================================================

@public_router.get("/{tracking_number}/timeline", response_model=GenericCUDResponse[PublicTimelineResponse])
def public_timeline(tracking_number: str, db: Session = Depends(get_db)):
    """Milestone timeline + ETA by tracking number. Minimal data: no prices, phones, coordinates or plates."""
    validate_tracking_number(tracking_number=tracking_number)
    ship = db.scalars(
        select(Ship).where(Ship.tracking_number == tracking_number, Ship.deleted.is_(False))
    ).first()
    if ship is None:
        raise _not_found("Shipment", "SHIP_NOT_FOUND")
    if ship.status != ShipStatusEnum.COMPLETED:   # completed shipments keep their timeline
        validate_tracking_ship_status(status=ship.status)

    visible = {ShipItemStatusEnum.ACCEPTED_BY_SHIPPER, ShipItemStatusEnum.STARTED,
               ShipItemStatusEnum.PICKED_UP, ShipItemStatusEnum.DELIVERED}
    items = [i for i in ship.ship_items if not i.deleted and i.status in visible]
    item_ids = [i.id for i in items]
    etas: Dict[int, ShipItemEta] = {}
    milestones: Dict[int, List[PublicMilestone]] = {i: [] for i in item_ids}
    if item_ids:
        for e in db.scalars(select(ShipItemEta).where(ShipItemEta.ship_item_id.in_(item_ids))).all():
            etas[e.ship_item_id] = e
        rows = db.execute(
            select(ShipmentMilestone.ship_item_id, ShipmentMilestone.type, ShipmentMilestone.occurred_at,
                   Geofence.name, Geofence.type)
            .outerjoin(Geofence, Geofence.id == ShipmentMilestone.geofence_id)
            .where(
                ShipmentMilestone.ship_item_id.in_(item_ids),
                ShipmentMilestone.deleted.is_(False),
                ShipmentMilestone.type.in_(PUBLIC_MILESTONE_TYPES),
            )
            .order_by(ShipmentMilestone.occurred_at, ShipmentMilestone.id)
        ).all()
        for item_id, mtype, at, gname, gtype in rows:
            # Geofence enter/exit only for major places (skip corridor checkpoints / custom fences)
            if mtype in (MilestoneTypeEnum.ENTERED, MilestoneTypeEnum.EXITED) and gtype not in PUBLIC_GEOFENCE_TYPES:
                continue
            milestones[item_id].append(PublicMilestone(type=mtype, place=gname, place_type=gtype, occurred_at=at))

    result = PublicTimelineResponse(
        tracking_number=ship.tracking_number,
        status=ship.status,
        origin=ship.origin.value if ship.origin else None,
        destination=ship.destination.value if ship.destination else None,
        delivery_date=ship.delivery_date,
        items=[
            PublicTimelineItem(
                item_number=n,
                status=item.status,
                container_numbers=[c.container_number for c in item.containers],
                eta=etas[item.id].eta if item.id in etas and item.status != ShipItemStatusEnum.DELIVERED else None,
                eta_confidence=etas[item.id].confidence if item.id in etas and item.status != ShipItemStatusEnum.DELIVERED else None,
                milestones=milestones.get(item.id, []),
            )
            for n, item in enumerate(sorted(items, key=lambda i: i.id), start=1)
        ],
    )
    return GenericCUDResponse(status=True, success_message=f"Timeline for {tracking_number}", result=result)
