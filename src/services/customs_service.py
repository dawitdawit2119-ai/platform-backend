"""
Clearing-agent assignment and customs declaration tracking.

Milestone hook for the tracking feature
---------------------------------------
Every customs status change calls the registered listeners inside the same DB transaction
(each in a SAVEPOINT, so a failing listener never breaks the status change):

    from src.services.customs_service import register_customs_status_listener, CustomsStatusChange

    def record_customs_milestone(db_session, change: CustomsStatusChange) -> None:
        ...  # e.g. add a ShipmentMilestone(ship_id=change.ship_id, code=f"customs_{change.to_status.value}",
             #      occurred_at=change.occurred_at, location=change.customs_office.value, ...)

    register_customs_status_listener(record_customs_milestone)   # at import time of the tracking module
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Callable, List, Optional

from fastapi import UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from src.api.schemas.compliance import (
    CustomsDeclarationCreateRequest,
    CustomsDeclarationResponse,
    CustomsDeclarationUpdateRequest,
    CustomsDocumentResponse,
    CustomsStatusEventResponse,
    CustomsStatusUpdateRequest,
)
from src.core.app_logging import logger
from src.core.exceptions import CustomHTTPException
from src.core.file_utils import validate_extension_from_filename
from src.domain.enums.compliance import CustomsDocumentTypeEnum, CustomsOfficeEnum, CustomsStatusEnum
from src.domain.enums.organization import OrganizationTypeEnum
from src.models.compliance import CustomsDeclaration, CustomsDocument, CustomsStatusEvent, ShipClearingAgent
from src.models.models import Organization, Ship
from src.services.document import DocumentService, s3_service
from src.services.ship_access import Caller, get_active_clearing_agent

TERMINAL_STATUSES = {CustomsStatusEnum.RELEASED}


# ---------------------------------------------------------------- listener registry (tracking hook)

@dataclass
class CustomsStatusChange:
    ship_id: int
    declaration_id: int
    declaration_number: Optional[str]
    customs_office: CustomsOfficeEnum
    from_status: Optional[CustomsStatusEnum]
    to_status: CustomsStatusEnum
    occurred_at: datetime
    actor_user_id: Optional[int]
    actor_organization_id: Optional[int]
    note: Optional[str]


CustomsStatusListener = Callable[[Session, CustomsStatusChange], None]
_listeners: List[CustomsStatusListener] = []


def register_customs_status_listener(fn: CustomsStatusListener) -> CustomsStatusListener:
    if fn not in _listeners:
        _listeners.append(fn)
    return fn


def _fire_listeners(db: Session, change: CustomsStatusChange) -> None:
    for fn in list(_listeners):
        try:
            with db.begin_nested():
                fn(db, change)
        except Exception:  # noqa: BLE001
            logger.exception("Customs status listener %s failed", getattr(fn, "__name__", fn))


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- clearing agent assignment

def get_clearing_agent_org(db: Session, org_id: int) -> Organization:
    org = db.scalars(select(Organization).where(
        Organization.id == org_id,
        Organization.deleted.is_(False),
        Organization.type == OrganizationTypeEnum.CLEARING_AGENT,
    )).first()
    if not org:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Clearing agent organization not found",
                                  code="CLEARING_AGENT_NOT_FOUND")
    return org


def list_clearing_agent_orgs(db: Session, page: int, per_page: int, name: Optional[str] = None):
    base = select(Organization).where(
        Organization.deleted.is_(False), Organization.type == OrganizationTypeEnum.CLEARING_AGENT
    )
    if name:
        base = base.where(Organization.name.ilike(f"%{name}%"))
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    items = list(db.scalars(base.order_by(Organization.name).offset((page - 1) * per_page).limit(per_page)).all())
    pages = (total + per_page - 1) // per_page if total else 0
    return items, total, pages


def assign_clearing_agent(db: Session, ship: Ship, clearing_agent_org_id: int, caller: Caller) -> ShipClearingAgent:
    get_clearing_agent_org(db, clearing_agent_org_id)
    current = get_active_clearing_agent(db, ship.id)
    if current and current.clearing_agent_id == clearing_agent_org_id:
        return current
    try:
        if current:
            current.active = False
            current.unassigned_at = _now()
            current.unassigned_by = caller.user_id
            db.flush()
        link = ShipClearingAgent(
            ship_id=ship.id, clearing_agent_id=clearing_agent_org_id, assigned_by=caller.user_id, active=True
        )
        db.add(link)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(link)
    return link


def unassign_clearing_agent(db: Session, ship: Ship, caller: Caller) -> ShipClearingAgent:
    current = get_active_clearing_agent(db, ship.id)
    if not current:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "No clearing agent is assigned to this ship",
                                  code="CLEARING_AGENT_NOT_ASSIGNED")
    current.active = False
    current.unassigned_at = _now()
    current.unassigned_by = caller.user_id
    db.commit()
    db.refresh(current)
    return current


def list_agent_ships(db: Session, agent_org_id: int, page: int, per_page: int):
    base = (
        select(ShipClearingAgent, Ship)
        .join(Ship, Ship.id == ShipClearingAgent.ship_id)
        .where(
            ShipClearingAgent.clearing_agent_id == agent_org_id,
            ShipClearingAgent.active.is_(True),
            ShipClearingAgent.deleted.is_(False),
            Ship.deleted.is_(False),
        )
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = list(db.execute(
        base.order_by(ShipClearingAgent.created_at.desc()).offset((page - 1) * per_page).limit(per_page)
    ).all())
    pages = (total + per_page - 1) // per_page if total else 0
    return rows, total, pages


def latest_customs_status(db: Session, ship_id: int) -> Optional[CustomsStatusEnum]:
    return db.scalars(
        select(CustomsDeclaration.status)
        .where(CustomsDeclaration.ship_id == ship_id, CustomsDeclaration.deleted.is_(False))
        .order_by(CustomsDeclaration.updated_at.desc())
        .limit(1)
    ).first()


# ---------------------------------------------------------------- declarations

def get_declaration_or_404(db: Session, declaration_id: int) -> CustomsDeclaration:
    decl = db.scalars(
        select(CustomsDeclaration)
        .options(selectinload(CustomsDeclaration.events), selectinload(CustomsDeclaration.documents))
        .where(CustomsDeclaration.id == declaration_id, CustomsDeclaration.deleted.is_(False))
    ).first()
    if not decl:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Customs declaration not found",
                                  code="CUSTOMS_DECLARATION_NOT_FOUND")
    return decl


def list_declarations(db: Session, ship_id: int) -> List[CustomsDeclaration]:
    return list(db.scalars(
        select(CustomsDeclaration)
        .options(selectinload(CustomsDeclaration.events), selectinload(CustomsDeclaration.documents))
        .where(CustomsDeclaration.ship_id == ship_id, CustomsDeclaration.deleted.is_(False))
        .order_by(CustomsDeclaration.id)
    ).all())


def _add_event(db: Session, decl: CustomsDeclaration, caller: Caller, from_status, to_status, note, occurred_at=None):
    ev = CustomsStatusEvent(
        declaration_id=decl.id,
        from_status=from_status,
        to_status=to_status,
        note=note,
        actor_user_id=caller.user_id,
        actor_organization_id=caller.organization_id,
        occurred_at=occurred_at or _now(),
    )
    db.add(ev)
    return ev


def create_declaration(db: Session, ship: Ship, req: CustomsDeclarationCreateRequest, caller: Caller) -> CustomsDeclaration:
    now = _now()
    try:
        decl = CustomsDeclaration(
            ship_id=ship.id,
            clearing_agent_id=caller.organization_id,
            declaration_number=req.declaration_number,
            customs_office=req.customs_office,
            status=req.status,
            duty_amount=req.duty_amount,
            duty_currency=req.duty_currency.upper(),
            status_changed_at=now,
            released_at=now if req.status == CustomsStatusEnum.RELEASED else None,
        )
        db.add(decl)
        db.flush()
        _add_event(db, decl, caller, None, req.status, req.note, now)
        _fire_listeners(db, _change(decl, None, req.status, now, caller, req.note))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return get_declaration_or_404(db, decl.id)


def update_declaration(db: Session, decl: CustomsDeclaration, req: CustomsDeclarationUpdateRequest) -> CustomsDeclaration:
    data = req.model_dump(exclude_unset=True)
    for k, v in data.items():
        if v is None and k in ("customs_office", "duty_currency"):
            continue
        setattr(decl, k, v.upper() if k == "duty_currency" and v else v)
    db.commit()
    return get_declaration_or_404(db, decl.id)


def _change(decl, from_status, to_status, occurred_at, caller: Caller, note) -> CustomsStatusChange:
    return CustomsStatusChange(
        ship_id=decl.ship_id,
        declaration_id=decl.id,
        declaration_number=decl.declaration_number,
        customs_office=decl.customs_office,
        from_status=from_status,
        to_status=to_status,
        occurred_at=occurred_at,
        actor_user_id=caller.user_id,
        actor_organization_id=caller.organization_id,
        note=note,
    )


def change_status(db: Session, decl: CustomsDeclaration, req: CustomsStatusUpdateRequest, caller: Caller):
    """Returns (declaration, from_status). Caller publishes the notification after this commits."""
    from_status = decl.status
    if req.status == from_status:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST,
                                  f"Declaration is already {from_status.value}; add a note instead",
                                  code="CUSTOMS_STATUS_UNCHANGED")
    if from_status in TERMINAL_STATUSES:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST,
                                  f"Declaration is {from_status.value}; its status can no longer change",
                                  code="CUSTOMS_STATUS_FINAL")
    occurred_at = req.occurred_at or _now()
    if occurred_at.tzinfo is None:
        occurred_at = occurred_at.replace(tzinfo=timezone.utc)
    try:
        decl.status = req.status
        decl.status_changed_at = occurred_at
        if req.duty_amount is not None:
            decl.duty_amount = req.duty_amount
        if req.declaration_number:
            decl.declaration_number = req.declaration_number
        if req.status == CustomsStatusEnum.RELEASED:
            decl.released_at = occurred_at
        _add_event(db, decl, caller, from_status, req.status, req.note, occurred_at)
        db.flush()
        _fire_listeners(db, _change(decl, from_status, req.status, occurred_at, caller, req.note))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return get_declaration_or_404(db, decl.id), from_status


def add_note(db: Session, decl: CustomsDeclaration, note: str, caller: Caller) -> CustomsStatusEvent:
    ev = _add_event(db, decl, caller, None, None, note)
    db.commit()
    db.refresh(ev)
    return ev


async def upload_document(
    db: Session, decl: CustomsDeclaration, document_type: CustomsDocumentTypeEnum, file: UploadFile, caller: Caller
) -> CustomsDocument:
    file_ext = validate_extension_from_filename(file.filename)
    original = (file.filename or "")[:255]
    key = str(await DocumentService.save_on_aws(file=file))
    doc = CustomsDocument(
        declaration_id=decl.id,
        ship_id=decl.ship_id,
        document_type=document_type,
        file_path=key,
        file_ext=file_ext,
        original_filename=original,
        uploaded_by=caller.user_id,
        uploaded_by_organization_id=caller.organization_id,
    )
    try:
        db.add(doc)
        db.flush()
        _add_event(db, decl, caller, None, None, f"Uploaded {document_type.value} document")
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(doc)
    return doc


def soft_delete_document(db: Session, decl: CustomsDeclaration, document_id: int, caller: Caller) -> None:
    doc = db.scalars(select(CustomsDocument).where(
        CustomsDocument.id == document_id,
        CustomsDocument.declaration_id == decl.id,
        CustomsDocument.deleted.is_(False),
    )).first()
    if not doc:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Customs document not found",
                                  code="CUSTOMS_DOCUMENT_NOT_FOUND")
    doc.deleted = True
    _add_event(db, decl, caller, None, None, f"Removed {doc.document_type.value} document #{doc.id}")
    db.commit()


# ---------------------------------------------------------------- responses

async def to_document_response(doc: CustomsDocument) -> CustomsDocumentResponse:
    url = None
    try:
        url = await s3_service.generate_presigned_url(doc.file_path, doc.file_ext)
    except Exception:  # noqa: BLE001
        logger.warning("Could not presign customs document %s", doc.id)
    return CustomsDocumentResponse(
        id=doc.id, declaration_id=doc.declaration_id, ship_id=doc.ship_id, document_type=doc.document_type,
        file_ext=doc.file_ext, original_filename=doc.original_filename, uploaded_by=doc.uploaded_by,
        created_at=doc.created_at, presigned_url=url,
    )


async def to_declaration_response(decl: CustomsDeclaration) -> CustomsDeclarationResponse:
    docs = [await to_document_response(d) for d in decl.documents if not d.deleted]
    events = [CustomsStatusEventResponse.model_validate(e) for e in decl.events if not e.deleted]
    return CustomsDeclarationResponse(
        id=decl.id, ship_id=decl.ship_id, clearing_agent_id=decl.clearing_agent_id,
        declaration_number=decl.declaration_number, customs_office=decl.customs_office, status=decl.status,
        duty_amount=decl.duty_amount, duty_currency=decl.duty_currency, status_changed_at=decl.status_changed_at,
        released_at=decl.released_at, created_at=decl.created_at, updated_at=decl.updated_at,
        events=events, documents=docs,
    )


def status_notification_context(ship: Ship, decl: CustomsDeclaration, from_status, note: Optional[str]) -> dict:
    return {
        "ship_id": ship.id,
        "tracking_number": ship.tracking_number,
        "declaration_id": decl.id,
        "declaration_number": decl.declaration_number,
        "customs_office": decl.customs_office.value,
        "from_status": from_status.value if from_status else None,
        "to_status": decl.status.value,
        "duty_amount": str(decl.duty_amount) if decl.duty_amount is not None else None,
        "duty_currency": decl.duty_currency,
        "note": note,
        "occurred_at": decl.status_changed_at.isoformat() if decl.status_changed_at else None,
    }
