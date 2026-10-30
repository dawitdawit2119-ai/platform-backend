"""
Clearing agents and customs declarations.

Suggested mount: api_router.include_router(customs.router, prefix="/customs", tags=["Customs"])

Access is enforced explicitly per ship (src/services/ship_access.py):
    shipper        -> only ships of their organization
    clearing agent -> only ships where their organization is the ACTIVE assigned agent
    transporter    -> only ships where they have an accepted ship item (read-only)
    CS / admin     -> all (read; notes)
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.api.schemas.compliance import (
    ClearingAgentAssignRequest,
    ClearingAgentOrganizationPaginatedResponse,
    ClearingAgentOrganizationResponse,
    ClearingAgentShipPaginatedResponse,
    ClearingAgentShipResponse,
    CustomsDeclarationCreateRequest,
    CustomsDeclarationListResponse,
    CustomsDeclarationResponse,
    CustomsDeclarationUpdateRequest,
    CustomsDocumentResponse,
    CustomsNoteRequest,
    CustomsStatusEventResponse,
    CustomsStatusUpdateRequest,
    ShipClearingAgentResponse,
)
from src.api.schemas.generic import GenericCUDResponse
from src.aws_sqs_client.dependencies import get_sqs_client
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import require_roles
from src.domain.enums.compliance import CustomsDocumentTypeEnum
from src.domain.enums.user import UserTypeEnum
from src.models.models import Container, Organization
from src.services import customs_service
from src.services.compliance_notify import safe_publish
from src.services.notifications import NotificationEvent
from src.services.ship_access import (
    ACCESS_CLEARING_AGENT,
    ACCESS_SHIPPER,
    ACCESS_STAFF,
    ACCESS_TRANSPORTER,
    Caller,
    authorize_ship,
    get_active_clearing_agent,
    get_audited_db,
    get_caller,
)

_SHIPPER = UserTypeEnum.SHIPPER.value
_AGENT = UserTypeEnum.CLEARING_AGENT.value
_TRANSPORTER = UserTypeEnum.TRANSPORTER.value
_CS = UserTypeEnum.CUSTOMER_SUPPORT.value
_ADMIN = UserTypeEnum.ADMIN.value

shipper_guard = require_roles(_SHIPPER)
agent_guard = require_roles(_AGENT)
shipper_or_staff_guard = require_roles(_SHIPPER, _CS, _ADMIN)
agent_or_staff_guard = require_roles(_AGENT, _CS, _ADMIN)
customs_read_guard = require_roles(_SHIPPER, _AGENT, _TRANSPORTER, _CS, _ADMIN)

router = APIRouter()


def _link_response(db: Session, link) -> ShipClearingAgentResponse:
    org = db.get(Organization, link.clearing_agent_id)
    return ShipClearingAgentResponse(
        id=link.id, ship_id=link.ship_id, clearing_agent_id=link.clearing_agent_id,
        clearing_agent=ClearingAgentOrganizationResponse.model_validate(org) if org else None,
        assigned_by=link.assigned_by, active=link.active, created_at=link.created_at,
        unassigned_at=link.unassigned_at,
    )


def _declaration_for(db: Session, caller: Caller, declaration_id: int, allow):
    """Load a declaration and authorize the caller on its ship (404 if not allowed)."""
    decl = customs_service.get_declaration_or_404(db, declaration_id)
    access = authorize_ship(db, caller, decl.ship_id, allow=allow)
    return decl, access


# ============================================================== clearing agent assignment

@router.get(
    "/clearing-agents",
    dependencies=[Depends(shipper_or_staff_guard)],
    response_model=ClearingAgentOrganizationPaginatedResponse,
    summary="List clearing agent organizations a shipper can assign",
)
def list_clearing_agents(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    name: Optional[str] = Query(None),
    db: Session = Depends(get_audited_db),
):
    items, total, pages = customs_service.list_clearing_agent_orgs(db, page, per_page, name)
    return ClearingAgentOrganizationPaginatedResponse(
        message="Clearing agents fetched successfully",
        items=[ClearingAgentOrganizationResponse.model_validate(o) for o in items],
        total=total, page=page, per_page=per_page, pages=pages,
    )


@router.get(
    "/ships/{ship_id}/clearing-agent",
    dependencies=[Depends(require_roles(_SHIPPER, _AGENT, _CS, _ADMIN))],
    response_model=GenericCUDResponse[ShipClearingAgentResponse],
    summary="Current clearing agent of a ship",
)
def get_ship_clearing_agent(
    ship_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    authorize_ship(db, caller, ship_id, allow=(ACCESS_SHIPPER, ACCESS_STAFF, ACCESS_CLEARING_AGENT))
    link = get_active_clearing_agent(db, ship_id)
    if not link:
        return GenericCUDResponse(status=True, success_message="No clearing agent assigned", result=None)
    return GenericCUDResponse(status=True, success_message="Clearing agent fetched", result=_link_response(db, link))


@router.put(
    "/ships/{ship_id}/clearing-agent",
    dependencies=[Depends(shipper_guard)],
    response_model=GenericCUDResponse[ShipClearingAgentResponse],
    summary="Assign (or replace) the clearing agent of the shipper's ship",
)
def assign_ship_clearing_agent(
    ship_id: int,
    payload: ClearingAgentAssignRequest,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    access = authorize_ship(db, caller, ship_id, allow=(ACCESS_SHIPPER,))
    link = customs_service.assign_clearing_agent(db, access.ship, payload.clearing_agent_organization_id, caller)
    return GenericCUDResponse(status=True, success_message="Clearing agent assigned", result=_link_response(db, link))


@router.delete(
    "/ships/{ship_id}/clearing-agent",
    dependencies=[Depends(shipper_guard)],
    response_model=GenericCUDResponse[ShipClearingAgentResponse],
    summary="Unassign the clearing agent of the shipper's ship",
)
def unassign_ship_clearing_agent(
    ship_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    access = authorize_ship(db, caller, ship_id, allow=(ACCESS_SHIPPER,))
    link = customs_service.unassign_clearing_agent(db, access.ship, caller)
    return GenericCUDResponse(status=True, success_message="Clearing agent unassigned", result=_link_response(db, link))


@router.get(
    "/agent/ships",
    dependencies=[Depends(agent_guard)],
    response_model=ClearingAgentShipPaginatedResponse,
    summary="Ships assigned to the caller's clearing agent organization",
)
def list_my_assigned_ships(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    if caller.organization_id is None:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "Organization ID not found in token.",
                                  code="INVALID_TENANT")
    rows, total, pages = customs_service.list_agent_ships(db, caller.organization_id, page, per_page)
    items = []
    for link, ship in rows:
        shipper = db.get(Organization, ship.shipper_id)
        count = db.scalar(select(func.count(Container.id)).where(
            Container.ship_id == ship.id, Container.deleted.is_(False))) or 0
        items.append(ClearingAgentShipResponse(
            ship_id=ship.id, tracking_number=ship.tracking_number, shipper_id=ship.shipper_id,
            shipper_name=shipper.name if shipper else None,
            origin=ship.origin.value, destination=ship.destination.value, status=ship.status.value,
            pickup_date=ship.pickup_date, delivery_date=ship.delivery_date, container_count=count,
            assigned_at=link.created_at, customs_status=customs_service.latest_customs_status(db, ship.id),
        ))
    return ClearingAgentShipPaginatedResponse(
        message="Assigned ships fetched successfully", items=items,
        total=total, page=page, per_page=per_page, pages=pages,
    )


# ============================================================== declarations

@router.post(
    "/ships/{ship_id}/declarations",
    dependencies=[Depends(agent_guard)],
    response_model=GenericCUDResponse[CustomsDeclarationResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Open a customs declaration for an assigned ship",
)
async def create_declaration(
    ship_id: int,
    payload: CustomsDeclarationCreateRequest,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
    sqs_client=Depends(get_sqs_client),
):
    access = authorize_ship(db, caller, ship_id, allow=(ACCESS_CLEARING_AGENT,))
    decl = customs_service.create_declaration(db, access.ship, payload, caller)
    await safe_publish(
        sqs_client, NotificationEvent.CUSTOMS_STATUS_CHANGED,
        [{"organization_id": access.ship.shipper_id}],
        customs_service.status_notification_context(access.ship, decl, None, payload.note),
    )
    return GenericCUDResponse(status=True, success_message="Customs declaration created",
                              result=await customs_service.to_declaration_response(decl))


@router.get(
    "/ships/{ship_id}/declarations",
    dependencies=[Depends(customs_read_guard)],
    response_model=CustomsDeclarationListResponse,
    summary="Customs declarations of a ship (shipper owner, assigned agent, assigned transporter, CS)",
)
async def list_ship_declarations(
    ship_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    authorize_ship(db, caller, ship_id)
    decls = customs_service.list_declarations(db, ship_id)
    return CustomsDeclarationListResponse(
        message="Customs declarations fetched successfully",
        items=[await customs_service.to_declaration_response(d) for d in decls],
    )


@router.get(
    "/declarations/{declaration_id}",
    dependencies=[Depends(customs_read_guard)],
    response_model=CustomsDeclarationResponse,
)
async def get_declaration(
    declaration_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    decl, _ = _declaration_for(db, caller, declaration_id,
                               allow=(ACCESS_SHIPPER, ACCESS_STAFF, ACCESS_CLEARING_AGENT, ACCESS_TRANSPORTER))
    return await customs_service.to_declaration_response(decl)


@router.patch(
    "/declarations/{declaration_id}",
    dependencies=[Depends(agent_guard)],
    response_model=GenericCUDResponse[CustomsDeclarationResponse],
    summary="Update declaration details (number, office, duty)",
)
async def update_declaration(
    declaration_id: int,
    payload: CustomsDeclarationUpdateRequest,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    decl, _ = _declaration_for(db, caller, declaration_id, allow=(ACCESS_CLEARING_AGENT,))
    decl = customs_service.update_declaration(db, decl, payload)
    return GenericCUDResponse(status=True, success_message="Customs declaration updated",
                              result=await customs_service.to_declaration_response(decl))


@router.patch(
    "/declarations/{declaration_id}/status",
    dependencies=[Depends(agent_guard)],
    response_model=GenericCUDResponse[CustomsDeclarationResponse],
    summary="Change customs status (notifies the shipper)",
)
async def update_declaration_status(
    declaration_id: int,
    payload: CustomsStatusUpdateRequest,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
    sqs_client=Depends(get_sqs_client),
):
    decl, access = _declaration_for(db, caller, declaration_id, allow=(ACCESS_CLEARING_AGENT,))
    decl, from_status = customs_service.change_status(db, decl, payload, caller)
    await safe_publish(
        sqs_client, NotificationEvent.CUSTOMS_STATUS_CHANGED,
        [{"organization_id": access.ship.shipper_id}],
        customs_service.status_notification_context(access.ship, decl, from_status, payload.note),
    )
    return GenericCUDResponse(status=True, success_message=f"Customs status changed to {decl.status.value}",
                              result=await customs_service.to_declaration_response(decl))


@router.post(
    "/declarations/{declaration_id}/notes",
    dependencies=[Depends(agent_or_staff_guard)],
    response_model=GenericCUDResponse[CustomsStatusEventResponse],
    status_code=status.HTTP_201_CREATED,
)
def add_declaration_note(
    declaration_id: int,
    payload: CustomsNoteRequest,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    decl, _ = _declaration_for(db, caller, declaration_id, allow=(ACCESS_CLEARING_AGENT, ACCESS_STAFF))
    ev = customs_service.add_note(db, decl, payload.note, caller)
    return GenericCUDResponse(status=True, success_message="Note added",
                              result=CustomsStatusEventResponse.model_validate(ev))


@router.post(
    "/declarations/{declaration_id}/documents",
    dependencies=[Depends(agent_guard)],
    response_model=GenericCUDResponse[CustomsDocumentResponse],
    status_code=status.HTTP_201_CREATED,
    summary="Upload a declaration / release / duty document",
)
async def upload_declaration_document(
    declaration_id: int,
    document_type: CustomsDocumentTypeEnum = Form(...),
    file: UploadFile = File(...),
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    decl, _ = _declaration_for(db, caller, declaration_id, allow=(ACCESS_CLEARING_AGENT,))
    doc = await customs_service.upload_document(db, decl, document_type, file, caller)
    return GenericCUDResponse(status=True, success_message="Document uploaded",
                              result=await customs_service.to_document_response(doc))


@router.delete(
    "/declarations/{declaration_id}/documents/{document_id}",
    dependencies=[Depends(agent_guard)],
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_declaration_document(
    declaration_id: int,
    document_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    decl, _ = _declaration_for(db, caller, declaration_id, allow=(ACCESS_CLEARING_AGENT,))
    customs_service.soft_delete_document(db, decl, document_id, caller)
