"""
Transporter compliance calendar (truck / driver / organization / GPS expiries).

Suggested mount: api_router.include_router(compliance.router, prefix="/compliance", tags=["Compliance"])

Everything is scoped to the caller's organization from the JWT (explicit WHERE organization_id = ...).
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.api.schemas.compliance import (
    ComplianceCalendarResponse,
    ComplianceCheckResult,
    ComplianceItemCreateRequest,
    ComplianceItemPaginatedResponse,
    ComplianceItemResponse,
    ComplianceItemUpdateRequest,
)
from src.api.schemas.generic import GenericCUDResponse
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import get_current_user_tenant, require_roles
from src.core.settings.compliance_settings import compliance_settings
from src.domain.enums.compliance import ComplianceEntityTypeEnum, ComplianceItemSourceEnum, ComplianceItemTypeEnum
from src.domain.enums.user import UserTypeEnum
from src.models.models import Driver, Truck
from src.services import compliance_calendar_service as svc
from src.services.ship_access import get_audited_db

transporter_guard = require_roles(UserTypeEnum.TRANSPORTER.value)

router = APIRouter(dependencies=[Depends(transporter_guard)])


@router.get("/calendar", response_model=ComplianceCalendarResponse, summary="Overdue and upcoming expirations")
def get_calendar(
    window_days: int = Query(compliance_settings.compliance_calendar_default_window_days, ge=1, le=730),
    entity_type: Optional[ComplianceEntityTypeEnum] = Query(None),
    item_type: Optional[ComplianceItemTypeEnum] = Query(None),
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_audited_db),
):
    today, overdue, upcoming = svc.calendar(db, organization_id, window_days, entity_type, item_type)
    return ComplianceCalendarResponse(
        message="Compliance calendar fetched", as_of=today, window_days=window_days,
        overdue=overdue, upcoming=upcoming,
    )


@router.get("/items", response_model=ComplianceItemPaginatedResponse)
def list_items(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    entity_type: Optional[ComplianceEntityTypeEnum] = Query(None),
    entity_id: Optional[int] = Query(None),
    item_type: Optional[ComplianceItemTypeEnum] = Query(None),
    source: Optional[ComplianceItemSourceEnum] = Query(None),
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_audited_db),
):
    items, total, pages = svc.list_items(db, organization_id, page, per_page, entity_type, entity_id, item_type, source)
    return ComplianceItemPaginatedResponse(
        message="Compliance items fetched", items=svc.to_responses(db, items),
        total=total, page=page, per_page=per_page, pages=pages,
    )


@router.post("/items", response_model=GenericCUDResponse[ComplianceItemResponse], status_code=status.HTTP_201_CREATED,
             summary="Add a manual item (e.g. insurance, annual inspection / bolo)")
def create_item(
    payload: ComplianceItemCreateRequest,
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_audited_db),
):
    item = svc.create_item(db, organization_id, payload)
    return GenericCUDResponse(status=True, success_message="Compliance item created",
                              result=svc.to_responses(db, [item])[0])


@router.get("/items/{item_id}", response_model=ComplianceItemResponse)
def get_item(
    item_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_audited_db),
):
    return svc.to_responses(db, [svc.get_item_or_404(db, organization_id, item_id)])[0]


@router.patch("/items/{item_id}", response_model=GenericCUDResponse[ComplianceItemResponse],
              summary="Update a manual item (synced items are read-only)")
def update_item(
    item_id: int,
    payload: ComplianceItemUpdateRequest,
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_audited_db),
):
    item = svc.update_item(db, organization_id, item_id, payload)
    return GenericCUDResponse(status=True, success_message="Compliance item updated",
                              result=svc.to_responses(db, [item])[0])


@router.delete("/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(
    item_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_audited_db),
):
    svc.delete_item(db, organization_id, item_id)


def _owned(db: Session, model, entity_id: int, organization_id: int) -> None:
    ok = db.scalar(select(model.id).where(
        model.id == entity_id, model.organization_id == organization_id, model.deleted.is_(False)
    ))
    if not ok:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, f"{model.__tablename__} not found",
                                  code="COMPLIANCE_ENTITY_NOT_FOUND")


@router.get("/trucks/{truck_id}/check", response_model=ComplianceCheckResult)
def check_truck(
    truck_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_audited_db),
):
    _owned(db, Truck, truck_id, organization_id)
    return svc.is_truck_compliant(db, truck_id)


@router.get("/drivers/{driver_id}/check", response_model=ComplianceCheckResult)
def check_driver(
    driver_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_audited_db),
):
    _owned(db, Driver, driver_id, organization_id)
    return svc.is_driver_compliant(db, driver_id)
