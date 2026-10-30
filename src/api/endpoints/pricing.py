"""
Instant pricing (shipper) and contract rates (CS).

Register in src/api/router.py:
    api_router.include_router(pricing.router, prefix="/pricing", tags=["Pricing"])
    api_router.include_router(pricing.cs_router, prefix="/cs/pricing", tags=["CustomerSupport"])
"""
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from src.api.schemas.generic import GenericCUDResponse
from src.api.schemas.pricing import (
    ContractRateCreate,
    ContractRatePaginatedResponse,
    ContractRateResponse,
    ContractRateUpdate,
    EstimateResponse,
)
from src.core.db.session import get_db
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import cs_only, get_current_user_tenant, shipper_only
from src.core.settings.pricing_settings import pricing_settings
from src.domain.enums.container import ContainerSizeEnum
from src.domain.enums.location import LocationEnum
from src.domain.enums.organization import OrganizationTypeEnum
from src.domain.enums.pricing import ContractRateStatusEnum
from src.domain.enums.truck import TruckTypeEnum
from src.repositories.contract_rate_repository import ContractRateRepository
from src.repositories.dependencies import get_repository, get_tenant_aware_repository, get_user_aware_repository
from src.repositories.organization_repository import OrganizationRepository
from src.repositories.ship_repository import ShipRepository
from src.services.pricing_service import estimate_for_ship, estimate_price

router = APIRouter(dependencies=[Depends(shipper_only)])
cs_router = APIRouter(dependencies=[Depends(cs_only)])

get_tenant_ship_repo = get_tenant_aware_repository(ShipRepository)
get_shared_ship_repo = get_repository(ShipRepository)
get_contract_repo = get_user_aware_repository(ContractRateRepository)
get_org_repo = get_repository(OrganizationRepository)


# ---------------------------------------------------------------------------
# Shipper: instant estimate
# ---------------------------------------------------------------------------

@router.get("/estimate", response_model=EstimateResponse)
def get_price_estimate(
    origin: LocationEnum,
    destination: LocationEnum,
    container_size: ContainerSizeEnum,
    container_count: int = Query(1, ge=1, le=100),
    weights: Optional[List[float]] = Query(
        None, description="Gross weight (kg) per container; one value applies to all containers"
    ),
    is_returning: bool = False,
    truck_type: Optional[TruckTypeEnum] = None,
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_db),
):
    if origin == destination:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST, "origin and destination cannot be the same", code="INVALID_ROUTE"
        )
    if weights and len(weights) not in (1, container_count):
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Provide one weight for all containers or exactly one weight per container",
            code="INVALID_WEIGHTS",
        )
    if weights and any(w <= 0 for w in weights):
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "Weights must be positive", code="INVALID_WEIGHTS")

    return estimate_price(
        db,
        origin=origin,
        destination=destination,
        container_size=container_size,
        container_count=container_count,
        weights=weights,
        is_returning=is_returning,
        truck_type=truck_type,
        shipper_id=organization_id,
    )


@router.get("/estimate/ship/{ship_id}", response_model=EstimateResponse)
def get_price_estimate_for_my_ship(
    ship_id: int,
    ship_repo: ShipRepository = Depends(get_tenant_ship_repo),
):
    """Estimate for one of the shipper's own ships, using its real containers."""
    ship = ship_repo.get(ship_id)
    return estimate_for_ship(ship_repo.db, ship)


@router.get("/contract-rates", response_model=ContractRatePaginatedResponse)
def list_my_contract_rates(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    organization_id: int = Depends(get_current_user_tenant),
    repo: ContractRateRepository = Depends(get_contract_repo),
):
    items, total, page, per_page, pages = repo.paginated_list(
        page=page,
        per_page=per_page,
        filters={"shipper_id": organization_id, "status": ContractRateStatusEnum.ACTIVE},
    )
    return ContractRatePaginatedResponse(
        status=True, message="Contract rates fetched successfully",
        items=items, total=total, page=page, pages=pages, per_page=per_page,
    )


# ---------------------------------------------------------------------------
# CS: estimate for any ship
# ---------------------------------------------------------------------------

@cs_router.get("/estimate/ship/{ship_id}", response_model=EstimateResponse)
def get_price_estimate_for_ship_cs(
    ship_id: int,
    ship_repo: ShipRepository = Depends(get_shared_ship_repo),
):
    ship = ship_repo.get(ship_id)
    return estimate_for_ship(ship_repo.db, ship)


# ---------------------------------------------------------------------------
# CS: contract rates CRUD
# ---------------------------------------------------------------------------

def _validate_parties(org_repo: OrganizationRepository, shipper_id: Optional[int], transporter_id: Optional[int]):
    if shipper_id is not None:
        try:
            org_repo.get_by_id_and_type(id=shipper_id, type=OrganizationTypeEnum.SHIPPER)
        except Exception:
            raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "Shipper organization not found", code="INVALID_SHIPPER")
    if transporter_id is not None:
        try:
            org_repo.get_by_id_and_type(id=transporter_id, type=OrganizationTypeEnum.TRANSPORTER)
        except Exception:
            raise CustomHTTPException(
                status.HTTP_400_BAD_REQUEST, "Transporter organization not found", code="INVALID_TRANSPORTER"
            )


def _check_overlap(repo: ContractRateRepository, data: dict, exclude_id: Optional[int] = None):
    if data.get("status") != ContractRateStatusEnum.ACTIVE:
        return
    if repo.overlapping_exists(
        shipper_id=data["shipper_id"],
        transporter_id=data.get("transporter_id"),
        origin=data["origin"],
        destination=data["destination"],
        container_size=data["container_size"],
        valid_from=data["valid_from"],
        valid_to=data.get("valid_to"),
        exclude_id=exclude_id,
    ):
        raise CustomHTTPException(
            status.HTTP_409_CONFLICT,
            "An active contract rate already exists for this shipper, transporter, route and size in that period",
            code="CONTRACT_RATE_OVERLAP",
        )


@cs_router.post("/contract-rates", status_code=status.HTTP_201_CREATED, response_model=GenericCUDResponse)
def create_contract_rate(
    payload: ContractRateCreate,
    repo: ContractRateRepository = Depends(get_contract_repo),
    org_repo: OrganizationRepository = Depends(get_org_repo),
):
    _validate_parties(org_repo, payload.shipper_id, payload.transporter_id)
    data = payload.model_dump()
    data["currency"] = data.get("currency") or pricing_settings.currency
    _check_overlap(repo, data)
    rate = repo.create(data)
    return GenericCUDResponse(
        status=True,
        success_message="Contract rate created successfully",
        result=ContractRateResponse.model_validate(rate),
    )


@cs_router.get("/contract-rates", response_model=ContractRatePaginatedResponse)
def list_contract_rates(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    shipper_id: Optional[int] = None,
    transporter_id: Optional[int] = None,
    origin: Optional[LocationEnum] = None,
    destination: Optional[LocationEnum] = None,
    container_size: Optional[ContainerSizeEnum] = None,
    status_filter: Optional[ContractRateStatusEnum] = Query(None, alias="status"),
    repo: ContractRateRepository = Depends(get_contract_repo),
):
    filters = {
        "shipper_id": shipper_id,
        "transporter_id": transporter_id,
        "origin": origin,
        "destination": destination,
        "container_size": container_size,
        "status": status_filter,
    }
    items, total, page, per_page, pages = repo.paginated_list(page=page, per_page=per_page, filters=filters)
    return ContractRatePaginatedResponse(
        status=True, message="Contract rates fetched successfully",
        items=items, total=total, page=page, pages=pages, per_page=per_page,
    )


@cs_router.get("/contract-rates/{id}", response_model=ContractRateResponse)
def get_contract_rate(id: int, repo: ContractRateRepository = Depends(get_contract_repo)):
    return repo.get(id)


@cs_router.patch("/contract-rates/{id}", response_model=GenericCUDResponse)
def update_contract_rate(
    id: int,
    payload: ContractRateUpdate,
    repo: ContractRateRepository = Depends(get_contract_repo),
    org_repo: OrganizationRepository = Depends(get_org_repo),
):
    rate = repo.get(id)
    changes = payload.model_dump(exclude_unset=True)
    if "transporter_id" in changes:
        _validate_parties(org_repo, None, changes["transporter_id"])

    merged = {
        "shipper_id": rate.shipper_id,
        "transporter_id": changes.get("transporter_id", rate.transporter_id),
        "origin": rate.origin,
        "destination": rate.destination,
        "container_size": rate.container_size,
        "valid_from": changes.get("valid_from") or rate.valid_from,
        "valid_to": changes["valid_to"] if "valid_to" in changes else rate.valid_to,
        "status": changes.get("status") or rate.status,
    }
    if merged["valid_to"] is not None and merged["valid_to"] <= merged["valid_from"]:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST, "valid_to must be after valid_from", code="INVALID_VALIDITY"
        )
    if (
        merged["status"] == ContractRateStatusEnum.ACTIVE
        and merged["valid_to"] is not None
        and merged["valid_to"] < datetime.now(timezone.utc)
    ):
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST, "Cannot activate a contract rate that has already ended", code="INVALID_VALIDITY"
        )
    _check_overlap(repo, merged, exclude_id=id)

    rate = repo.update(id, changes)
    return GenericCUDResponse(
        status=True,
        success_message="Contract rate updated successfully",
        result=ContractRateResponse.model_validate(rate),
    )


@cs_router.delete("/contract-rates/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_contract_rate(id: int, repo: ContractRateRepository = Depends(get_contract_repo)):
    repo.soft_delete(id)
