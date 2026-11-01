"""
Detention & demurrage (container free time).

Suggested mount: api_router.include_router(demurrage.router, prefix="/demurrage", tags=["Demurrage"])
"""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.api.schemas.compliance import (
    ContainerFreeTimeResponse,
    DemurrageDashboardResponse,
    FreeTimeFields,
    ShipFreeTimeBulkRequest,
)
from src.api.schemas.generic import GenericCUDResponse
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import require_roles
from src.domain.enums.user import UserTypeEnum
from src.models.compliance import ContainerFreeTime, ShipClearingAgent
from src.models.models import Container, Ship
from src.services import demurrage_service
from src.services.ship_access import (
    ACCESS_CLEARING_AGENT,
    ACCESS_SHIPPER,
    ACCESS_STAFF,
    Caller,
    authorize_ship,
    get_audited_db,
    get_caller,
)

_SHIPPER = UserTypeEnum.SHIPPER.value
_AGENT = UserTypeEnum.CLEARING_AGENT.value
_CS = UserTypeEnum.CUSTOMER_SUPPORT.value
_ADMIN = UserTypeEnum.ADMIN.value

shipper_guard = require_roles(_SHIPPER)
demurrage_read_guard = require_roles(_SHIPPER, _AGENT, _CS, _ADMIN)

READ_ACCESS = (ACCESS_SHIPPER, ACCESS_STAFF, ACCESS_CLEARING_AGENT)

router = APIRouter()


def _dashboard_response(data: dict, message: str) -> DemurrageDashboardResponse:
    return DemurrageDashboardResponse(message=message, **data)


@router.put(
    "/ships/{ship_id}/free-time",
    dependencies=[Depends(shipper_guard)],
    response_model=GenericCUDResponse[List[ContainerFreeTimeResponse]],
    summary="Set / update free time for the containers of a ship (bulk)",
)
def upsert_ship_free_time(
    ship_id: int,
    payload: ShipFreeTimeBulkRequest,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    access = authorize_ship(db, caller, ship_id, allow=(ACCESS_SHIPPER,))
    rows = demurrage_service.bulk_upsert_for_ship(db, access.ship, payload)
    return GenericCUDResponse(
        status=True, success_message=f"Free time saved for {len(rows)} container(s)",
        result=[ContainerFreeTimeResponse.model_validate(r) for r in rows],
    )


@router.get(
    "/ships/{ship_id}/free-time",
    dependencies=[Depends(demurrage_read_guard)],
    response_model=GenericCUDResponse[List[ContainerFreeTimeResponse]],
    summary="Free time records of a ship",
)
def get_ship_free_time(
    ship_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    authorize_ship(db, caller, ship_id, allow=READ_ACCESS)
    rows = [ft for ft, _, _ in demurrage_service.load_ship_rows(db, [ship_id])]
    return GenericCUDResponse(
        status=True, success_message="Free time fetched",
        result=[ContainerFreeTimeResponse.model_validate(r) for r in rows],
    )


@router.patch(
    "/containers/{container_id}/free-time",
    dependencies=[Depends(shipper_guard)],
    response_model=GenericCUDResponse[ContainerFreeTimeResponse],
    summary="Set / update free time of one container (explicit null clears gate_out_at / empty_returned_at)",
)
def update_container_free_time(
    container_id: int,
    payload: FreeTimeFields,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    container = db.scalars(select(Container).where(Container.id == container_id, Container.deleted.is_(False))).first()
    if container is None or container.ship_id is None:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Container not found", code="CONTAINER_NOT_FOUND")
    authorize_ship(db, caller, container.ship_id, allow=(ACCESS_SHIPPER,))
    if container.organization_id != caller.organization_id:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Container not found", code="CONTAINER_NOT_FOUND")
    ft = demurrage_service.update_container_free_time(db, container, payload)
    return GenericCUDResponse(status=True, success_message="Free time saved",
                              result=ContainerFreeTimeResponse.model_validate(ft))


@router.get(
    "/ships/{ship_id}",
    dependencies=[Depends(demurrage_read_guard)],
    response_model=DemurrageDashboardResponse,
    summary="Demurrage / detention status of every container of a ship",
)
def get_ship_demurrage(
    ship_id: int,
    project_days: Optional[int] = Query(None, ge=0, le=365, description="Project charges to today + N days"),
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    authorize_ship(db, caller, ship_id, allow=READ_ACCESS)
    data = demurrage_service.build_dashboard(db, [ship_id], project_days, include_closed=True)
    return _dashboard_response(data, "Demurrage status fetched")


@router.get(
    "/dashboard",
    dependencies=[Depends(demurrage_read_guard)],
    response_model=DemurrageDashboardResponse,
    summary="Demurrage dashboard across the caller's ships, most urgent first",
)
def get_demurrage_dashboard(
    project_days: Optional[int] = Query(None, ge=0, le=365),
    include_closed: bool = Query(False, description="Include containers whose clocks stopped with no charges"),
    shipper_id: Optional[int] = Query(None, description="CS only: limit to one shipper organization"),
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    stmt = select(Ship.id).where(Ship.deleted.is_(False))
    if caller.is_staff:
        if shipper_id is not None:
            stmt = stmt.where(Ship.shipper_id == shipper_id)
        else:
            # Only ships that have free time configured (keeps the all-shippers view bounded)
            stmt = stmt.where(Ship.id.in_(select(ContainerFreeTime.ship_id).where(ContainerFreeTime.deleted.is_(False))))
    elif caller.role == _SHIPPER and caller.organization_id is not None:
        stmt = stmt.where(Ship.organization_id == caller.organization_id)
    elif caller.role == _AGENT and caller.organization_id is not None:
        stmt = stmt.where(Ship.id.in_(select(ShipClearingAgent.ship_id).where(
            ShipClearingAgent.clearing_agent_id == caller.organization_id,
            ShipClearingAgent.active.is_(True),
            ShipClearingAgent.deleted.is_(False),
        )))
    else:
        raise CustomHTTPException(status.HTTP_403_FORBIDDEN, "Not allowed", code="FORBIDDEN")

    ship_ids = list(db.scalars(stmt).all())
    data = demurrage_service.build_dashboard(db, ship_ids, project_days, include_closed=include_closed)
    if caller.is_staff and shipper_id is None:
        # Across all shippers the "missing free time" list is too broad to be useful
        data["containers_missing_free_time"] = []
        data["containers_missing_free_time_details"] = []
    return _dashboard_response(data, "Demurrage dashboard fetched")
