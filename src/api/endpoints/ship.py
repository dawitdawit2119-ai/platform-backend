from collections import defaultdict
from decimal import Decimal
from fastapi import APIRouter, Depends, Query, Request, status
from typing import List, Optional
from sqlalchemy import UUID
import uuid
from sqlalchemy.orm import Session
from src.api.schemas.container import ContainerPaginatedResponse
from src.api.schemas.payment import PaginatedPaymentResponse, PaymentResponse
from src.api.schemas.price_quote import OrganizationPriceQuotesSchema
from src.api.schemas.location_log import TruckLocationResponse
from src.api.schemas.public_tracking import PublicTrackingFilter, PublicShipItemResponse, PublicTrackingResponse
from src.api.schemas.ship_document import ShipDocumentsResponse
from src.domain.enums.container import ContainerStatusEnum
from src.domain.enums.location import LocationEnum, TrajectoryFilterTypeEnum
from src.domain.enums.payment import ConfirmationMethodEnum, PaymentMethodEnum
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.document import DocumentTypeEnum,DocumentStatusEnum,ShipDocumentTypeEnum
from src.models.models import Container, Payment, Ship, ShipItem
from src.repositories.dependencies import get_tenant_aware_repository,get_repository,get_user_aware_repository
from src.repositories.dependencies import get_tenant_aware_repository,get_repository, get_user_aware_repository
from src.models.models import ShipItem
from src.repositories.dependencies import (
    get_repository,
    get_tenant_aware_repository,
    get_user_aware_repository,
)
from src.repositories.price_quote_repository import PriceQuoteRepository
from src.repositories.ship_item_repository import ShipItemRepository
from src.repositories.ship_repository import ShipRepository
from src.repositories.container_repository import ContainerRepository
from src.repositories.ship_item_container_repository import ShipItemContainerRepository
from src.repositories.payment_repository import PaymentRepository
from src.repositories.payment_ship_repository import PaymentShipRepository
from src.repositories.document_repository import DocumentRepository
from src.repositories.ship_document_repository import ShipDocumentRepository
from src.repositories.location_log_repository import LocationLogRepository


from src.core.security.dependencies import get_current_user, get_current_user_tenant, shipper_only,cs_only, transporter_only
from src.core.exceptions import CustomHTTPException
from src.core.tracking_utils import generate_tracking_number,is_valid_tracking_number
from src.core.location_utils import get_location_coordinates
from src.api.schemas.ship import (
    AssignShipItemsRequest, ShipCreate, ShipItemResponse, ShipItemShipperResponse, ShipTransporterPaginatedResponse, ShipTransporterResponse, ShipUpdate, ShipResponse, ShipPaginatedResponse,AssignContainersRequest, TransporterSuggestion, TransporterSuggestionResponse
)
from src.api.schemas.generic import GenericCUDResponse
from src.api.endpoints import ship_document
from src.services.document import DocumentService
from src.validation.payment import validate_manual_confirmation
from src.validation.public_tracking import validate_tracking_number, validate_tracking_ship_status
from src.services.payment_fulfillment_service import PaymentFulfillmentService, build_payment_paid_email_messages
from src.core.db.unit_of_work import unit_of_work
from src.domain.ship_status import ACTIVE_SHIP_STATUSES
from src.services.finance_hooks import record_quote_acceptance
from src.services.load_matching_service import cancel_open_offers_for_ship
from src.services.pricing_rules import get_commission_rate, get_vat_rate
from src.notifications.hooks import on_ship_status_changed
from src.aws_sqs_client.dependencies import get_sqs_client
from src.aws_sqs_client.sqs_client import SQSClient

router = APIRouter(dependencies=[Depends(shipper_only)])
get_ship_repo = get_tenant_aware_repository(ShipRepository)
get_container_repo = get_tenant_aware_repository(ContainerRepository)
get_payment_repo = get_tenant_aware_repository(PaymentRepository)
get_payment_ship_repo = get_user_aware_repository(PaymentShipRepository)
get_document_repo = get_tenant_aware_repository(DocumentRepository)
get_ship_document_repo = get_tenant_aware_repository(ShipDocumentRepository)


# For cs routes
cs_router = APIRouter(dependencies=[Depends(cs_only)])

get_quote_repo = get_repository(PriceQuoteRepository)
get_shared_ship_repo = get_repository(ShipRepository)
get_user_aware_ship_repo = get_user_aware_repository(ShipRepository)
get_ship_item_repo = get_user_aware_repository(ShipItemRepository)
get_user_aware_container_repo = get_user_aware_repository(ContainerRepository)
get_ship_item = get_tenant_aware_repository(ShipItemRepository)
get_user_aware_ship_itm_container_repo = get_user_aware_repository(ShipItemContainerRepository)
get_user_aware_payment_repo = get_user_aware_repository(PaymentRepository)


transporter_router = APIRouter(dependencies=[Depends(transporter_only)])

public_router = APIRouter()
get_location_log_repo = get_repository(LocationLogRepository)

# restricted statuses where update/delete is not allowed
RESTRICTED_STATUSES = [
    ShipStatusEnum.PRICE_REQUESTED,
    ShipStatusEnum.ACCEPTED_BY_SHIPPER,
    ShipStatusEnum.ALLOCATED,
    ShipStatusEnum.READY_FOR_PICKUP,
    ShipStatusEnum.IN_TRANSIT,
    ShipStatusEnum.DELIVERED,
    ShipStatusEnum.COMPLETED,
]

COMMISSION_RATE = get_commission_rate()  # PRICING_COMMISSION_RATE, default 3%
VAT_RATE = get_vat_rate()                # PRICING_VAT_RATE, default 15%

def generate_commission_payments_for_ship(
    ship_id: int,
    ship_item_repo,
    payment_repo,
    payment_ship_repo,
):
    ship_items = ship_item_repo.get_by_ship_id(ship_id)
    if not ship_items:
        return

    unpaid_items = [i for i in ship_items if i.payment_id is None]
    if not unpaid_items:
        return

    items_by_transporter = defaultdict(list)
    for item in unpaid_items:
        items_by_transporter[item.transporter_id].append(item)

    generated_payments = []

    for transporter_id, items in items_by_transporter.items():
        commission = sum(
            Decimal(item.computed_price) * COMMISSION_RATE
            for item in items
        )

        vat = commission * VAT_RATE
        total = commission + vat

        payment = payment_repo.create({
            "total": total,
            "vat": vat,
            "manual_payment_details": {},
        })

        for item in items:
            ship_item_repo.update(
                item.id,
                {"payment_id": payment.id}
            )

        payment_ship_repo.create({
            "payment_id": payment.id,
            "ship_id": ship_id,
            "transporter_id": transporter_id,
        })

        generated_payments.append({
            "transporter_id": transporter_id,
            "transporter": items[0].transporter,
            "items": items,
            "commission": commission,
            "vat": vat,
            "total": total,
            "payment": payment,
        })

    return generated_payments


def parse_ship_statuses(status_values: Optional[List[str]], statuses_csv: Optional[str]) -> List[ShipStatusEnum]:
    """
    Ship status filter: `status` (single or repeated) and/or `statuses=a,b`. Values or names,
    case-insensitive. Returns enum members (filtered with IN); empty list = no filter.
    """
    raw: List[str] = []
    for v in (status_values or []) + [statuses_csv or ""]:
        raw += [p.strip() for p in str(v).split(",") if p.strip()]
    out: List[ShipStatusEnum] = []
    for v in raw:
        member = next((m for m in ShipStatusEnum if v.lower() in (m.value, m.name.lower())), None)
        if member is None:
            raise CustomHTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Invalid ship status '{v}'. Allowed: {', '.join(m.value for m in ShipStatusEnum)}",
                code="INVALID_SHIP_STATUS",
            )
        if member not in out:
            out.append(member)
    return out


@router.get("/", response_model=ShipPaginatedResponse)
def list_ships(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),

    origin: Optional[LocationEnum] = None,
    destination: Optional[LocationEnum] = None,
    status: Optional[List[str]] = Query(
        None, description="Ship status; repeat (?status=a&status=b) or comma-separate for several"),
    statuses: Optional[str] = Query(None, description="Comma-separated ship statuses, e.g. priced,in_transit"),

    repo: ShipRepository = Depends(get_ship_repo),
):

    filters = {
        "origin": origin,
        "destination": destination,
        "status": parse_ship_statuses(status, statuses) or None,
    }


    items, total, page, per_page, pages = repo.paginated_list(page=page, per_page=per_page, filters=filters)

    return ShipPaginatedResponse(
        status=True,
        message="Ships fetched successfully",
        items=items,
        total=total,
        page=page,
        pages=pages,
        per_page=per_page
    )


@cs_router.get("/ship/", response_model=ShipPaginatedResponse)
def list_ships_for_cs(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),

    origin: Optional[LocationEnum] = None,
    destination: Optional[LocationEnum] = None,
    status: Optional[List[str]] = Query(
        None, description="Ship status; repeat (?status=a&status=b) or comma-separate for several"),
    statuses: Optional[str] = Query(None, description="Comma-separated ship statuses, e.g. priced,in_transit"),
    search: Optional[str] = Query(None, description="Partial tracking number"),

    repo: ShipRepository = Depends(get_user_aware_ship_repo),
):
    filters = {
        "tracking_number": search.strip() if search and search.strip() else None,
        "origin": origin,
        "destination": destination,
        "status": parse_ship_statuses(status, statuses) or None,
    }


    items, total, page, per_page, pages = repo.paginated_list(page=page, per_page=per_page, filters=filters)

    return ShipPaginatedResponse(
        status=True,
        message="Ships fetched successfully",
        items=items,
        total=total,
        page=page,
        pages=pages,
        per_page=per_page
    )

@cs_router.get("/ship/{id}")
def get_ship_for_cs(id: int, repo: ShipRepository = Depends(get_user_aware_ship_repo)):
    ship = repo.get(id)
    # Force-load only what you want
    _ = ship.shipper

    return ship

@router.post("/", status_code=status.HTTP_201_CREATED)
async def create_ship(
    payload: ShipCreate, 
    repo: ShipRepository = Depends(get_ship_repo), 
    current_user_payload: dict = Depends(get_current_user),
    document_repo: DocumentRepository = Depends(get_document_repo),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    required_docs = [
    DocumentTypeEnum.TRADE_LICENCE,
    DocumentTypeEnum.AUTHORISED_CONTACT_PERSON_COMPANY_ID
    ]

    is_valid = document_repo.has_required_documents(
     organization_id=current_user_payload.get("organization_id"),
     document_types=required_docs,
     allowed_statuses=[DocumentStatusEnum.APPROVED],
    )

    if not is_valid:
     raise CustomHTTPException(
        status.HTTP_400_BAD_REQUEST,
        "One or more required documents (Trade License, Authorized Contact Person Company ID) "
        "are missing or not approved.",
        code="MISSING_DOCUMENTS",
     )
    # Override shipper_id from current user organization
    ship_data = payload.model_dump()
    ship_data["shipper_id"] = current_user_payload.get("organization_id")
    ship_data["tracking_number"] = generate_tracking_number()

    ship = repo.create(ship_data)

    # Publish shipment created event to SQS
    await sqs_client.publish_message(
        message_body={
            "job_type": "send_shipment_created_email",
            "payload": {
                "to_email":ship.shipper.email ,
                "shipper_name": ship.shipper.name,
                "tracking_number": ship.tracking_number,
                "origin": ship.origin.value,
                "destination": ship.destination.value,
                "pickup_date": ship.pickup_date.strftime("%Y-%m-%d"),
                "delivery_date": ship.delivery_date.strftime("%Y-%m-%d"),
                "status": ship.status.value,
            }
        }
    )

    return GenericCUDResponse(
        status=True,
        success_message="Ship created successfully",
        result=ShipResponse.model_validate(ship)
    )


@router.get("/{id}", response_model=ShipResponse)
def get_ship(id: int, repo: ShipRepository = Depends(get_ship_repo)):
    ship = repo.get(id)
    return ShipResponse.model_validate(ship)


@router.patch("/{id}", response_model=GenericCUDResponse)
def update_ship(id: int, req: ShipUpdate, repo: ShipRepository = Depends(get_ship_repo)):
    ship = repo.get(id)

    if ship.status in RESTRICTED_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot update ship with status {ship.status.value}",
            code="SHIP_RESTRICTED_STATUS"
        )

    updated = repo.update(id, req.model_dump(exclude_unset=True))
    return GenericCUDResponse(
        status=True,
        success_message="Ship updated successfully",
        result=ShipResponse.model_validate(updated)
    )


@router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_ship(
     id: int,
     repo: ShipRepository = Depends(get_ship_repo),
     container_repo: ContainerRepository = Depends(get_container_repo),
     ):
    ship = repo.get(id)

    if ship.status in RESTRICTED_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot delete ship with status {ship.status.value}",
            code="SHIP_RESTRICTED_STATUS"
        )
    # Free associated containers (unlink + reset status so they can be reused), atomically
    with unit_of_work(repo, container_repo):
        for container in ship.containers:
            container_repo.update(
                container.id,
                {"ship_id": None, "status": ContainerStatusEnum.CREATED},
            )
        cancel_open_offers_for_ship(repo.db, id, commit=False)
        repo.soft_delete(id)
    return

@router.post("/{ship_id}/containers", response_model=GenericCUDResponse)
def assign_containers_to_ship(
    ship_id: int,
    payload: AssignContainersRequest,
    ship_repo: ShipRepository = Depends(get_ship_repo),
    container_repo: ContainerRepository = Depends(get_container_repo),
):
    ship = ship_repo.get(ship_id)
    containers = [container_repo.get(c_id) for c_id in payload.container_ids]


    #Check for duplicate container_numbers in the request itself
    numbers_in_request = [c.container_number for c in containers]
    duplicates_in_request = set([x for x in numbers_in_request if numbers_in_request.count(x) > 1])
    if duplicates_in_request:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Duplicate container numbers in request: {', '.join(duplicates_in_request)}",
            code="DUPLICATE_CONTAINER_NUMBER_IN_REQUEST"
        )

    for container in containers:
        if container.ship_id is not None:
            raise CustomHTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Container {container.id} is already assigned to ship {container.ship_id}",
                code="CONTAINER_ALREADY_ASSIGNED"
            )


    #  Check container_number duplication for each container
    for container in containers:
        if container_repo.is_container_number_duplicate_in_ship(
            ship_id=ship.id,
            container_number=container.container_number
        ):
            raise CustomHTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Container number '{container.container_number}' already exists in this ship",
                code="DUPLICATE_CONTAINER_NUMBER_IN_SHIP"
            )

    for container in containers:
        container_repo.update(container.id, {"ship_id": ship.id})

    return GenericCUDResponse(
        status=True,
        success_message=f"{len(containers)} container(s) assigned to ship {ship_id}",
        result=None
    )

@router.get("/{ship_id}/containers", response_model=ContainerPaginatedResponse)
def get_ship_containers_shipper(
    ship_id: int, 
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    assigned_on_ship_item: Optional[bool] = Query(None),
    repo: ShipRepository = Depends(get_user_aware_ship_repo),
    repo_ship: ShipRepository = Depends(get_ship_repo),
):
    repo_ship.get(id=ship_id)
    items, total, page, per_page, pages = repo.get_containers_for_ship(ship_id=ship_id, page=page, per_page=per_page, 
                                                                       assigned=assigned_on_ship_item)
    return ContainerPaginatedResponse(status=True, message="Containers fetched successfully", items=items, total=total, 
                                      page=page, pages=pages, per_page=per_page)

@cs_router.get("/ship/{ship_id}/containers", response_model=ContainerPaginatedResponse)
def get_ship_containers_cs(
    ship_id: int,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    assigned_on_ship_item: Optional[bool] = Query(None),
    repo: ShipRepository = Depends(get_user_aware_ship_repo),
):
    repo.get(id=ship_id)
    items, total, page, per_page, pages = repo.get_containers_for_ship( ship_id=ship_id, page=page, per_page=per_page,
                                                                        assigned=assigned_on_ship_item)
    return ContainerPaginatedResponse(status=True, message="Containers fetched successfully", items=items, total=total, 
                                      page=page, pages=pages, per_page=per_page)
    

@router.delete("/{ship_id}/containers/{container_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_container_from_ship(
    ship_id: int,
    container_id: int,
    ship_repo: ShipRepository = Depends(get_ship_repo),
    container_repo: ContainerRepository = Depends(get_container_repo),
):
    ship = ship_repo.get(ship_id)
    container = container_repo.get(container_id)
    # Check assignment
    if container.ship_id != ship.id:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Container {container_id} is not assigned to ship {ship_id}",
            code="CONTAINER_NOT_ASSIGNED"
        )

    # Unassign via repository
    container_repo.update(container_id, {"ship_id": None})

    return  # 204 No Content

@transporter_router.get("/", response_model=ShipTransporterPaginatedResponse)
def list_assigned_ship_for_transporter(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    organization_id: int = Depends(get_current_user_tenant),
    repo: ShipRepository = Depends(get_user_aware_repository(ShipRepository))
):
    items, total, page, per_page, pages = repo.list_ships_by_transporter(transporter_id=organization_id, page=page, per_page=per_page)

    return ShipTransporterPaginatedResponse(
        status=True,
        message="Ships fetched successfully",
        items=items,
        total=total,
        page=page,
        pages=pages,
        per_page=per_page
    )

@transporter_router.get("/{ship_id}", response_model=ShipTransporterResponse)
def get_ship_by_transporter(
    ship_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    repo: ShipRepository = Depends(get_user_aware_repository(ShipRepository))
):
    return repo.get_ship_by_transporter(transporter_id=organization_id, ship_id=ship_id)


# @cs_router.get("/ship/{id}/price-qoute", response_model=List[OrganizationPriceQuotesSchema])
# def get_price_qoute_for_ship(
#     id: int,
#     container_repo: ContainerRepository = Depends(get_user_aware_container_repo),
#     ship_repo: ShipRepository = Depends(get_shared_ship_repo),
#     quote_repo: PriceQuoteRepository = Depends(get_quote_repo),
# ):
#     ship: Ship = ship_repo.get(id)
#     containers: List[Container] = container_repo.get_container_by_ship_id(ship_id=id)
#     weight_list: List[float] = container_repo.process_mixed_containers(containers_list=containers)

#     return quote_repo.find_price_quotes_grouped_by_organization(
#         origin=ship.origin,
#         destination=ship.destination,
#         gross_weights=weight_list,
#         container_size=len(containers)
#      )


@cs_router.get("/ship/{id}/price-qoute", response_model=List[OrganizationPriceQuotesSchema])
def get_price_qoute_for_ship(
    id: int,
    container_repo: ContainerRepository = Depends(get_user_aware_container_repo),
    ship_repo: ShipRepository = Depends(get_shared_ship_repo),
    quote_repo: PriceQuoteRepository = Depends(get_quote_repo),
):
    ship: Ship = ship_repo.get(id)
    containers: List[Container] = container_repo.get_container_by_ship_id(ship_id=id)
    weight_list: List[float] = container_repo.process_mixed_containers(containers_list=containers)

    # Step 1: Fetch price quotes grouped by organization (existing logic)
    price_results = quote_repo.find_price_quotes_grouped_by_organization(
        origin=ship.origin,
        destination=ship.destination,
        gross_weights=weight_list,
        container_size=len(containers)
    )

    if not price_results:
        return []

    # Step 2: Extract organization IDs from price results
    org_ids = [item.organization.id for item in price_results]

    # Step 3: Get proximity + availability info
    pickup_lat, pickup_lng = get_location_coordinates(ship.origin.name)
    proximity_data = quote_repo.get_proximity_and_availability(
        organization_ids=org_ids,
        pickup_lat=pickup_lat,
        pickup_lng=pickup_lng,
    )

    # Step 4: Merge proximity info into price results and filter unavailable orgs
    filtered_results = []
    for item in price_results:
        org_id = item.organization.id
        if org_id in proximity_data and proximity_data[org_id]["available_trucks"] > 0:
            item.organization.available_trucks = proximity_data[org_id]["available_trucks"]
            item.organization.nearest_distance = proximity_data[org_id]["nearest_distance"]
            filtered_results.append(item)

    # Step 5: Sort by nearest_distance → available_trucks (desc) → amount
    filtered_results.sort(
        key=lambda x: (
            x.organization.nearest_distance if x.organization.nearest_distance is not None else float("inf"),
            -x.organization.available_trucks if x.organization.available_trucks is not None else 0,
            x.organization.amount
        )
    )

    return filtered_results










@cs_router.get("/ship/{shipment_id}/suggested", response_model=TransporterSuggestionResponse)
def suggested_transporters(
    shipment_id: int,
    sort: str = Query("containers_covered", pattern="^(containers_covered|name)$"),
    order: str = Query("desc", pattern="^(asc|desc)$"),
    page: int = Query(1, ge=1),
    per_page: int = Query(10, ge=1, le=100),
    ship_repo: ShipRepository = Depends(get_shared_ship_repo),
    quote_repo: PriceQuoteRepository = Depends(get_quote_repo),
):
    # Validate shipment exists
    ship_repo.get(shipment_id)

    # Get suggestions
    suggestions, total = quote_repo.get_suggestions_for_shipment(
        shipment_id=shipment_id,
        page=page,
        per_page=per_page,
        sort=sort,
        order=order
    )

    # Convert DB objects → schema objects
    items = [
        TransporterSuggestion(
            id=t.id,
            name=t.name,
            phone=t.phone,
            email=t.email,
            containers_covered=t.containers_covered
        )
        for t in suggestions
    ]

    # Calculate pages
    pages = max(1, (total + per_page - 1) // per_page)
    return TransporterSuggestionResponse(
        status=True,
        message="Transporter suggestions fetched successfully",
        items=items,
        total=total,
        page=page,
        pages=pages,
        per_page=per_page
    )



@cs_router.post("/ship/{ship_id}/confirm-price", response_model=GenericCUDResponse)
async def confirm_ship_price(
    ship_id: int,
    ship_repo: ShipRepository = Depends(get_user_aware_ship_repo),
    ship_item_repo: ShipItemRepository = Depends(get_ship_item_repo),
    container_repo: ContainerRepository = Depends(get_user_aware_container_repo),
    sqs_client: SQSClient = Depends(get_sqs_client),  
):
    # 1. Fetch ship
    ship = ship_repo.get(ship_id)
    if ship.status != ShipStatusEnum.PRICE_REQUESTED:
     raise CustomHTTPException(
        status.HTTP_400_BAD_REQUEST,
        f"Cannot confirm price for ship {ship_id} with status {ship.status.value}",
        code="INVALID_SHIP_STATUS",
     )
    # 2. Get all containers attached to the ship
    ship_containers = [c for c in ship.containers if not c.deleted]

    if not ship_containers:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"No containers found for ship {ship_id}",
            code="NO_CONTAINERS_FOUND",
        )

    ship_container_ids = {c.id for c in ship_containers}

    # 3. Fetch ship items
    ship_items = ship_item_repo.get_by_ship_id(ship_id)

    # 4. Collect container IDs covered by ship items
    container_ids_in_items = set()
    for item in ship_items:
        container_ids_in_items.update(
            c.id for c in item.containers if not getattr(c, "deleted", False)
        )

    # 5. Fulfillment check
    missing_container_ids = ship_container_ids - container_ids_in_items
    if missing_container_ids:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot confirm price. Containers not priced: {list(missing_container_ids)}",
            code="CONTAINERS_NOT_PRICED",
        )

    # count containers
    container_count = len(ship_containers)

    # 6. Update containers + ship in one transaction
    with unit_of_work(ship_repo, ship_item_repo, container_repo):
        for container in ship_containers:
            container_repo.update(
                container.id,
                {"status": ContainerStatusEnum.PRICED},
            )
        ship_repo.update(ship_id, {"status": ShipStatusEnum.PRICED})
        # Pricing is settled; any still-open automatic offers are void
        cancel_open_offers_for_ship(ship_repo.db, ship_id, commit=False)

        email_message = {
            "job_type": "send_price_confirmed_email",
            "payload": {
                "to_email": ship.shipper.email,
                "shipper_name": ship.shipper.name,
                "tracking_number": ship.tracking_number,
                "container_count": container_count,
                "origin": ship.origin.value,
                "destination": ship.destination.value,
                "pickup_date": ship.pickup_date.strftime("%Y-%m-%d"),
                "delivery_date": ship.delivery_date.strftime("%Y-%m-%d"),
                "status": ShipStatusEnum.PRICED.value,
            },
        }

    # Publish only after a successful commit
    await sqs_client.publish_message(message_body=email_message)

    return GenericCUDResponse(
        status=True,
        success_message=f"Ship {ship_id} price confirmed and status updated to PRICED",
        result=None,
    )


@router.post("/ship/{ship_id}/price-request", response_model=GenericCUDResponse)
async def request_ship_price(
    ship_id: int,
    ship_repo: ShipRepository = Depends(get_ship_repo),
    container_repo: ContainerRepository = Depends(get_container_repo),
    ship_document_repo: ShipDocumentRepository = Depends(get_ship_document_repo),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    """
    Request price for a ship.
    Rule:
    - Ship must have containers
    - When ship -> PRICE_REQUESTED
      all related containers -> PRICE_REQUESTED
    """

    # validate required docs
    required_docs = [
        ShipDocumentTypeEnum.BILL_OF_LADING,
        ShipDocumentTypeEnum.PACKING_LIST,
    ]

    is_valid = ship_document_repo.has_required_documents(
        ship_id=ship_id,
        document_types=required_docs,
        allowed_statuses=[DocumentStatusEnum.APPROVED],
    )

    if not is_valid:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Bill of Lading and Packing List must be uploaded and approved by customer support before requesting price.",
            code="MISSING_SHIP_DOCUMENTS",
        )

    # 1. Fetch ship
    ship = ship_repo.get(ship_id)
    if ship.status != ShipStatusEnum.CREATED:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot request price for ship {ship_id} with status {ship.status.value}",
            code="INVALID_SHIP_STATUS",
        )

    # 2. Get all active containers
    ship_containers = [c for c in ship.containers if not c.deleted]

    if not ship_containers:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"No containers found for ship {ship_id}. Cannot request price.",
            code="NO_CONTAINERS_FOUND",
        )

    # count containers
    container_count = len(ship_containers)

    with unit_of_work(ship_repo, container_repo, ship_document_repo):
        # 3. Update containers
        for container in ship_containers:
            container_repo.update(
                container.id,
                {"status": ContainerStatusEnum.PRICE_REQUESTED},
            )

        # 4. Update ship status
        ship_repo.update(
            ship_id,
            {"status": ShipStatusEnum.PRICE_REQUESTED},
        )

        email_message = {
            "job_type": "send_price_requested_email",
            "payload": {
                "to_email": ship.shipper.email,
                "shipper_name": ship.shipper.name,
                "tracking_number": ship.tracking_number,
                "container_count": container_count,
                "origin": ship.origin.value,
                "destination": ship.destination.value,
                "pickup_date": ship.pickup_date.strftime("%Y-%m-%d"),
                "delivery_date": ship.delivery_date.strftime("%Y-%m-%d"),
            },
        }

    # Publish only after a successful commit
    await sqs_client.publish_message(message_body=email_message)

    return GenericCUDResponse(
        status=True,
        success_message=f"Ship {ship_id} price requested successfully",
        result=None,
    )


@router.post("/ship/{ship_id}/accept-ship", response_model=GenericCUDResponse)
async def accept_ship(
    ship_id: int,
    request: Request,
    payload: AssignShipItemsRequest,
    ship_repo: ShipRepository = Depends(get_ship_repo),
    ship_item_repo: ShipItemRepository = Depends(get_ship_item),
    ship_item_container_repo: ShipItemContainerRepository = Depends(get_user_aware_ship_itm_container_repo),
    container_repo: ContainerRepository = Depends(get_container_repo),
    payment_repo:PaymentRepository = Depends(get_payment_repo),
    payment_ship_repo:PaymentShipRepository = Depends(get_payment_ship_repo),
    sqs_client: SQSClient = Depends(get_sqs_client),
    current_user: dict = Depends(get_current_user),
):

    # 1. Fetch ship
    ship = ship_repo.get(ship_id)

    # 2. Validate ship status
    if ship.status != ShipStatusEnum.PRICED:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot accept ship items for ship {ship_id} with status {ship.status.value}",
            code="INVALID_SHIP_STATUS",
        )

    # 3. Fetch current ship items
    current_ship_items = ship_item_repo.get_by_ship_id(ship_id)
    current_item_ids = {item.id for item in current_ship_items}

    if not current_item_ids:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"No ship items found for ship {ship_id}. Cannot accept.",
            code="NO_SHIP_ITEMS",
        )

    # 4. Validate selected ship items
    selected_ids = set(payload.ship_item_ids or [])
    if not selected_ids:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "At least one ship item must be selected.",
            code="NO_SHIP_ITEMS_SELECTED",
        )

    invalid_ids = selected_ids - current_item_ids
    if invalid_ids:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Ship items {list(invalid_ids)} do not belong to ship {ship_id}",
            code="INVALID_SHIP_ITEMS",
        )

    # 5. Identify non-selected ship items
    non_selected_ids = current_item_ids - selected_ids

    # All DB writes below commit once, or roll back together
    with unit_of_work(
        ship_repo, ship_item_repo, ship_item_container_repo,
        container_repo, payment_repo, payment_ship_repo,
    ):
        # Auditable click-accept of the quote (also activates chosen insurance);
        # 409 QUOTE_CHANGED if the quote changed after the shipper downloaded it
        record_quote_acceptance(
            ship_repo.db, ship_id, int(current_user["sub"]), selected_ids,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            expected_document_hash=getattr(payload, "quote_hash", None),
        )
        cancel_open_offers_for_ship(ship_repo.db, ship_id, commit=False)

        non_selected_items = ship_item_repo.get_by_ids(non_selected_ids)

        # 6. Process non-selected items
        for item in non_selected_items:
            for container in list(item.containers):
                # 6.1 Unlink container and reset it so the shipper can reuse it
                container_repo.update(
                    container.id,
                    {"ship_id": None, "status": ContainerStatusEnum.CREATED},
                )

                # 6.2 Delete association rows in ship_item_container
                sic_id = ship_item_container_repo.get_id(item.id, container.id)
                if sic_id:
                    ship_item_container_repo.hard_delete(sic_id)

            # 6.3 Hard delete ship item
            ship_item_repo.hard_delete(item.id)

        # change status of selected items and their containers
        selected_items = ship_item_repo.get_by_ids(selected_ids)
        for item in selected_items:
            ship_item_repo.update(
                item.id,
                {"status": ShipItemStatusEnum.ACCEPTED_BY_SHIPPER}
            )
            for container in item.containers:
                container_repo.update(
                    container.id,
                    {"status": ContainerStatusEnum.ACCEPTED_BY_SHIPPER},
                )

        # 7. Update ship status
        ship_repo.update(ship_id, {"status": ShipStatusEnum.ACCEPTED_BY_SHIPPER})

        # 8. Generate commission payments for transporters
        generated_payments = generate_commission_payments_for_ship(
            ship_id, ship_item_repo, payment_repo, payment_ship_repo
        ) or []

        # Build email payloads while the session is still open
        email_messages = [
            {
                "job_type": "send_ship_accepted_email",
                "payload": {
                    "to_email": ship.shipper.email,
                    "shipper_name": ship.shipper.name,
                    "tracking_number": ship.tracking_number,
                    "ship_item_count": len(selected_ids),
                    "origin": ship.origin.value,
                    "destination": ship.destination.value,
                    "pickup_date": ship.pickup_date.strftime("%Y-%m-%d"),
                    "delivery_date": ship.delivery_date.strftime("%Y-%m-%d"),
                    "status": ShipStatusEnum.ACCEPTED_BY_SHIPPER.value,
                },
            }
        ]
        # One commission email per transporter
        for data in generated_payments:
            email_messages.append({
                "job_type": "send_commission_email",
                "payload": {
                    "to_email": data["transporter"].email,
                    "transporter_name": data["transporter"].name,
                    "ship_tracking_number": ship.tracking_number,
                    "ship_item_count": len(data["items"]),
                    "commission": f"{data['commission']:.2f}",
                    "vat": f"{data['vat']:.2f}",
                    "total": f"{data['total']:.2f}",
                },
            })

    # Notify shipper and transporters only after a successful commit
    for message in email_messages:
        await sqs_client.publish_message(message_body=message)
    await on_ship_status_changed(ship_id, ShipStatusEnum.PRICED, ShipStatusEnum.ACCEPTED_BY_SHIPPER, sqs_client=sqs_client)

    return GenericCUDResponse(
        status=True,
        success_message=f"Ship {ship_id} accepted successfully by shipper.",
        result=None,
    )

@router.get("/{ship_id}/list-accepted-ship-items", response_model=List[ShipItemShipperResponse])
def list_accepted_ship_items(
    ship_id: int,
    ship_repo: ShipRepository = Depends(get_ship_repo),
    ship_item_repo: ShipItemRepository = Depends(get_ship_item)
):
    ship: Ship = ship_repo.get(ship_id)
    # Accepted items stay visible for the rest of the shipment's life (allocated, in transit, completed)
    if ship.status not in (*ACTIVE_SHIP_STATUSES, ShipStatusEnum.COMPLETED):
        return []
    ship_item_list: List[ShipItem] = ship_item_repo.get_by_ship_id(ship_id=ship_id)
    return ship_item_list



# Include ship document endpoints
router.include_router(ship_document.router, prefix="/{ship_id}/documents")

@transporter_router.get(
    "/{ship_id}/payment",
    response_model=List[PaymentResponse]
)
def get_payment_for_ship(
    ship_id: int,
    transporter_id: int = Depends(get_current_user_tenant),
    payment_ship_repo: PaymentShipRepository = Depends(get_payment_ship_repo),
):
    return payment_ship_repo.get_payments_by_ship_and_transporter(
        ship_id=ship_id,
        transporter_id=transporter_id,
    )





@cs_router.get(
    "/{ship_id}/documents",
    response_model=ShipDocumentsResponse
)
async def get_ship_documents_for_cs(
    ship_id: int,
    ship_repo: ShipRepository = Depends(get_user_aware_repository(ShipRepository)),
    document_repo: ShipDocumentRepository = Depends(get_user_aware_repository(ShipDocumentRepository)),
):
    """
    Get all documents for a ship (CS read-only).
    """
    # Ensure ship exists
    ship_repo.get(ship_id)

    docs = document_repo.get_by_ship_id(ship_id)

    documents = [
        await DocumentService.to_ship_document_response(doc=doc)
        for doc in docs
    ]

    return ShipDocumentsResponse(
        ship_id=ship_id,
        documents=documents
    )


@transporter_router.get(
    "/{ship_id}/documents",
    response_model=ShipDocumentsResponse
)
async def get_ship_documents_for_transporter(
    ship_id: int,
    ship_repo: ShipRepository = Depends(get_user_aware_repository(ShipRepository)),
    document_repo: ShipDocumentRepository = Depends(get_user_aware_repository(ShipDocumentRepository)),
    user: dict = Depends(transporter_only),
):
    """
    Get all documents for a ship (Transporter read-only).
    """

    ship = ship_repo.get(ship_id)
    transporter_id = user.get("organization_id")
    is_associated = any(
        item.transporter_id == transporter_id
        for item in ship.ship_items
    )

    if not is_associated:
        raise CustomHTTPException(
            status.HTTP_403_FORBIDDEN,
            "You are not allowed to access documents for this shipment.",
            code="TRANSPORTER_NOT_ASSOCIATED_WITH_SHIP",
        )

    docs = document_repo.get_by_ship_id(ship_id)
    documents = [
        await DocumentService.to_ship_document_response(doc=doc)
        for doc in docs
    ]

    return ShipDocumentsResponse(
        ship_id=ship_id,
        documents=documents,
    )


"""

TRACKING 

"""


@public_router.get(
    "/{tracking_number}",
    response_model=GenericCUDResponse[List[PublicTrackingResponse]]
)
async def track_ship(
    tracking_number: str,
    filter_type: TrajectoryFilterTypeEnum = Query(
            default=TrajectoryFilterTypeEnum.TIME,
            description="Filter trajectories by status"
    ),
    ship_repo: ShipRepository = Depends(get_shared_ship_repo),
    location_repo: LocationLogRepository = Depends(get_location_log_repo),
):

    validate_tracking_number(tracking_number=tracking_number)
    ship = ship_repo.get_by_tracking_number(tracking_number)

    validate_tracking_ship_status(status = ship.status)

    result: List[PublicTrackingFilter] = [
        PublicTrackingFilter(
            truck_id=item.truck_id,
            updated_at=item.updated_at,
            ship_item=PublicShipItemResponse.from_orm(item)
        )
        for item in ship.ship_items
        if item.truck_id
    ]

    location_log_result = {}
    if filter_type == TrajectoryFilterTypeEnum.ALL:
        location_log_result = await location_repo.get_locations_trajectory_for_trucks_all(filters=result)
    elif filter_type == TrajectoryFilterTypeEnum.TIME:
        location_log_result = await location_repo.get_locations_trajectory_for_trucks_with_time(filters=result)
    elif filter_type == TrajectoryFilterTypeEnum.DISTANCE:
        location_log_result = await location_repo.get_locations_trajectory_for_trucks_with_distance(filters=result)

    return GenericCUDResponse(
        status=True,
        success_message=f"Tracking data for ship {tracking_number}",
        result=location_log_result
    )

@router.get(
    "/track-for-shipper/{ship_id}",
    response_model=GenericCUDResponse[List[PublicTrackingResponse]]
)
async def track_ship_for_shipper(
    ship_id: int,
    filter_type: TrajectoryFilterTypeEnum = Query(
        default=TrajectoryFilterTypeEnum.TIME,
        description="Filter trajectories by status"
    ),
    ship_repo: ShipRepository = Depends(get_tenant_aware_repository(ShipRepository)),
    location_repo: LocationLogRepository = Depends(get_location_log_repo),
):    
    ship: Ship = ship_repo.get(id=ship_id)
    validate_tracking_ship_status(status = ship.status)
    result: List[PublicTrackingFilter] = [
        PublicTrackingFilter(
            truck_id=item.truck_id,
            updated_at=item.updated_at,
            ship_item=PublicShipItemResponse.from_orm(item)
        )
        for item in ship.ship_items
        if item.truck_id
    ]

    location_log_result = {}
    if filter_type == TrajectoryFilterTypeEnum.ALL:
        location_log_result = await location_repo.get_locations_trajectory_for_trucks_all(filters=result)
    elif filter_type == TrajectoryFilterTypeEnum.TIME:
        location_log_result = await location_repo.get_locations_trajectory_for_trucks_with_time(filters=result)
    elif filter_type == TrajectoryFilterTypeEnum.DISTANCE:
        location_log_result = await location_repo.get_locations_trajectory_for_trucks_with_distance(filters=result)

    return GenericCUDResponse(
        status=True,
        success_message=f"Tracking data for ship",
        result=location_log_result
    )

@cs_router.get(
    "/track-for-cs/{ship_id}",
    response_model=GenericCUDResponse[List[PublicTrackingResponse]]
)
async def track_ship_for_cs(
    ship_id: int,
    filter_type: TrajectoryFilterTypeEnum = Query(
        default=TrajectoryFilterTypeEnum.TIME,
        description="Filter trajectories by status"
    ),
    ship_repo: ShipRepository = Depends(get_user_aware_repository(ShipRepository)),
    location_repo: LocationLogRepository = Depends(get_location_log_repo),
):    
    ship: Ship = ship_repo.get(id=ship_id)
    validate_tracking_ship_status(status = ship.status)
    result: List[PublicTrackingFilter] = [
        PublicTrackingFilter(
            truck_id=item.truck_id,
            updated_at=item.updated_at,
            ship_item=PublicShipItemResponse.from_orm(item)
        )
        for item in ship.ship_items
        if item.truck_id
    ]

    location_log_result = {}
    if filter_type == TrajectoryFilterTypeEnum.ALL:
        location_log_result = await location_repo.get_locations_trajectory_for_trucks_all(filters=result)
    elif filter_type == TrajectoryFilterTypeEnum.TIME:
        location_log_result = await location_repo.get_locations_trajectory_for_trucks_with_time(filters=result)
    elif filter_type == TrajectoryFilterTypeEnum.DISTANCE:
        location_log_result = await location_repo.get_locations_trajectory_for_trucks_with_distance(filters=result)

    return GenericCUDResponse(
        status=True,
        success_message=f"Tracking data for ship",
        result=location_log_result
    )

@transporter_router.get(
    "/track-for-transporter/{ship_id}",
    response_model=GenericCUDResponse[List[PublicTrackingResponse]]
)
async def track_ship_for_transporter(
    ship_id: int,
    filter_type: TrajectoryFilterTypeEnum = Query(
        default=TrajectoryFilterTypeEnum.TIME,
        description="Filter trajectories by status"
    ),
    organization_id: int = Depends(get_current_user_tenant),
    ship_repo: ShipRepository = Depends(get_user_aware_repository(ShipRepository)),
    location_repo: LocationLogRepository = Depends(get_location_log_repo),
):    
    ship: Ship = ship_repo.get(id=ship_id)
    ship_items: List[ShipItem] = ship.ship_items
    validate_tracking_ship_status(status = ship.status)
    result: List[PublicTrackingFilter] = [
        PublicTrackingFilter(
            truck_id=item.truck_id,
            updated_at=item.updated_at,
            ship_item=PublicShipItemResponse.from_orm(item)
        )
        for item in ship_items
        if item.truck_id and item.transporter_id == organization_id
    ]

    location_log_result = {}
    if filter_type == TrajectoryFilterTypeEnum.ALL:
        location_log_result = await location_repo.get_locations_trajectory_for_trucks_all(filters=result)
    elif filter_type == TrajectoryFilterTypeEnum.TIME:
        location_log_result = await location_repo.get_locations_trajectory_for_trucks_with_time(filters=result)
    elif filter_type == TrajectoryFilterTypeEnum.DISTANCE:
        location_log_result = await location_repo.get_locations_trajectory_for_trucks_with_distance(filters=result)

    return GenericCUDResponse(
        status=True,
        success_message=f"Tracking data for ship",
        result=location_log_result
    )



"""

    PAYMENT

"""
 
@cs_router.get("/payments", response_model=PaginatedPaymentResponse)
async def list_payments_cs(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),

    payment_id: Optional[uuid.UUID] = Query(None),
    ship_id: Optional[int] = Query(None),
    transporter_id: Optional[int] = Query(None),
    payment_method: Optional[PaymentMethodEnum] = Query(None),
    confirmation_method: Optional[ConfirmationMethodEnum] = Query(None),
    paid: Optional[bool] = Query(None),

    repo: PaymentRepository = Depends(get_user_aware_repository(PaymentRepository)),
):

    payments, total,  page, per_page, total_pages = repo.list_payments(
        page=page,  per_page=per_page, payment_id=payment_id, ship_id=ship_id, transporter_id=transporter_id,
        payment_method=payment_method, confirmation_method=confirmation_method, paid=paid,
    )

    payment_response = [await DocumentService.to_payment_response(payment=payment) for payment in payments]

    return PaginatedPaymentResponse( items=payment_response, total=total, page=page, per_page=per_page, pages=total_pages)

@cs_router.patch("/payments/confirm/{id}")
async def confirm_manual_payment_by_cs(
    id: int,
    repo: PaymentRepository = Depends(get_user_aware_payment_repo),
    ship_repo: ShipRepository = Depends(get_user_aware_ship_repo),
    ship_item_repo: ShipItemRepository = Depends(get_ship_item_repo),
    sqs_client = Depends(get_sqs_client)

):
    payment: Payment = repo.get(id=id)
    if payment.paid:
        raise CustomHTTPException(
            status.HTTP_409_CONFLICT,
            f"Payment {id} is already paid",
            code="PAYMENT_ALREADY_PAID",
        )
    validate_manual_confirmation(payment=payment)
    if not payment.ship_items:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Payment {id} has no ship items",
            code="PAYMENT_HAS_NO_SHIP_ITEMS",
        )

    # Mark paid + start ship items + sync ship status in one transaction
    with unit_of_work(repo, ship_repo, ship_item_repo):
        fulfillment_service = PaymentFulfillmentService(repo, ship_item_repo, ship_repo)
        fulfillment = fulfillment_service.fulfill(payment)
        if not fulfillment:
            # Lost a race with another confirmation (row is locked, re-checked)
            raise CustomHTTPException(
                status.HTTP_409_CONFLICT,
                f"Payment {id} is already paid",
                code="PAYMENT_ALREADY_PAID",
            )
        email_messages = build_payment_paid_email_messages(payment)

    # Transporter paid email + shipper transporter-moving email, after commit.
    # A failed SQS publish lands in the outbox (dispatch_outbox job) instead of being lost.
    from src.notifications.hooks import on_ship_status_changes
    from src.notifications.outbox import publish_many_or_enqueue

    await publish_many_or_enqueue(sqs_client, repo.db, email_messages)
    # ACCEPTED_BY_SHIPPER -> ALLOCATED / READY_FOR_PICKUP (never raises)
    await on_ship_status_changes(fulfillment.status_changes, sqs_client=sqs_client)

    return GenericCUDResponse(
        status=True,
        success_message=f"Payment {id} confirmed",
        result={
            "payment_id": id,
            "paid": True,
            "ship_ids": sorted({item.ship_id for item in payment.ship_items}),
        },
    )
