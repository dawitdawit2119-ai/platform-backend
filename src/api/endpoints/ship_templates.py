"""
Shipment templates for regular routes (repeat bookings). Shipper only, own organization only.

Suggested mount:
    api_router.include_router(ship_templates.router, prefix="/ship-templates", tags=["Ship Templates"])
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from src.api.schemas.container import ContainerResponse
from src.api.schemas.generic import GenericCUDResponse
from src.api.schemas.ship import ShipResponse
from src.api.schemas.ship_templates import (
    CreateShipFromTemplateRequest,
    CreateShipFromTemplateResult,
    ShipTemplateCreate,
    ShipTemplateFromShipRequest,
    ShipTemplatePaginatedResponse,
    ShipTemplateResponse,
    ShipTemplateUpdate,
)
from src.aws_sqs_client.dependencies import get_sqs_client
from src.aws_sqs_client.sqs_client import SQSClient
from src.core.app_logging import logger
from src.core.security.dependencies import require_roles
from src.domain.enums.location import LocationEnum
from src.domain.enums.user import UserTypeEnum
from src.services import ship_template_service
from src.services.claims_service import transaction
from src.services.ship_access import Caller, get_audited_db, get_caller

router = APIRouter(dependencies=[Depends(require_roles(UserTypeEnum.SHIPPER.value))])


@router.get("", response_model=ShipTemplatePaginatedResponse, summary="List the shipper's templates")
def list_templates(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    name: Optional[str] = Query(None),
    origin: Optional[LocationEnum] = Query(None),
    destination: Optional[LocationEnum] = Query(None),
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    items, total, pages = ship_template_service.list_templates(
        db, caller, page, per_page, name=name, origin=origin, destination=destination
    )
    return ShipTemplatePaginatedResponse(
        message="Templates fetched successfully",
        items=[ShipTemplateResponse.model_validate(t) for t in items],
        total=total, page=page, per_page=per_page, pages=pages,
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=GenericCUDResponse[ShipTemplateResponse],
    summary="Create a template",
)
def create_template(
    payload: ShipTemplateCreate,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    with transaction(db):
        template = ship_template_service.create_template(db, caller, payload)
    db.refresh(template)
    return GenericCUDResponse(status=True, success_message="Template created",
                              result=ShipTemplateResponse.model_validate(template))


@router.post(
    "/from-ship/{ship_id}",
    status_code=status.HTTP_201_CREATED,
    response_model=GenericCUDResponse[ShipTemplateResponse],
    summary="Save one of the shipper's ships as a template",
)
def save_ship_as_template(
    ship_id: int,
    payload: ShipTemplateFromShipRequest,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    with transaction(db):
        template = ship_template_service.template_from_ship(db, caller, ship_id, payload)
    db.refresh(template)
    return GenericCUDResponse(status=True, success_message="Template created from ship",
                              result=ShipTemplateResponse.model_validate(template))


@router.get("/{template_id}", response_model=ShipTemplateResponse, summary="Get one template")
def get_template(
    template_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    return ShipTemplateResponse.model_validate(ship_template_service.get_template_for(db, caller, template_id))


@router.patch(
    "/{template_id}",
    response_model=GenericCUDResponse[ShipTemplateResponse],
    summary="Update a template",
)
def update_template(
    template_id: int,
    payload: ShipTemplateUpdate,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    with transaction(db):
        template = ship_template_service.update_template(db, caller, template_id, payload)
    db.refresh(template)
    return GenericCUDResponse(status=True, success_message="Template updated",
                              result=ShipTemplateResponse.model_validate(template))


@router.delete("/{template_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a template")
def delete_template(
    template_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    with transaction(db):
        ship_template_service.delete_template(db, caller, template_id)
    return


@router.post(
    "/{template_id}/create-ship",
    status_code=status.HTTP_201_CREATED,
    response_model=GenericCUDResponse[CreateShipFromTemplateResult],
    summary="Create a ship (+ containers, clearing agent, insurance) from a template in one transaction",
)
async def create_ship_from_template(
    template_id: int,
    payload: CreateShipFromTemplateRequest,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    with transaction(db):
        out = ship_template_service.create_ship_from_template(db, caller, template_id, payload)
    ship = out["ship"]
    db.refresh(ship)
    for c in out["containers"]:
        db.refresh(c)

    # Same shipment-created email as POST /ship/, after commit
    try:
        await sqs_client.publish_message(message_body=ship_template_service.shipment_created_email(ship))
    except Exception:  # noqa: BLE001
        logger.exception("Failed to publish shipment created email for ship %s", ship.id)

    next_steps = ["Upload the Bill of Lading and Packing List, then request a price"]
    if out["placeholder_container_ids"]:
        next_steps.insert(0, "Replace placeholder container numbers with PATCH /container/{id}")
    return GenericCUDResponse(
        status=True,
        success_message="Ship created from template",
        result=CreateShipFromTemplateResult(
            ship=ShipResponse.model_validate(ship),
            containers=[ContainerResponse.model_validate(c) for c in out["containers"]],
            placeholder_container_ids=out["placeholder_container_ids"],
            clearing_agent_id=out["clearing_agent_id"],
            ship_insurance_id=out["ship_insurance_id"],
            next_steps=next_steps,
        ),
    )
