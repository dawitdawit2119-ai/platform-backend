"""
Incidents (breakdown, accident, theft, damage, delay, customs) and damage / loss claims.

Rules
- Every function takes the caller's Session and only flushes. The endpoint owns the transaction
  (`transaction(db)` below) and publishes the returned SQS notification bodies after commit.
- Access is explicit (never "user-aware" repositories):
    incident: staff -> all; shipper -> incidents on its ships; transporter -> incidents on its ship items
              (or reported by it)
    claim:    staff -> all; shipper -> claims it filed; transporter -> non-draft claims against it
  "Not yours" is a 404, like src/services/ship_access.py.
- State changes lock the row (SELECT ... FOR UPDATE) and re-check the state after locking.
- Claims against a transporter put the ship item's TransporterPayable ON_HOLD on submit
  (CLAIMS_HOLD_PAYABLE_ON_SUBMIT) through settlement_service.hold_payable / release_payable.
  The approved deduction is stored on the claim; the finance flow applies it later with
  `pending_claim_deductions` + `mark_claim_deductions_applied` (see the bottom of this module).
"""
from __future__ import annotations

import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from fastapi import UploadFile, status
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from src.core.app_logging import logger
from src.core.exception.database_exceptions import map_sqlalchemy_exception
from src.core.exceptions import CustomHTTPException
from src.core.settings.claims_settings import claims_settings
from src.domain.enums.claims import (
    ClaimAgainstPartyEnum,
    ClaimDecisionEnum,
    ClaimStatusEnum,
    IncidentSeverityEnum,
    IncidentStatusEnum,
    IncidentTypeEnum,
)
from src.domain.enums.finance import PayableStatusEnum, ShipInsuranceStatusEnum
from src.domain.enums.tracking import AlertSeverityEnum, MilestoneSourceEnum, MilestoneTypeEnum, TruckAlertTypeEnum
from src.domain.enums.user import UserTypeEnum
from src.models.claims import Claim, Incident, IncidentAttachment
from src.models.finance import ShipInsurance, TransporterPayable
from src.models.models import Container, Ship, ShipItem, ShipItemContainer
from src.models.tracking import TruckAlert
from src.services.notifications import build_notification_message
from src.services.ship_access import (
    ACCESS_SHIPPER,
    ACCESS_STAFF,
    ACCESS_TRANSPORTER,
    Caller,
    authorize_ship,
)

ZERO = Decimal("0.00")
CENT = Decimal("0.01")

# Notification events (templates are keyed by these strings)
EVENT_INCIDENT_REPORTED = "incident_reported"
EVENT_INCIDENT_UPDATED = "incident_updated"
EVENT_CLAIM_SUBMITTED = "claim_submitted"
EVENT_CLAIM_DECIDED = "claim_decided"
EVENT_CLAIM_SETTLED = "claim_settled"

CLAIM_HOLD_REASON_PREFIX = "Claim "
INCIDENT_S3_PREFIX = "incident_attachments/"

OPEN_INCIDENT_STATUSES = (IncidentStatusEnum.OPEN, IncidentStatusEnum.INVESTIGATING)
OPEN_CLAIM_STATUSES = (ClaimStatusEnum.SUBMITTED, ClaimStatusEnum.UNDER_REVIEW)
DECIDABLE_CLAIM_STATUSES = (ClaimStatusEnum.SUBMITTED, ClaimStatusEnum.UNDER_REVIEW)
DEDUCTIBLE_CLAIM_STATUSES = (ClaimStatusEnum.APPROVED, ClaimStatusEnum.SETTLED)
LINKABLE_INSURANCE_STATUSES = (ShipInsuranceStatusEnum.ACTIVE, ShipInsuranceStatusEnum.CLAIMED)

_SHIPPER = UserTypeEnum.SHIPPER.value
_TRANSPORTER = UserTypeEnum.TRANSPORTER.value

ALERT_TO_INCIDENT_TYPE = {
    TruckAlertTypeEnum.ROUTE_DEVIATION: IncidentTypeEnum.OTHER,
    TruckAlertTypeEnum.UNUSUAL_STOP: IncidentTypeEnum.DELAY,
    TruckAlertTypeEnum.NIGHT_STOP: IncidentTypeEnum.DELAY,
    TruckAlertTypeEnum.LATE: IncidentTypeEnum.DELAY,
}
ALERT_TO_INCIDENT_SEVERITY = {
    AlertSeverityEnum.LOW: IncidentSeverityEnum.LOW,
    AlertSeverityEnum.MEDIUM: IncidentSeverityEnum.MEDIUM,
    AlertSeverityEnum.HIGH: IncidentSeverityEnum.HIGH,
    AlertSeverityEnum.CRITICAL: IncidentSeverityEnum.CRITICAL,
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def q2(value: Any) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENT, rounding=ROUND_HALF_UP)


def _as_aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _bad(message: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(status.HTTP_400_BAD_REQUEST, message, code=code)


def _not_found(message: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(status.HTTP_404_NOT_FOUND, message, code=code)


def _conflict(message: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(status.HTTP_409_CONFLICT, message, code=code)


def _forbidden(message: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(status.HTTP_403_FORBIDDEN, message, code=code)


def _lock(db: Session, model, id: int):
    stmt = (
        select(model)
        .where(model.id == id, model.deleted.is_(False))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return db.scalars(stmt).one_or_none()


@contextmanager
def transaction(db: Session) -> Iterator[Session]:
    """Commit once at the end of the block, roll back on any error."""
    try:
        yield db
        db.commit()
    except Exception as exc:
        db.rollback()
        if isinstance(exc, SQLAlchemyError):
            raise map_sqlalchemy_exception(exc) from exc
        raise


def paginate(db: Session, stmt, page: int, per_page: int, order_by) -> Tuple[list, int, int]:
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
    items = list(db.scalars(stmt.order_by(*order_by).offset((page - 1) * per_page).limit(per_page)).all())
    pages = (total + per_page - 1) // per_page if total else 0
    return items, total, pages


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt else None


def _ops_recipients() -> List[Dict[str, Any]]:
    email = claims_settings.ops_notification_email
    if not email:
        try:
            from src.core.settings.finance_settings import finance_settings
            email = finance_settings.ops_notification_email
        except Exception:  # noqa: BLE001
            email = None
    return [{"email": email}] if email else []


def _messages(event: str, org_ids: Sequence[Optional[int]], context: Dict[str, Any],
              exclude_org_id: Optional[int] = None, include_ops: bool = True) -> List[Dict[str, Any]]:
    """One SQS body for the parties (orgs) and one email-only body for the CS / ops inbox."""
    seen, recipients = set(), []
    for org_id in org_ids:
        if org_id is None or org_id == exclude_org_id or org_id in seen:
            continue
        seen.add(org_id)
        recipients.append({"organization_id": org_id})
    out = []
    if recipients:
        out.append(build_notification_message(event, recipients, context))
    ops = _ops_recipients() if include_ops else []
    if ops:
        out.append(build_notification_message(event, ops, context, channels=["email"]))
    # CS log (always, even without an ops inbox)
    logger.info(f"[claims] {event}: {context}")
    return out


def _require_party_role(caller: Caller) -> None:
    if not (caller.is_staff or caller.role in (_SHIPPER, _TRANSPORTER)):
        raise _forbidden("You do not have permission to access incidents", "FORBIDDEN")


# ---------------------------------------------------------------------------
# Incidents: access
# ---------------------------------------------------------------------------
def _incident_visibility(caller: Caller):
    """WHERE clause limiting incidents to what the caller may see (None = everything)."""
    if caller.is_staff:
        return None
    org = caller.organization_id
    if org is None:
        return Incident.id.is_(None)  # nothing
    if caller.role == _SHIPPER:
        return Incident.shipper_organization_id == org
    if caller.role == _TRANSPORTER:
        return or_(Incident.transporter_organization_id == org, Incident.reported_by_organization_id == org)
    return Incident.id.is_(None)


def get_incident_for(db: Session, caller: Caller, incident_id: int, lock: bool = False) -> Incident:
    _require_party_role(caller)
    if lock:
        incident = _lock(db, Incident, incident_id)
    else:
        incident = db.scalars(
            select(Incident).where(Incident.id == incident_id, Incident.deleted.is_(False))
        ).first()
    if incident is None or not _can_see_incident(caller, incident):
        raise _not_found("Incident not found", "INCIDENT_NOT_FOUND")
    return incident


def _can_see_incident(caller: Caller, incident: Incident) -> bool:
    if caller.is_staff:
        return True
    org = caller.organization_id
    if org is None:
        return False
    if caller.role == _SHIPPER:
        return incident.shipper_organization_id == org
    if caller.role == _TRANSPORTER:
        return org in (incident.transporter_organization_id, incident.reported_by_organization_id)
    return False


def _incident_context(db: Session, incident: Incident, **extra) -> Dict[str, Any]:
    ship = db.get(Ship, incident.ship_id)
    ctx = {
        "incident_id": incident.id,
        "ship_id": incident.ship_id,
        "tracking_number": ship.tracking_number if ship else None,
        "ship_item_id": incident.ship_item_id,
        "container_id": incident.container_id,
        "incident_type": incident.type.value,
        "severity": incident.severity.value,
        "status": incident.status.value,
        "title": incident.title,
        "occurred_at": _iso(incident.occurred_at),
        "location_description": incident.location_description,
        "latitude": incident.latitude,
        "longitude": incident.longitude,
        "reported_by_role": incident.reported_by_role,
        "description": (incident.description or "")[:300] or None,
    }
    ctx.update(extra)
    return ctx


# ---------------------------------------------------------------------------
# Incidents: report / update
# ---------------------------------------------------------------------------
def _ship_item_on_ship(db: Session, ship_id: int, ship_item_id: int) -> ShipItem:
    item = db.get(ShipItem, ship_item_id)
    if item is None or item.deleted or item.ship_id != ship_id:
        raise _not_found("Ship item not found on this ship", "SHIP_ITEM_NOT_FOUND")
    return item


def _check_container(db: Session, ship_id: int, container_id: int, item: Optional[ShipItem]) -> Container:
    container = db.get(Container, container_id)
    if container is None or container.deleted or container.ship_id != ship_id:
        raise _not_found("Container not found on this ship", "CONTAINER_NOT_FOUND")
    if item is not None:
        linked = db.scalar(
            select(func.count(ShipItemContainer.id)).where(
                ShipItemContainer.ship_item_id == item.id,
                ShipItemContainer.container_id == container_id,
                ShipItemContainer.deleted.is_(False),
            )
        )
        if not linked:
            raise _bad("Container is not part of this ship item", "CONTAINER_NOT_IN_SHIP_ITEM")
    return container


def _check_occurred_at(occurred_at: Optional[datetime]) -> datetime:
    now = utcnow()
    if occurred_at is None:
        return now
    occurred_at = _as_aware(occurred_at)
    if occurred_at > now + timedelta(minutes=5):
        raise _bad("occurred_at cannot be in the future", "INCIDENT_OCCURRED_IN_FUTURE")
    return occurred_at


def _record_milestone(db: Session, incident: Incident, item: Optional[ShipItem], user_id: int) -> None:
    """MANUAL milestone on the ship item timeline. Best-effort, in a savepoint so it never blocks the report."""
    if item is None or not claims_settings.record_incident_milestone:
        return
    try:
        from src.services.tracking.hooks import record_item_milestone

        with db.begin_nested():
            note = f"Incident reported: {incident.type.value.replace('_', ' ')} ({incident.severity.value})"
            if incident.location_description:
                note = f"{note} - {incident.location_description}"
            incident.milestone_id = record_item_milestone(
                db, item, MilestoneTypeEnum.MANUAL, MilestoneSourceEnum.MANUAL,
                occurred_at=incident.occurred_at, latitude=incident.latitude, longitude=incident.longitude,
                note=note[:500], created_by=user_id, use_truck_position=incident.latitude is None,
            )
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[claims] milestone for incident {incident.id} failed: {exc}")


def _create_incident(
    db: Session,
    caller: Caller,
    ship: Ship,
    item: Optional[ShipItem],
    *,
    type: IncidentTypeEnum,
    severity: IncidentSeverityEnum,
    occurred_at: datetime,
    container_id: Optional[int] = None,
    title: Optional[str] = None,
    description: Optional[str] = None,
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
    location_description: Optional[str] = None,
    truck_alert_id: Optional[int] = None,
) -> Tuple[Incident, List[Dict[str, Any]]]:
    incident = Incident(
        ship_id=ship.id,
        ship_item_id=item.id if item else None,
        container_id=container_id,
        truck_id=item.truck_id if item else None,
        driver_id=item.driver_id if item else None,
        shipper_organization_id=ship.shipper_id,
        transporter_organization_id=item.transporter_id if item else None,
        truck_alert_id=truck_alert_id,
        type=type,
        severity=severity,
        status=IncidentStatusEnum.OPEN,
        title=title,
        description=description,
        occurred_at=occurred_at,
        latitude=latitude,
        longitude=longitude,
        location_description=location_description,
        reported_by_user_id=caller.user_id,
        reported_by_organization_id=caller.organization_id,
        reported_by_role=caller.role,
    )
    db.add(incident)
    db.flush()
    _record_milestone(db, incident, item, caller.user_id)
    db.flush()

    messages = _messages(
        EVENT_INCIDENT_REPORTED,
        [incident.shipper_organization_id, incident.transporter_organization_id],
        _incident_context(db, incident),
        exclude_org_id=None if caller.is_staff else caller.organization_id,
    )
    return incident, messages


def report_incident(db: Session, caller: Caller, payload) -> Tuple[Incident, List[Dict[str, Any]]]:
    """payload: IncidentCreate."""
    _require_party_role(caller)
    access = authorize_ship(db, caller, payload.ship_id, allow=(ACCESS_SHIPPER, ACCESS_STAFF, ACCESS_TRANSPORTER))
    item: Optional[ShipItem] = None
    if access.kind == ACCESS_TRANSPORTER:
        if payload.ship_item_id is None:
            raise _bad("ship_item_id is required", "SHIP_ITEM_REQUIRED")
        if payload.ship_item_id not in access.transporter_ship_item_ids:
            raise _not_found("Ship item not found on this ship", "SHIP_ITEM_NOT_FOUND")
    if payload.ship_item_id is not None:
        item = _ship_item_on_ship(db, access.ship.id, payload.ship_item_id)
    if payload.container_id is not None:
        _check_container(db, access.ship.id, payload.container_id, item)

    return _create_incident(
        db, caller, access.ship, item,
        type=payload.type,
        severity=payload.severity,
        occurred_at=_check_occurred_at(payload.occurred_at),
        container_id=payload.container_id,
        title=payload.title,
        description=payload.description,
        latitude=payload.latitude,
        longitude=payload.longitude,
        location_description=payload.location_description,
    )


def incident_from_alert(
    db: Session,
    alert_id: int,
    actor: Caller,
    type: Optional[IncidentTypeEnum] = None,
    severity: Optional[IncidentSeverityEnum] = None,
    description: Optional[str] = None,
) -> Tuple[Incident, bool, List[Dict[str, Any]]]:
    """
    Raise an incident from a TruckAlert (CS: any alert; transporter: its own alerts).
    Idempotent: returns (existing incident, False, []) if the alert already has one.
    """
    if not (actor.is_staff or actor.role == _TRANSPORTER):
        raise _forbidden("Only CS or the transporter can raise an incident from an alert", "FORBIDDEN")
    alert = _lock(db, TruckAlert, alert_id)  # serialises concurrent requests for the same alert
    if alert is None or (not actor.is_staff and (
        actor.organization_id is None or alert.transporter_id != actor.organization_id
    )):
        raise _not_found("Alert not found", "ALERT_NOT_FOUND")

    existing = db.scalars(
        select(Incident).where(Incident.truck_alert_id == alert.id, Incident.deleted.is_(False))
    ).first()
    if existing is not None:
        return existing, False, []

    if alert.ship_id is None:
        raise _bad("The alert is not linked to a shipment", "ALERT_WITHOUT_SHIP")
    ship = db.get(Ship, alert.ship_id)
    if ship is None or ship.deleted:
        raise _not_found("Ship not found", "SHIP_NOT_FOUND")
    item = db.get(ShipItem, alert.ship_item_id) if alert.ship_item_id else None
    if item is not None and (item.deleted or item.ship_id != ship.id):
        item = None
    if not actor.is_staff and item is not None and item.transporter_id != actor.organization_id:
        raise _not_found("Alert not found", "ALERT_NOT_FOUND")

    alert_label = alert.type.value.replace("_", " ")
    incident, messages = _create_incident(
        db, actor, ship, item,
        type=type or ALERT_TO_INCIDENT_TYPE.get(alert.type, IncidentTypeEnum.OTHER),
        severity=severity or ALERT_TO_INCIDENT_SEVERITY.get(alert.severity, IncidentSeverityEnum.MEDIUM),
        occurred_at=_as_aware(alert.started_at),
        title=f"From GPS alert: {alert_label}"[:255],
        description=description or (alert.acknowledgement_note or None),
        latitude=alert.latitude,
        longitude=alert.longitude,
        truck_alert_id=alert.id,
    )
    # Driver from the alert if the item has none
    if incident.driver_id is None and alert.driver_id:
        incident.driver_id = alert.driver_id
    if incident.truck_id is None and alert.truck_id:
        incident.truck_id = alert.truck_id
    db.flush()
    return incident, True, messages


_DETAIL_FIELDS = ("severity", "title", "description", "occurred_at", "latitude", "longitude", "location_description")


def update_incident(db: Session, caller: Caller, incident_id: int, payload) -> Tuple[Incident, List[Dict[str, Any]]]:
    """
    payload: IncidentUpdate.
    - details: the reporting organization or staff, while the incident is not closed
    - status: staff -> any (reopen included); a party -> RESOLVED only, from open / investigating
    """
    incident = get_incident_for(db, caller, incident_id, lock=True)
    data = payload.model_dump(exclude_unset=True)
    old_status = incident.status
    is_reporter = caller.organization_id is not None and caller.organization_id == incident.reported_by_organization_id

    if incident.status == IncidentStatusEnum.CLOSED and not caller.is_staff:
        raise _conflict("The incident is closed", "INCIDENT_CLOSED")

    details = {k: data[k] for k in _DETAIL_FIELDS if k in data}
    if details:
        if not (caller.is_staff or is_reporter):
            raise _forbidden("Only the reporter or CS can edit the incident details", "INCIDENT_EDIT_FORBIDDEN")
        if "occurred_at" in details:
            if details["occurred_at"] is None:
                raise _bad("occurred_at cannot be empty", "INVALID_OCCURRED_AT")
            details["occurred_at"] = _check_occurred_at(details["occurred_at"])
        if "severity" in details and details["severity"] is None:
            raise _bad("severity cannot be empty", "INVALID_SEVERITY")
        for k, v in details.items():
            setattr(incident, k, v)

    new_status = data.get("status")
    if new_status is not None and new_status != old_status:
        if not caller.is_staff:
            if new_status != IncidentStatusEnum.RESOLVED or old_status not in OPEN_INCIDENT_STATUSES:
                raise _forbidden("Only CS can change the incident to this status", "INCIDENT_STATUS_FORBIDDEN")
        now = utcnow()
        if new_status in (IncidentStatusEnum.RESOLVED, IncidentStatusEnum.CLOSED):
            if new_status == IncidentStatusEnum.RESOLVED or incident.resolved_at is None:
                incident.resolved_at = now
                incident.resolved_by_user_id = caller.user_id
            incident.closed_at = now if new_status == IncidentStatusEnum.CLOSED else None
        else:  # reopen / investigating
            incident.resolved_at = None
            incident.resolved_by_user_id = None
            incident.closed_at = None
        incident.status = new_status

    note_changed = "resolution_note" in data and data["resolution_note"] != incident.resolution_note
    if "resolution_note" in data:
        if not (caller.is_staff or is_reporter or new_status == IncidentStatusEnum.RESOLVED):
            raise _forbidden("Only the reporter or CS can write the resolution note", "INCIDENT_EDIT_FORBIDDEN")
        incident.resolution_note = data["resolution_note"]

    db.flush()
    messages: List[Dict[str, Any]] = []
    if incident.status != old_status or note_changed:
        messages = _messages(
            EVENT_INCIDENT_UPDATED,
            [incident.shipper_organization_id, incident.transporter_organization_id],
            _incident_context(db, incident, previous_status=old_status.value,
                              resolution_note=incident.resolution_note),
            exclude_org_id=None if caller.is_staff else caller.organization_id,
        )
    return incident, messages


def list_incidents(
    db: Session,
    caller: Caller,
    page: int,
    per_page: int,
    ship_id: Optional[int] = None,
    ship_item_id: Optional[int] = None,
    status_: Optional[IncidentStatusEnum] = None,
    type_: Optional[IncidentTypeEnum] = None,
    severity: Optional[IncidentSeverityEnum] = None,
) -> Tuple[List[Incident], int, int]:
    _require_party_role(caller)
    stmt = select(Incident).where(Incident.deleted.is_(False))
    vis = _incident_visibility(caller)
    if vis is not None:
        stmt = stmt.where(vis)
    if ship_id is not None:
        stmt = stmt.where(Incident.ship_id == ship_id)
    if ship_item_id is not None:
        stmt = stmt.where(Incident.ship_item_id == ship_item_id)
    if status_ is not None:
        stmt = stmt.where(Incident.status == status_)
    if type_ is not None:
        stmt = stmt.where(Incident.type == type_)
    if severity is not None:
        stmt = stmt.where(Incident.severity == severity)
    return paginate(db, stmt, page, per_page, (Incident.occurred_at.desc(), Incident.id.desc()))


def attachment_counts(db: Session, incident_ids: Sequence[int]) -> Dict[int, int]:
    if not incident_ids:
        return {}
    rows = db.execute(
        select(IncidentAttachment.incident_id, func.count(IncidentAttachment.id))
        .where(IncidentAttachment.incident_id.in_(list(incident_ids)), IncidentAttachment.deleted.is_(False))
        .group_by(IncidentAttachment.incident_id)
    ).all()
    return {r[0]: int(r[1]) for r in rows}


# ---------------------------------------------------------------------------
# Incident attachments (S3)
# ---------------------------------------------------------------------------
async def upload_incident_attachment(
    db: Session, caller: Caller, incident_id: int, file: UploadFile, description: Optional[str] = None
) -> IncidentAttachment:
    """Uploads to S3 and adds the row (flush only). The endpoint commits; on failure it deletes the S3 object."""
    from pathlib import Path

    from src.services.document import s3_service

    incident = get_incident_for(db, caller, incident_id)
    if incident.status == IncidentStatusEnum.CLOSED and not caller.is_staff:
        raise _conflict("The incident is closed", "INCIDENT_CLOSED")
    count = attachment_counts(db, [incident.id]).get(incident.id, 0)
    if count >= claims_settings.max_attachments_per_incident:
        raise _bad(
            f"An incident can have at most {claims_settings.max_attachments_per_incident} attachments",
            "INCIDENT_ATTACHMENT_LIMIT",
        )
    file_name = file.filename
    content_type = file.content_type
    object_key = str(await s3_service.upload_file_with_upload_prefix(
        file, public=False, s3_upload_prefix=INCIDENT_S3_PREFIX
    ))
    att = IncidentAttachment(
        incident_id=incident.id,
        file_path=object_key,
        file_ext=Path(file_name or "").suffix.lower()[:10],
        file_name=(file_name or "")[:255] or None,
        content_type=(content_type or "")[:100] or None,
        description=(description or "").strip()[:500] or None,
        uploaded_by_user_id=caller.user_id,
        uploaded_by_organization_id=caller.organization_id,
    )
    db.add(att)
    db.flush()
    return att


def list_incident_attachments(db: Session, caller: Caller, incident_id: int) -> List[IncidentAttachment]:
    incident = get_incident_for(db, caller, incident_id)
    return list(db.scalars(
        select(IncidentAttachment)
        .where(IncidentAttachment.incident_id == incident.id, IncidentAttachment.deleted.is_(False))
        .order_by(IncidentAttachment.id)
    ).all())


def delete_incident_attachment(db: Session, caller: Caller, incident_id: int, attachment_id: int) -> IncidentAttachment:
    """Soft delete (the S3 object is kept as evidence). Uploader's organization or staff only."""
    incident = get_incident_for(db, caller, incident_id)
    att = _lock(db, IncidentAttachment, attachment_id)
    if att is None or att.incident_id != incident.id:
        raise _not_found("Attachment not found", "INCIDENT_ATTACHMENT_NOT_FOUND")
    if not caller.is_staff:
        if incident.status == IncidentStatusEnum.CLOSED:
            raise _conflict("The incident is closed", "INCIDENT_CLOSED")
        if caller.organization_id is None or att.uploaded_by_organization_id != caller.organization_id:
            raise _forbidden("Only the uploader or CS can delete this attachment", "ATTACHMENT_DELETE_FORBIDDEN")
    att.deleted = True
    db.flush()
    return att


# ---------------------------------------------------------------------------
# Claims: access
# ---------------------------------------------------------------------------
def _claim_visibility(caller: Caller):
    if caller.is_staff:
        return None
    org = caller.organization_id
    if org is None:
        return Claim.id.is_(None)
    if caller.role == _SHIPPER:
        return Claim.claimant_organization_id == org
    if caller.role == _TRANSPORTER:
        return and_(Claim.against_organization_id == org, Claim.status != ClaimStatusEnum.DRAFT)
    return Claim.id.is_(None)


def _can_see_claim(caller: Caller, claim: Claim) -> bool:
    if caller.is_staff:
        return True
    org = caller.organization_id
    if org is None:
        return False
    if caller.role == _SHIPPER:
        return claim.claimant_organization_id == org
    if caller.role == _TRANSPORTER:
        return claim.against_organization_id == org and claim.status != ClaimStatusEnum.DRAFT
    return False


def get_claim_for(db: Session, caller: Caller, claim_id: int, lock: bool = False) -> Claim:
    _require_party_role(caller)
    claim = _lock(db, Claim, claim_id) if lock else db.scalars(
        select(Claim).where(Claim.id == claim_id, Claim.deleted.is_(False))
    ).first()
    if claim is None or not _can_see_claim(caller, claim):
        raise _not_found("Claim not found", "CLAIM_NOT_FOUND")
    return claim


def _is_claimant(caller: Caller, claim: Claim) -> bool:
    return caller.is_staff or (
        caller.role == _SHIPPER and caller.organization_id is not None
        and caller.organization_id == claim.claimant_organization_id
    )


def _claim_context(db: Session, claim: Claim, **extra) -> Dict[str, Any]:
    ship = db.get(Ship, claim.ship_id)
    ctx = {
        "claim_id": claim.id,
        "claim_number": claim.claim_number,
        "incident_id": claim.incident_id,
        "ship_id": claim.ship_id,
        "tracking_number": ship.tracking_number if ship else None,
        "ship_item_id": claim.ship_item_id,
        "claim_type": claim.claim_type.value,
        "against_party": claim.against_party.value,
        "status": claim.status.value,
        "claimed_amount": str(q2(claim.claimed_amount)),
        "approved_amount": str(q2(claim.approved_amount)) if claim.approved_amount is not None else None,
        "currency": claim.currency,
        "decision_note": claim.decision_note,
    }
    ctx.update(extra)
    return ctx


def _generate_claim_number(db: Session) -> str:
    for _ in range(10):
        number = f"CLM-{utcnow():%Y%m%d}-{secrets.token_hex(3).upper()}"
        if not db.scalar(select(func.count(Claim.id)).where(Claim.claim_number == number)):
            return number
    raise _conflict("Could not generate a claim number, please retry", "CLAIM_NUMBER_COLLISION")


def _linkable_insurance(db: Session, ship_id: int, lock: bool = False) -> Optional[ShipInsurance]:
    stmt = select(ShipInsurance).where(
        ShipInsurance.ship_id == ship_id,
        ShipInsurance.deleted.is_(False),
        ShipInsurance.status.in_(LINKABLE_INSURANCE_STATUSES),
    ).order_by(ShipInsurance.id.desc())
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    return db.scalars(stmt).first()


# ---------------------------------------------------------------------------
# Claims: create / update / submit
# ---------------------------------------------------------------------------
def create_claim(db: Session, caller: Caller, payload) -> Tuple[Claim, List[Dict[str, Any]]]:
    """payload: ClaimCreate. Shipper (own incidents) or staff (on behalf of the ship's shipper)."""
    if not (caller.is_staff or caller.role == _SHIPPER):
        raise _forbidden("Only the shipper or CS can file a claim", "FORBIDDEN")
    incident = get_incident_for(db, caller, payload.incident_id)
    ship = db.get(Ship, incident.ship_id)
    if ship is None or ship.deleted:
        raise _not_found("Ship not found", "SHIP_NOT_FOUND")

    against_org_id: Optional[int] = None
    if payload.against_party == ClaimAgainstPartyEnum.TRANSPORTER:
        if incident.transporter_organization_id is None or incident.ship_item_id is None:
            raise _bad("The incident is not linked to a transporter's ship item", "CLAIM_NO_TRANSPORTER")
        against_org_id = incident.transporter_organization_id

    insurance = _linkable_insurance(db, ship.id)
    if payload.against_party == ClaimAgainstPartyEnum.INSURER and insurance is None:
        raise _bad("The ship has no active cargo insurance", "NO_ACTIVE_INSURANCE")

    claim = Claim(
        claim_number=_generate_claim_number(db),
        incident_id=incident.id,
        ship_id=ship.id,
        ship_item_id=incident.ship_item_id,
        claimant_organization_id=ship.shipper_id,
        against_party=payload.against_party,
        against_organization_id=against_org_id,
        ship_insurance_id=insurance.id if insurance else None,
        claim_type=payload.claim_type,
        description=payload.description,
        claimed_amount=q2(payload.claimed_amount),
        currency=payload.currency or (insurance.currency if insurance and payload.against_party ==
                                      ClaimAgainstPartyEnum.INSURER else claims_settings.default_currency),
        status=ClaimStatusEnum.DRAFT,
        created_by_user_id=caller.user_id,
    )
    db.add(claim)
    db.flush()
    messages: List[Dict[str, Any]] = []
    if payload.submit:
        messages = _submit(db, caller, claim)
    return claim, messages


def update_claim(db: Session, caller: Caller, claim_id: int, payload) -> Claim:
    claim = get_claim_for(db, caller, claim_id, lock=True)
    if not _is_claimant(caller, claim):
        raise _forbidden("Only the claimant or CS can edit this claim", "CLAIM_EDIT_FORBIDDEN")
    if claim.status != ClaimStatusEnum.DRAFT:
        raise _conflict("Only draft claims can be edited", "CLAIM_NOT_DRAFT")
    data = payload.model_dump(exclude_unset=True)
    for key in ("claim_type", "description", "currency"):
        if key in data:
            if key != "description" and data[key] is None:
                raise _bad(f"{key} cannot be empty", "INVALID_CLAIM_FIELD")
            setattr(claim, key, data[key])
    if "claimed_amount" in data:
        if data["claimed_amount"] is None:
            raise _bad("claimed_amount cannot be empty", "INVALID_CLAIM_FIELD")
        claim.claimed_amount = q2(data["claimed_amount"])
    db.flush()
    return claim


def submit_claim(db: Session, caller: Caller, claim_id: int) -> Tuple[Claim, List[Dict[str, Any]]]:
    claim = get_claim_for(db, caller, claim_id, lock=True)
    if not _is_claimant(caller, claim):
        raise _forbidden("Only the claimant or CS can submit this claim", "CLAIM_SUBMIT_FORBIDDEN")
    return claim, _submit(db, caller, claim)


def _submit(db: Session, caller: Caller, claim: Claim) -> List[Dict[str, Any]]:
    if claim.status != ClaimStatusEnum.DRAFT:
        raise _conflict(f"Claim is {claim.status.value}, not draft", "CLAIM_NOT_DRAFT")
    claim.status = ClaimStatusEnum.SUBMITTED
    claim.submitted_at = utcnow()
    claim.submitted_by_user_id = caller.user_id

    if claim.against_party == ClaimAgainstPartyEnum.TRANSPORTER:
        _hold_payable_for_claim(db, claim)
    elif claim.against_party == ClaimAgainstPartyEnum.INSURER:
        insurance = _linkable_insurance(db, claim.ship_id, lock=True)
        if insurance is None:
            raise _bad("The ship has no active cargo insurance", "NO_ACTIVE_INSURANCE")
        claim.ship_insurance_id = insurance.id
        if insurance.status == ShipInsuranceStatusEnum.ACTIVE:
            insurance.status = ShipInsuranceStatusEnum.CLAIMED
    db.flush()
    return _messages(
        EVENT_CLAIM_SUBMITTED,
        [claim.against_organization_id, claim.claimant_organization_id],
        _claim_context(db, claim),
        exclude_org_id=None if caller.is_staff else caller.organization_id,
    )


# ---------------------------------------------------------------------------
# Claims: CS review / decide / settle
# ---------------------------------------------------------------------------
def _require_staff(caller: Caller) -> None:
    if not caller.is_staff:
        raise _forbidden("Only CS can do this", "FORBIDDEN")


def start_review(db: Session, caller: Caller, claim_id: int, note: Optional[str] = None) -> Claim:
    _require_staff(caller)
    claim = get_claim_for(db, caller, claim_id, lock=True)
    if claim.status != ClaimStatusEnum.SUBMITTED:
        raise _conflict(f"Claim is {claim.status.value}, not submitted", "CLAIM_NOT_SUBMITTED")
    claim.status = ClaimStatusEnum.UNDER_REVIEW
    claim.review_started_at = utcnow()
    if note:
        claim.decision_note = note
    db.flush()
    return claim


def decide_claim(db: Session, caller: Caller, claim_id: int, payload) -> Tuple[Claim, List[Dict[str, Any]]]:
    """payload: ClaimDecisionRequest."""
    _require_staff(caller)
    claim = get_claim_for(db, caller, claim_id, lock=True)
    if claim.status not in DECIDABLE_CLAIM_STATUSES:
        raise _conflict(f"Claim is {claim.status.value} and cannot be decided", "CLAIM_NOT_DECIDABLE")

    now = utcnow()
    if payload.decision == ClaimDecisionEnum.APPROVE:
        approved = q2(payload.approved_amount)
        if approved > q2(claim.claimed_amount):
            raise _bad("approved_amount cannot exceed the claimed amount", "APPROVED_EXCEEDS_CLAIMED")
        if claim.against_party == ClaimAgainstPartyEnum.TRANSPORTER:
            deduction = q2(payload.deduction_amount) if payload.deduction_amount is not None else approved
            if deduction > approved:
                raise _bad("deduction_amount cannot exceed the approved amount", "DEDUCTION_EXCEEDS_APPROVED")
            claim.deduction_amount = deduction
            # The payable may exist now even if it did not on submit (item delivered since)
            if deduction > 0:
                _hold_payable_for_claim(db, claim)
            elif claim.payable_hold_applied:
                _release_payable_for_claim(db, claim)  # nothing to deduct: free the payout
        elif payload.deduction_amount:
            raise _bad("deduction_amount only applies to claims against a transporter", "DEDUCTION_NOT_ALLOWED")
        claim.approved_amount = approved
        claim.status = ClaimStatusEnum.APPROVED
    else:
        claim.status = ClaimStatusEnum.REJECTED
        claim.approved_amount = None
        claim.deduction_amount = None
        if claim.against_party == ClaimAgainstPartyEnum.TRANSPORTER:
            _release_payable_for_claim(db, claim)
        elif claim.against_party == ClaimAgainstPartyEnum.INSURER:
            _revert_insurance_if_unclaimed(db, claim)

    claim.decision_note = payload.decision_note or claim.decision_note
    claim.decided_by_user_id = caller.user_id
    claim.decided_at = now
    db.flush()
    return claim, _messages(
        EVENT_CLAIM_DECIDED,
        [claim.claimant_organization_id, claim.against_organization_id],
        _claim_context(db, claim, decision=payload.decision.value,
                       deduction_amount=str(claim.deduction_amount) if claim.deduction_amount is not None else None),
    )


def settle_claim(db: Session, caller: Caller, claim_id: int, payload) -> Tuple[Claim, List[Dict[str, Any]]]:
    """payload: ClaimSettleRequest. APPROVED -> SETTLED (the claimant has been paid / compensated)."""
    _require_staff(caller)
    claim = get_claim_for(db, caller, claim_id, lock=True)
    if claim.status != ClaimStatusEnum.APPROVED:
        raise _conflict(f"Claim is {claim.status.value}, not approved", "CLAIM_NOT_APPROVED")
    claim.status = ClaimStatusEnum.SETTLED
    claim.settled_at = utcnow()
    claim.settled_by_user_id = caller.user_id
    claim.settlement_reference = payload.settlement_reference
    if payload.note:
        claim.decision_note = f"{claim.decision_note}\n{payload.note}" if claim.decision_note else payload.note
    db.flush()
    return claim, _messages(
        EVENT_CLAIM_SETTLED,
        [claim.claimant_organization_id, claim.against_organization_id],
        _claim_context(db, claim, settlement_reference=claim.settlement_reference),
    )


def list_claims(
    db: Session,
    caller: Caller,
    page: int,
    per_page: int,
    ship_id: Optional[int] = None,
    incident_id: Optional[int] = None,
    status_: Optional[ClaimStatusEnum] = None,
    against_party: Optional[ClaimAgainstPartyEnum] = None,
) -> Tuple[List[Claim], int, int]:
    _require_party_role(caller)
    stmt = select(Claim).where(Claim.deleted.is_(False))
    vis = _claim_visibility(caller)
    if vis is not None:
        stmt = stmt.where(vis)
    if ship_id is not None:
        stmt = stmt.where(Claim.ship_id == ship_id)
    if incident_id is not None:
        stmt = stmt.where(Claim.incident_id == incident_id)
    if status_ is not None:
        stmt = stmt.where(Claim.status == status_)
    if against_party is not None:
        stmt = stmt.where(Claim.against_party == against_party)
    return paginate(db, stmt, page, per_page, (Claim.created_at.desc(), Claim.id.desc()))


# ---------------------------------------------------------------------------
# Payable holds + insurance status (row locked)
# ---------------------------------------------------------------------------
def _locked_payable_for_item(db: Session, ship_item_id: int) -> Optional[TransporterPayable]:
    return db.scalars(
        select(TransporterPayable)
        .where(TransporterPayable.ship_item_id == ship_item_id, TransporterPayable.deleted.is_(False))
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()


def _is_claim_hold(payable: TransporterPayable) -> bool:
    return payable.status == PayableStatusEnum.ON_HOLD and (payable.hold_reason or "").startswith(
        CLAIM_HOLD_REASON_PREFIX
    )


def _hold_payable_for_claim(db: Session, claim: Claim, payable: Optional[TransporterPayable] = None) -> bool:
    """Link the claim to the item's payable and put it ON_HOLD. Idempotent. Returns True if held by a claim."""
    from src.services.settlement_service import hold_payable

    if claim.ship_item_id is None:
        return False
    payable = payable or _locked_payable_for_item(db, claim.ship_item_id)
    if payable is None:  # not delivered yet; finance calls apply_open_claim_holds when it creates the payable
        return False
    claim.payable_id = payable.id
    if not claims_settings.hold_payable_on_submit:
        return False
    if _is_claim_hold(payable):
        claim.payable_hold_applied = True
        return True
    if payable.status in (PayableStatusEnum.PENDING, PayableStatusEnum.APPROVED) and payable.payout_id is None:
        hold_payable(db, payable.id, f"{CLAIM_HOLD_REASON_PREFIX}{claim.claim_number} ({claim.claim_type.value})"[:500])
        claim.payable_hold_applied = True
        return True
    # PAID / in a payout / held by finance for another reason: leave it, the deduction becomes a recovery
    logger.warning(f"[claims] payable {payable.id} is {payable.status.value}; claim {claim.claim_number} not held")
    return False


def _claims_blocking_payable(db: Session, payable_id: int, exclude_claim_id: Optional[int] = None) -> int:
    stmt = select(func.count(Claim.id)).where(
        Claim.payable_id == payable_id,
        Claim.deleted.is_(False),
        or_(
            Claim.status.in_(OPEN_CLAIM_STATUSES),
            and_(
                Claim.status.in_(DEDUCTIBLE_CLAIM_STATUSES),
                Claim.deduction_amount > 0,
                Claim.deduction_applied_at.is_(None),
            ),
        ),
    )
    if exclude_claim_id is not None:
        stmt = stmt.where(Claim.id != exclude_claim_id)
    return db.scalar(stmt) or 0


def _release_payable_for_claim(db: Session, claim: Claim) -> bool:
    """Release the claim hold if no other claim still blocks the payable."""
    from src.services.settlement_service import release_payable

    if not claim.payable_hold_applied or claim.payable_id is None:
        return False
    payable = _lock(db, TransporterPayable, claim.payable_id)
    claim.payable_hold_applied = False
    if payable is None or not _is_claim_hold(payable):
        return False
    if _claims_blocking_payable(db, payable.id, exclude_claim_id=claim.id):
        return False
    release_payable(db, payable.id)
    return True


def _revert_insurance_if_unclaimed(db: Session, claim: Claim) -> None:
    """CLAIMED -> ACTIVE when the last insurer claim on the policy is rejected."""
    if claim.ship_insurance_id is None:
        return
    insurance = _lock(db, ShipInsurance, claim.ship_insurance_id)
    if insurance is None or insurance.status != ShipInsuranceStatusEnum.CLAIMED:
        return
    others = db.scalar(select(func.count(Claim.id)).where(
        Claim.ship_insurance_id == insurance.id,
        Claim.id != claim.id,
        Claim.deleted.is_(False),
        Claim.against_party == ClaimAgainstPartyEnum.INSURER,
        Claim.status.in_(OPEN_CLAIM_STATUSES + DEDUCTIBLE_CLAIM_STATUSES),
    )) or 0
    if not others:
        insurance.status = ShipInsuranceStatusEnum.ACTIVE


# ---------------------------------------------------------------------------
# For the finance owner (settlement_service) - not called from here
# ---------------------------------------------------------------------------
def has_open_claims_for_item(db: Session, ship_item_id: int) -> bool:
    """True while a claim against the item's transporter is submitted / under review, or approved with an
    unapplied deduction. Use it to block approve_payable / payouts."""
    return bool(db.scalar(select(func.count(Claim.id)).where(
        Claim.ship_item_id == ship_item_id,
        Claim.deleted.is_(False),
        Claim.against_party == ClaimAgainstPartyEnum.TRANSPORTER,
        or_(
            Claim.status.in_(OPEN_CLAIM_STATUSES),
            and_(Claim.status.in_(DEDUCTIBLE_CLAIM_STATUSES), Claim.deduction_amount > 0,
                 Claim.deduction_applied_at.is_(None)),
        ),
    )))


def apply_open_claim_holds(db: Session, payable: TransporterPayable) -> List[int]:
    """
    Call right after a TransporterPayable is created (settlement_service.on_ship_item_delivered),
    with the payable row locked/flushed. Links open claims of the item to it and puts it ON_HOLD.
    Returns the claim ids linked. Only flushes.
    """
    claims = list(db.scalars(
        select(Claim).where(
            Claim.ship_item_id == payable.ship_item_id,
            Claim.deleted.is_(False),
            Claim.against_party == ClaimAgainstPartyEnum.TRANSPORTER,
            or_(
                Claim.status.in_(OPEN_CLAIM_STATUSES),
                and_(Claim.status.in_(DEDUCTIBLE_CLAIM_STATUSES), Claim.deduction_amount > 0,
                     Claim.deduction_applied_at.is_(None)),
            ),
        ).order_by(Claim.id).with_for_update()
    ).all())
    for claim in claims:
        _hold_payable_for_claim(db, claim, payable=payable)
    db.flush()
    return [c.id for c in claims]


def pending_claim_deductions(db: Session, ship_item_id: int) -> Decimal:
    """Sum of approved, not yet applied claim deductions for the item (to subtract from the payable's net)."""
    total = db.scalar(select(func.coalesce(func.sum(Claim.deduction_amount), 0)).where(
        Claim.ship_item_id == ship_item_id,
        Claim.deleted.is_(False),
        Claim.against_party == ClaimAgainstPartyEnum.TRANSPORTER,
        Claim.status.in_(DEDUCTIBLE_CLAIM_STATUSES),
        Claim.deduction_amount > 0,
        Claim.deduction_applied_at.is_(None),
    ))
    return q2(total)


def mark_claim_deductions_applied(db: Session, ship_item_id: int, payable_id: int) -> Tuple[Decimal, List[int]]:
    """
    Lock the item's approved, unapplied deduction claims, stamp them applied to `payable_id` and return
    (total deducted, claim ids). The caller (finance) stores the total on the payable and recomputes net,
    then may release the claim hold (`release_claim_hold_if_clear`). Only flushes.
    """
    claims = list(db.scalars(
        select(Claim).where(
            Claim.ship_item_id == ship_item_id,
            Claim.deleted.is_(False),
            Claim.against_party == ClaimAgainstPartyEnum.TRANSPORTER,
            Claim.status.in_(DEDUCTIBLE_CLAIM_STATUSES),
            Claim.deduction_amount > 0,
            Claim.deduction_applied_at.is_(None),
        ).order_by(Claim.id).with_for_update().execution_options(populate_existing=True)
    ).all())
    now = utcnow()
    total = ZERO
    for claim in claims:
        claim.deduction_applied_at = now
        claim.payable_id = payable_id
        total += q2(claim.deduction_amount)
    db.flush()
    return q2(total), [c.id for c in claims]


def release_claim_hold_if_clear(db: Session, payable_id: int) -> bool:
    """Release a claim-placed hold on the payable when no claim blocks it any more. Only flushes."""
    from src.services.settlement_service import release_payable

    payable = _lock(db, TransporterPayable, payable_id)
    if payable is None or not _is_claim_hold(payable) or _claims_blocking_payable(db, payable_id):
        return False
    release_payable(db, payable_id)
    for claim in db.scalars(select(Claim).where(Claim.payable_id == payable_id, Claim.payable_hold_applied.is_(True))):
        claim.payable_hold_applied = False
    db.flush()
    return True
