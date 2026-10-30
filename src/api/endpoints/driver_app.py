"""
Driver mobile app API (mounted at /driver-app).

Drivers sign in with phone + SMS code and only see ship items where
ship_item.driver_id == the driver and ship_item.transporter_id == the driver's organization.
Lifecycle actions (picked up, documents, delivered) go through src/services/ship_item_lifecycle.py,
the same code the transporter endpoints use.

Transporter-side helpers live under /driver-app/transporter/*.
"""
from datetime import UTC, datetime, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session, selectinload

from src.api.schemas.driver_app import (
    DriverCheckpointCreate,
    DriverCheckpointResponse,
    DriverInviteResponse,
    DriverLocationPing as DriverLocationPingIn,
    DriverLocationPoint,
    DriverLocationResponse,
    DriverLogoutRequest,
    DriverMeResponse,
    DriverRefreshRequest,
    DriverRequestCode,
    DriverRequestCodeResponse,
    DriverSessionsRevokedResponse,
    DriverTokenResponse,
    DriverVerifyCode,
    MessageResponse,
    TripActionResponse,
    TripContainer,
    TripDetail,
    TripDocument,
    TripDocumentRequirement,
    TripListResponse,
    TripMilestone,
    TripSummary,
    TripTruck,
)
from src.aws_sqs_client.dependencies import get_sqs_client
from src.aws_sqs_client.sqs_client import SQSClient
from src.core.app_logging import logger
from src.core.db.session import get_db
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import get_current_user, get_current_user_tenant, transporter_only
from src.core.security.throttle import get_client_ip, too_many_requests
from src.core.settings.driver_app_settings import driver_app_settings as cfg
from src.domain.enums.driver import DriverStatusEnum
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum, ShipItemStatusEnum
from src.domain.ship_status import ACTIVE_SHIP_STATUSES
from src.models.driver_app import DriverLocationPing
from src.models.models import Driver, Organization, ShipItem
from src.notifications.contact import mask_phone, normalize_phone
from src.services import driver_auth, ship_item_lifecycle
from src.services.driver_auth import CurrentDriver, get_current_driver
from src.services.document import s3_service
from src.services.tracking_milestones import get_latest_milestone

router = APIRouter()

ACTIVE_TRIP_STATUSES = (ShipItemStatusEnum.STARTED, ShipItemStatusEnum.PICKED_UP)
VISIBLE_TRIP_STATUSES = (*ACTIVE_TRIP_STATUSES, ShipItemStatusEnum.DELIVERED)


def _now() -> datetime:
    return datetime.now(UTC)


# =========================================================================== auth

@router.post("/auth/request-code", response_model=DriverRequestCodeResponse, summary="Send a login code by SMS")
async def request_code(
    payload: DriverRequestCode,
    request: Request,
    db: Session = Depends(get_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    """Always the same 200 response (unless rate limited), whether or not the phone belongs to a driver."""
    ip = get_client_ip(request)
    try:
        message = driver_auth.request_login_code(db, payload.phone, ip)
    except HTTPException:
        db.commit()  # keep the throttle bookkeeping
        raise
    db.commit()

    if message is not None:
        try:
            await sqs_client.publish_message(message_body=message)
        except Exception as exc:  # same response either way; never reveal that this was a real driver
            logger.error(f"driver_app: login code SMS publish failed: {type(exc).__name__}")
    return DriverRequestCodeResponse(message=driver_auth.REQUEST_CODE_MESSAGE,
                                     expires_in=cfg.login_code_ttl_minutes * 60)


def _token_response(driver: Driver, tokens: driver_auth.DriverTokens) -> DriverTokenResponse:
    return DriverTokenResponse(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        expires_in=tokens.expires_in,
        driver_id=driver.id,
        organization_id=driver.organization_id,
    )


@router.post("/auth/verify", response_model=DriverTokenResponse, summary="Exchange the SMS code for tokens")
def verify_code(payload: DriverVerifyCode, request: Request, db: Session = Depends(get_db)):
    driver, tokens = driver_auth.verify_login(
        db, payload.phone, payload.code,
        ip=get_client_ip(request), user_agent=request.headers.get("user-agent"),
    )
    db.commit()
    return _token_response(driver, tokens)


@router.post("/auth/refresh", response_model=DriverTokenResponse, summary="Rotate the refresh token")
def refresh(payload: DriverRefreshRequest, request: Request, db: Session = Depends(get_db)):
    driver, tokens = driver_auth.rotate_refresh_token(
        db, payload.refresh_token,
        user_agent=request.headers.get("user-agent"), ip=get_client_ip(request),
    )
    db.commit()
    return _token_response(driver, tokens)


@router.post("/auth/logout", response_model=MessageResponse, summary="Sign out this device (or every device)")
def logout(
    payload: DriverLogoutRequest,
    current: CurrentDriver = Depends(get_current_driver),
    db: Session = Depends(get_db),
):
    row = driver_auth.revoke_by_token(db, payload.refresh_token, reason="logout")
    if row is not None and row.driver_id != current.driver_id:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid refresh token")
    if payload.all_sessions:
        driver_auth.revoke_all_for_driver(db, current.driver_id, reason="logout_all")
    db.commit()
    return MessageResponse(message="Successfully logged out")


# =========================================================================== profile

@router.get("/me", response_model=DriverMeResponse)
def me(current: CurrentDriver = Depends(get_current_driver), db: Session = Depends(get_db)):
    from src.models.engagement import ContactPreference

    driver = current.driver
    org = db.get(Organization, current.organization_id)
    pref = db.scalars(select(ContactPreference).where(ContactPreference.driver_id == driver.id)).first()
    phone = normalize_phone(driver.phone_number) or driver.phone_number
    return DriverMeResponse(
        driver_id=driver.id,
        first_name=driver.first_name,
        last_name=driver.last_name,
        phone_masked=mask_phone(phone),
        driver_license_number=driver.driver_license_number,
        status=driver.status.value,
        organization_id=current.organization_id,
        transporter_name=org.name if org else None,
        language=pref.language.value if pref and pref.language else "en",
        sms_enabled=pref.sms_enabled if pref else True,
        telegram_linked=bool(pref and pref.telegram_chat_id),
    )


# =========================================================================== trips

def _trip_query(current: CurrentDriver):
    return (
        select(ShipItem)
        .where(
            ShipItem.driver_id == current.driver_id,
            ShipItem.transporter_id == current.organization_id,
            ShipItem.deleted.is_(False),
        )
        .options(
            selectinload(ShipItem.ship),
            selectinload(ShipItem.truck),
            selectinload(ShipItem.containers),
        )
    )


def _load_trip(db: Session, current: CurrentDriver, ship_item_id: int) -> ShipItem:
    item = db.scalars(
        _trip_query(current).where(ShipItem.id == ship_item_id, ShipItem.status.in_(VISIBLE_TRIP_STATUSES))
    ).first()
    if item is None:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Trip not found", code="TRIP_NOT_FOUND")
    return item


def _actor(current: CurrentDriver) -> ship_item_lifecycle.LifecycleActor:
    return ship_item_lifecycle.LifecycleActor.driver(
        current.organization_id, current.driver_id, driver_auth.driver_display_name(current.driver)
    )


def _item_eta(db: Session, ship_item_id: int) -> Optional[datetime]:
    from src.models.tracking import ShipItemEta

    try:
        return db.scalar(
            select(ShipItemEta.eta).where(ShipItemEta.ship_item_id == ship_item_id, ShipItemEta.deleted.is_(False))
        )
    except Exception:
        db.rollback()
        return None


def _allowed_actions(item: ShipItem, ship_active: bool, ready: bool) -> List[str]:
    actions: List[str] = []
    if item.status == ShipItemStatusEnum.STARTED and item.truck_id:
        actions.append("picked_up")
    if item.status in ship_item_lifecycle.CHECKPOINT_ALLOWED_STATUSES:
        actions.append("checkpoint")
    if item.status in ship_item_lifecycle.IN_PROGRESS_ITEM_STATUSES:
        if ship_active:
            actions.append("upload_document")
        if ready:
            actions.append("delivered")
    return actions


def _summary_fields(db: Session, item: ShipItem) -> dict:
    ship = item.ship
    reqs = ship_item_lifecycle.delivery_requirements(db, item.id)
    ready = all(r.fulfilled for r in reqs)
    latest = get_latest_milestone(db, item.ship_id) if ship else None
    eta = _item_eta(db, item.id) or (latest or {}).get("eta")
    truck = item.truck
    return dict(
        ship_item_id=item.id,
        status=item.status,
        ship_id=item.ship_id,
        tracking_number=ship.tracking_number if ship else None,
        origin=ship.origin.value if ship and ship.origin else None,
        destination=ship.destination.value if ship and ship.destination else None,
        pickup_date=ship.pickup_date if ship else None,
        delivery_date=ship.delivery_date if ship else None,
        pickup_facility=ship.pickup_facility if ship else None,
        delivery_facility=ship.delivery_facility if ship else None,
        truck=TripTruck(
            id=truck.id, plate_number=truck.plate_number,
            truck_type=truck.truck_type.value if truck.truck_type else None,
            has_gps_device=truck.gps_device_id is not None,
        ) if truck else None,
        containers=[
            TripContainer(
                id=c.id, container_number=c.container_number,
                container_size=c.container_size.value if c.container_size else None,
                container_type=c.container_type.value if c.container_type else None,
                is_returning=bool(c.is_returning),
            ) for c in item.containers
        ],
        required_documents=[
            TripDocumentRequirement(
                document_type=r.document_type, container_id=r.container_id,
                container_number=r.container_number, uploaded=r.fulfilled, document_id=r.document_id,
            ) for r in reqs
        ],
        missing_documents_count=sum(1 for r in reqs if not r.fulfilled),
        ready_for_delivery=ready,
        latest_milestone=TripMilestone(**latest) if latest else None,
        eta=eta,
        allowed_actions=_allowed_actions(item, bool(ship and ship.status in ACTIVE_SHIP_STATUSES), ready),
    )


async def _trip_detail(db: Session, item: ShipItem) -> TripDetail:
    docs = []
    for d in sorted((d for d in item.ship_item_documents if not d.deleted), key=lambda d: d.id):
        try:
            url = await s3_service.generate_presigned_url(d.file_path, d.file_ext)
        except Exception:
            url = None
        docs.append(TripDocument(id=d.id, document_type=d.document_type, container_id=d.container_id,
                                 file_ext=d.file_ext, created_at=d.created_at, presigned_url=url))
    return TripDetail(**_summary_fields(db, item), documents=docs)


@router.get("/trips", response_model=TripListResponse, summary="Active and recently delivered trips")
def list_trips(current: CurrentDriver = Depends(get_current_driver), db: Session = Depends(get_db)):
    active = db.scalars(
        _trip_query(current).where(ShipItem.status.in_(ACTIVE_TRIP_STATUSES)).order_by(ShipItem.id.desc())
    ).all()
    since = _now() - timedelta(days=cfg.recent_trip_days)
    recent = db.scalars(
        _trip_query(current)
        .where(ShipItem.status == ShipItemStatusEnum.DELIVERED, ShipItem.updated_at >= since)
        .order_by(ShipItem.updated_at.desc())
        .limit(50)
    ).all()
    return TripListResponse(
        active=[TripSummary(**_summary_fields(db, i)) for i in active],
        recent=[TripSummary(**_summary_fields(db, i)) for i in recent],
    )


@router.get("/trips/{ship_item_id}", response_model=TripDetail)
async def get_trip(ship_item_id: int, current: CurrentDriver = Depends(get_current_driver), db: Session = Depends(get_db)):
    return await _trip_detail(db, _load_trip(db, current, ship_item_id))


@router.post("/trips/{ship_item_id}/picked-up", response_model=TripActionResponse,
             summary="Container(s) loaded on the truck")
async def trip_picked_up(
    ship_item_id: int,
    current: CurrentDriver = Depends(get_current_driver),
    db: Session = Depends(get_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    item = _load_trip(db, current, ship_item_id)
    outcome = ship_item_lifecycle.mark_picked_up(db, item, _actor(current))
    await ship_item_lifecycle.run_post_commit(db, outcome, sqs_client)
    trip = await _trip_detail(db, _load_trip(db, current, ship_item_id))
    return TripActionResponse(message="Trip marked as picked up", trip=trip)


@router.post("/trips/{ship_item_id}/checkpoint", response_model=DriverCheckpointResponse,
             summary='Manual checkpoint, e.g. "At Galafi, waiting"')
async def trip_checkpoint(
    ship_item_id: int,
    payload: DriverCheckpointCreate,
    current: CurrentDriver = Depends(get_current_driver),
    db: Session = Depends(get_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    item = _load_trip(db, current, ship_item_id)
    outcome = ship_item_lifecycle.record_checkpoint(
        db, item, _actor(current), note=payload.note, latitude=payload.latitude, longitude=payload.longitude,
    )
    await ship_item_lifecycle.run_post_commit(db, outcome, sqs_client)
    return DriverCheckpointResponse(message="Checkpoint recorded", milestone_id=outcome.milestone_id)


@router.post("/trips/{ship_item_id}/documents", response_model=TripActionResponse,
             status_code=status.HTTP_201_CREATED, summary="Upload a POD / POD of documents / interchange photo or PDF")
async def trip_upload_document(
    ship_item_id: int,
    document_type: ShipItemDocumentTypeEnum = Form(..., description="Type of the document"),
    file: UploadFile = File(..., description="Photo (jpg/png) or PDF"),
    container_id: Optional[int] = Form(None, description="Container ID if the document is for a specific container"),
    current: CurrentDriver = Depends(get_current_driver),
    db: Session = Depends(get_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    size = getattr(file, "size", None)
    if size is not None and size > cfg.max_upload_mb * 1024 * 1024:
        raise CustomHTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                                  f"File is larger than {cfg.max_upload_mb} MB", code="FILE_TOO_LARGE")
    item = _load_trip(db, current, ship_item_id)
    outcome = await ship_item_lifecycle.upload_document(
        db, item, _actor(current), document_type=document_type, file=file, container_id=container_id,
    )
    await ship_item_lifecycle.run_post_commit(db, outcome, sqs_client)
    trip = await _trip_detail(db, _load_trip(db, current, ship_item_id))
    return TripActionResponse(message="Document uploaded", trip=trip)


@router.post("/trips/{ship_item_id}/delivered", response_model=TripActionResponse,
             summary="Mark the trip delivered (all required documents must be uploaded)")
async def trip_delivered(
    ship_item_id: int,
    current: CurrentDriver = Depends(get_current_driver),
    db: Session = Depends(get_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    item = _load_trip(db, current, ship_item_id)
    outcome = ship_item_lifecycle.mark_delivered(db, item, _actor(current))
    await ship_item_lifecycle.run_post_commit(db, outcome, sqs_client)
    trip = await _trip_detail(db, _load_trip(db, current, ship_item_id))
    return TripActionResponse(message="Trip marked as delivered", trip=trip)


# =========================================================================== phone GPS

def _as_utc(value: Optional[datetime], now: datetime) -> datetime:
    if value is None:
        return now
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _point_ok(ts: datetime, now: datetime) -> bool:
    return now - timedelta(hours=cfg.location_max_age_hours) <= ts <= now + timedelta(minutes=cfg.location_max_future_minutes)


@router.post("/location", response_model=DriverLocationResponse,
             summary="Phone GPS ping (for trucks without a GPS device)")
def post_location(
    payload: DriverLocationPingIn,
    current: CurrentDriver = Depends(get_current_driver),
    db: Session = Depends(get_db),
):
    now = _now()
    last = db.scalar(
        select(func.max(DriverLocationPing.created_at)).where(DriverLocationPing.driver_id == current.driver_id)
    )
    if last is not None and (now - last).total_seconds() < cfg.location_min_interval_seconds:
        raise too_many_requests(cfg.location_min_interval_seconds - (now - last).total_seconds(),
                                detail="Location sent too frequently")

    main_ts = _as_utc(payload.recorded_at, now)
    if not _point_ok(main_ts, now):
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "recorded_at is too old or in the future",
                                  code="INVALID_LOCATION_TIMESTAMP")

    # Attach to the trip in progress (picked up first, else started)
    item = db.scalars(
        select(ShipItem)
        .where(ShipItem.driver_id == current.driver_id, ShipItem.transporter_id == current.organization_id,
               ShipItem.deleted.is_(False), ShipItem.status.in_(ACTIVE_TRIP_STATUSES))
        .order_by((ShipItem.status == ShipItemStatusEnum.PICKED_UP).desc(), ShipItem.id.desc())
        .limit(1)
    ).first()

    points: List[DriverLocationPoint] = [payload, *payload.backlog]
    rows = []
    for p in points:
        ts = _as_utc(p.recorded_at, now)
        if not _point_ok(ts, now):
            continue
        rows.append(dict(
            organization_id=current.organization_id,
            driver_id=current.driver_id,
            ship_item_id=item.id if item else None,
            truck_id=item.truck_id if item else None,
            latitude=p.latitude, longitude=p.longitude,
            speed_kmh=p.speed_kmh, accuracy_m=p.accuracy_m,
            recorded_at=ts, deleted=False,
        ))
    # Core insert: no ORM flush, so no audit_log row per ping
    db.execute(insert(DriverLocationPing.__table__), rows)
    db.commit()
    return DriverLocationResponse(accepted=len(rows), ship_item_id=item.id if item else None)


# =========================================================================== transporter side

def _transporter_driver(db: Session, driver_id: int, organization_id: int) -> Driver:
    driver = db.scalars(
        select(Driver).where(Driver.id == driver_id, Driver.organization_id == organization_id,
                             Driver.deleted.is_(False))
    ).first()
    if driver is None:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Driver not found", code="DRIVER_NOT_FOUND")
    return driver


@router.post("/transporter/drivers/{driver_id}/invite", response_model=DriverInviteResponse,
             dependencies=[Depends(transporter_only)], summary="Send the driver an SMS with the app link")
async def invite_driver(
    driver_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    driver = _transporter_driver(db, driver_id, organization_id)
    if driver.status != DriverStatusEnum.ACTIVE:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "Only active drivers can use the driver app",
                                  code="DRIVER_NOT_ACTIVE")
    phone = normalize_phone(driver.phone_number)
    if not phone:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST,
                                  "Driver phone number is not a valid mobile number", code="INVALID_DRIVER_PHONE")
    try:
        user_id = int(current_user.get("sub"))
    except (TypeError, ValueError):
        user_id = None
    try:
        message = driver_auth.build_invite_message(db, driver, invited_by_user_id=user_id)
    except HTTPException:
        db.commit()
        raise
    db.commit()
    await sqs_client.publish_message(message_body=message)
    return DriverInviteResponse(message="Invitation sent", driver_id=driver.id,
                                phone_masked=mask_phone(phone), app_url=cfg.app_download_url)


@router.delete("/transporter/drivers/{driver_id}/sessions", response_model=DriverSessionsRevokedResponse,
               dependencies=[Depends(transporter_only)], summary="Sign the driver out of the app everywhere")
def revoke_driver_sessions(
    driver_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_db),
):
    driver = _transporter_driver(db, driver_id, organization_id)
    revoked = driver_auth.revoke_all_for_driver(db, driver.id, reason="revoked_by_transporter")
    db.commit()
    return DriverSessionsRevokedResponse(message="Driver signed out everywhere", driver_id=driver.id,
                                         revoked_refresh_tokens=revoked)
