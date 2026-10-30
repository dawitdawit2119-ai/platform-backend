from decimal import Decimal
from typing import List, Optional
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from src.api.schemas.generic import GenericCUDResponse
from src.api.schemas.ship_item import ShipItemAssignTruckResponse, ShipItemCreate, ShipItemDocumentResponse, ShipItemPaginatedResponse, ShipItemResponse, ShipItemUpdate, PricedShipItemsAggregatedResponse, TransporterGroupedResponse, TransporterShipItem
from src.api.schemas.ship_item_document import ShipItemDocument_Response
from src.core.db.decorators import transactional_endpoint
from src.core.exceptions import CustomHTTPException
from src.domain.enums.container import ContainerSizeEnum
from src.domain.enums.organization import OrganizationTypeEnum
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum, ShipItemStatusEnum
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.truck import TruckTypeEnum
from src.domain.enums.document import DocumentTypeEnum,DocumentStatusEnum
from src.models.models import Container, Driver, Ship, ShipItem, ShipItemContainer, ShipItemDocument, Truck
from src.repositories.container_repository import ContainerRepository
from src.repositories.driver_repository import DriverRepository
from src.repositories.organization_repository import OrganizationRepository
from src.repositories.ship_item_container_repository import ShipItemContainerRepository
from src.repositories.ship_item_document_repository import ShipItemDocumentRepository
from src.repositories.ship_item_repository import ShipItemRepository
from src.repositories.ship_repository import ShipRepository
from src.repositories.dependencies import get_tenant_aware_repository,get_user_aware_repository
from src.core.security.dependencies import get_current_user_tenant, shipper_only,cs_only, transporter_only, require_roles
from src.core.security.roles import Roles
from src.repositories.truck_repository import TruckRepository
from src.repositories.document_repository import DocumentRepository

from src.services.document import DocumentService
from src.core.file_utils import validate_extension_from_filename
from src.validation.ship_item import validate_create, validate_update
from src.aws_sqs_client.dependencies import get_sqs_client
from src.aws_sqs_client.sqs_client import SQSClient
from src.domain.ship_status import ACTIVE_SHIP_STATUSES, sync_ship_status
from src.core.db.unit_of_work import unit_of_work
from src.notifications.hooks import on_ship_status_changed
from src.services.pricing_rules import get_returning_fee
from src.services.compliance_calendar_service import is_driver_compliant, is_truck_compliant
from src.services import demurrage_service, finance_hooks
from src.services.tracking import hooks as tracking_hooks

router = APIRouter()


get_ship_item_repo = get_tenant_aware_repository(ShipItemRepository)
get_ship_item_doc_repo = get_tenant_aware_repository(ShipItemDocumentRepository)
get_user_aware_ship_item_doc_repo = get_user_aware_repository(ShipItemDocumentRepository)
get_user_aware_ship_item_repo = get_user_aware_repository(ShipItemRepository)
get_container_repo = get_user_aware_repository(ContainerRepository)
get_ship_item_container_repo = get_user_aware_repository(ShipItemContainerRepository)
get_ship_repo = get_user_aware_repository(ShipRepository)
get_organization_repo = get_user_aware_repository(OrganizationRepository)

get_document_repo = get_tenant_aware_repository(DocumentRepository)

# restricted statuses
RESTRICTED_STATUSES = [
  ShipItemStatusEnum.ACCEPTED_BY_SHIPPER,
  ShipItemStatusEnum.REJECTED_BY_SHIPPER,
  ShipItemStatusEnum.STARTED,
  ShipItemStatusEnum.PICKED_UP,
  ShipItemStatusEnum.DELIVERED,


]
RETURNING_FEE = get_returning_fee()  # PRICING_RETURNING_FEE, default 10000 ETB


def get_transporter_ship_item(
    ship_item_id: int,
    organization_id: int,
    repo_ship_item: ShipItemRepository,
) -> ShipItem:
    """
    Load a ship item and ensure it is assigned to the caller's transporter organization.
    Raises 404 otherwise (does not reveal other tenants' items).
    """
    ship_item: ShipItem = repo_ship_item.get(ship_item_id)
    if ship_item.transporter_id != organization_id:
        raise CustomHTTPException(
            status.HTTP_404_NOT_FOUND,
            "Ship item not found or not assigned to your organization",
            code="SHIP_ITEM_NOT_FOUND",
        )
    return ship_item


def validate_document_belongs_to_ship_item(
    document_id: int,
    ship_item: ShipItem,
    repo_document: ShipItemDocumentRepository,
) -> ShipItemDocument:
    """
    Ensure the document belongs to the given (already ownership-checked) ship item.
    Raises 404 if not found or mismatch.
    Returns the document if valid.
    """
    document: ShipItemDocument = repo_document.get(document_id)
    if document.ship_item_id != ship_item.id:
        raise HTTPException(
            status_code=404,
            detail="Document not found or does not belong to this ship item"
        )

    return document


@router.get("/shipper", dependencies=[Depends(shipper_only)], response_model=PricedShipItemsAggregatedResponse)
def list_priced_ship_items_for_shipper(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    ship_id: Optional[int] = None,
    organization_id: int = Depends(get_current_user_tenant),
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
):
    # Ship items of the caller's own PRICED ships (scoped on Ship.organization_id), one query
    items, total, page, per_page, pages = repo.paginated_list_for_shipper(
        organization_id=organization_id,
        ship_status=ShipStatusEnum.PRICED,
        page=page,
        per_page=per_page,
        ship_id=ship_id,
    )

    # If no items, return early
    if not items:
        return PricedShipItemsAggregatedResponse(
            status=True,
            message="Priced ship items fetched successfully",
            items=[],
            total=total,
            page=page,
            pages=pages,
            per_page=per_page
        )
    
    # Group ship items by transporter
    transporter_groups = {}
    for item in items:
        transporter_id = item.transporter_id
        if transporter_id not in transporter_groups:
            # Ship-level data comes from the first item's ship in this group
            ship = item.ship
            transporter_groups[transporter_id] = {
                "transporter_id": transporter_id,
                "ship_items": [],
                "total_price": Decimal("0.0"),
                "total_containers": 0,
                "currency": item.currency,
                "pickup_date": ship.pickup_date if ship else None,
                "delivery_date": ship.delivery_date if ship else None,
            }

        # Add ship item to group (without ship-level data)
        transporter_groups[transporter_id]["ship_items"].append(TransporterShipItem.model_validate(item))
        transporter_groups[transporter_id]["total_price"] += item.computed_price
        transporter_groups[transporter_id]["total_containers"] += len(item.containers)
    
    # Convert to response format
    grouped_items = [TransporterGroupedResponse(**group) for group in transporter_groups.values()]

    return PricedShipItemsAggregatedResponse(
        status=True,
        message="Priced ship items fetched successfully",
        items=grouped_items,
        total=total,
        page=page,
        pages=pages,
        per_page=per_page
    )


@router.get("/{id}/shipper", dependencies=[Depends(shipper_only)], response_model=ShipItemResponse)
def get_priced_ship_item_for_shipper(
    id: int,
    organization_id: int = Depends(get_current_user_tenant),
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    ship_repo: ShipRepository = Depends(get_ship_repo),
):
    ship_item = repo.get(id)

    if not ship_item:
        raise HTTPException(
            status_code=404,
            detail="Ship item not found"
        )

    # Ship must belong to the caller's (shipper) organization and be PRICED
    ship = ship_repo.get(ship_item.ship_id)
    if not ship or ship.organization_id != organization_id:
        raise HTTPException(
            status_code=404,
            detail="Ship item not found"
        )
    if ship.status != ShipStatusEnum.PRICED:
        raise HTTPException(
            status_code=404,
            detail="Priced ship item not found - ship is not in PRICED status"
        )
    
    # Load ship data to get pickup_date and delivery_date
    if ship:
        ship_item.pickup_date = ship.pickup_date
        ship_item.delivery_date = ship.delivery_date
    
    return ShipItemResponse.model_validate(ship_item)


@router.get("/",dependencies=[Depends(cs_only)], response_model=ShipItemPaginatedResponse)
def list_ship_items(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    ship_id: Optional[int] = None,
    transporter_id: Optional[int] = None,
    status: Optional[ShipItemStatusEnum] = None,
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
):
    filters = {
        "ship_id": ship_id,
        "transporter_id":transporter_id,
        "status": status.value if status else None
    }

    items, total, page, per_page, pages = repo.paginated_list(page=page, per_page=per_page, filters=filters)

    return ShipItemPaginatedResponse(
        status=True,
        message="Ship items fetched successfully",
        items=items,
        total=total,
        page=page,
        pages=pages,
        per_page=per_page
    )


@router.post("/",dependencies=[Depends(cs_only)], status_code=status.HTTP_201_CREATED, response_model=GenericCUDResponse)
def create_ship_item(
    payload: ShipItemCreate,
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    container_repo: ContainerRepository = Depends(get_container_repo),
    # ship_item_container_repo: ShipItemContainerRepository = Depends(get_ship_item_container_repo),
    ship_repo: ShipRepository = Depends(get_ship_repo),
    orgainzation_repo: OrganizationRepository = Depends(get_organization_repo)
):
    
    transporter = orgainzation_repo.get_by_id_and_type(id=payload.transporter_id, type=OrganizationTypeEnum.TRANSPORTER)
    containers: List[Container] = container_repo.get_by_ids(ids=payload.container_ids)
    validate_create(data = payload, containers = containers, 
                    assigned_container_exisits = repo.validate_containers_not_assigned(container_ids=payload.container_ids,
                    ship_item_id=None))
    
    has_returning_container: bool = any(c.is_returning for c in containers)

    ship_item = ShipItem(
        ship_id=payload.ship_id,
        truck_id=None,
        driver_id=None,
        # transporter_id=payload.transporter_id,
        payment_id=None,
        computed_price= payload.computed_price if not has_returning_container else payload.computed_price + RETURNING_FEE,
        returning_price= None if not has_returning_container else RETURNING_FEE,
        currency="ETB",
        status=ShipItemStatusEnum.CREATED,
        organization_id = ship_repo.get_organization_id_by_ship_id(payload.ship_id)
    )
    
    # data = payload.model_dump()
    # ship_item = repo.create(data)
    ship_item.transporter = transporter
    ship_item.containers = containers
    ship_item = repo.create_ship_item(ship_item=ship_item)

    return GenericCUDResponse(
        status=True,
        success_message="Ship item created successfully",
        result=ShipItemResponse.model_validate(ship_item)
    )



@router.get("/{id}",dependencies=[Depends(cs_only)],response_model=ShipItemResponse)
def get_ship_item(
    id: int,
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    ):
    ship_item = repo.get(id)
    return ShipItemResponse.model_validate(ship_item)


@router.get("/detail-for-tracking/{id}", dependencies=[Depends(cs_only)])
def get_ship_item_for_tracking(
    id: int,
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
):
    ship_item = repo.get(id)

    # Force-load only what you want
    _ = ship_item.truck
    _ = ship_item.driver
    _ = ship_item.transporter
    _ = ship_item.containers

    return ship_item


@router.patch(
    "/{ship_item_id}",
    dependencies=[Depends(cs_only)],
    response_model=GenericCUDResponse,
)
# @transactional_endpoint()
def update_ship_item(
    ship_item_id: int,
    payload: ShipItemUpdate,
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    ship_item_container_repo: ShipItemContainerRepository = Depends(get_ship_item_container_repo),
    container_repo: ContainerRepository = Depends(get_container_repo),
    orgainzation_repo: OrganizationRepository = Depends(get_organization_repo)
):
    ship_item: ShipItem = repo.get(ship_item_id)
    if ship_item.status in RESTRICTED_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot update ship_item with status {ship_item.status.value}",
            code="SHIP_ITEM_RESTRICTED_STATUS"
     )
    
    containers: List[Container] = container_repo.get_by_ids(ids=payload.container_ids)

    validate_update(data = payload, 
                    ship_item= ship_item,
                    containers = containers, 
                    assigned_container_exisits = repo.validate_containers_not_assigned(container_ids=payload.container_ids, 
                                                                                           ship_item_id=ship_item_id))

    has_returning_container: bool = any(c.is_returning for c in containers)

    if payload.container_ids:
        # Has change on container 
        # repo.remove_all_containers_from_ship_items(ship_item_id=ship_item_id)
        # current_containers = list(ship_item.containers)  # copy to avoid modification during iteration
        for old_container in ship_item.containers:
            ship_item_container_repo.remove_association(container_id=old_container.id, ship_item_id=ship_item_id)
            
        for container in containers:
            assoc = ShipItemContainer(
                ship_item_id=ship_item_id,
                container_id=container.id
            )
            ship_item_container_repo.create_association(association=assoc)
    
    if payload.transporter_id:
        transporter = orgainzation_repo.get_by_id_and_type(id=payload.transporter_id, type=OrganizationTypeEnum.TRANSPORTER)
        ship_item.transporter = transporter

    if payload.container_ids:
        ship_item.returning_price = None if not has_returning_container else RETURNING_FEE

    if payload.computed_price:
        ship_item.computed_price = payload.computed_price if not has_returning_container else payload.computed_price + RETURNING_FEE
    
    ####
    ship_item = repo.update_ship_item(ship_item=ship_item)


    return GenericCUDResponse(
        status=True,
        success_message="Ship item updated successfully",
        result=ShipItemResponse.model_validate(ship_item),
    )



@router.delete("/{ship_item_id}",dependencies=[Depends(cs_only)], status_code=status.HTTP_204_NO_CONTENT)
def delete_ship_item(
    ship_item_id: int,
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    ship_item_container_repo: ShipItemContainerRepository = Depends(get_ship_item_container_repo),
):
    ship_item = repo.get(ship_item_id)
    if ship_item.status in RESTRICTED_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot delete ship_item with status {ship_item.status.value}",
            code="SHIP_ITEM_RESTRICTED_STATUS"
     )
    for assoc in ship_item.containers:
        assoc_id = ship_item_container_repo.get_id(ship_item_id, assoc.id)
        ship_item_container_repo.hard_delete(assoc_id)

    repo.hard_delete(ship_item_id)
    return

"""

TRANSPORTER ASSIGN

"""

# Truck / driver may be (re)assigned once the shipper accepted the item, before or after
# the commission is paid. Blocked once picked up / delivered, or before acceptance.
ASSIGN_ALLOWED_STATUSES = [
  ShipItemStatusEnum.ACCEPTED_BY_SHIPPER,
  ShipItemStatusEnum.STARTED,
]

@router.patch("/{ship_item_id}/assign_truck",
              dependencies=[Depends(transporter_only)],
              response_model=ShipItemAssignTruckResponse)
async def assign_truck(
    ship_item_id: int,
    truck_id: int,
    organization_id = Depends(get_current_user_tenant),
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    ship_repo: ShipRepository = Depends(get_ship_repo),
    truck_repo: TruckRepository = Depends(get_tenant_aware_repository(TruckRepository)),
    document_repo: DocumentRepository = Depends(get_document_repo),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    ship_item: ShipItem = get_transporter_ship_item(ship_item_id, organization_id, repo)

    if ship_item.status not in ASSIGN_ALLOWED_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot assign truck to ship item with status {ship_item.status.value}",
            code="SHIP_ITEM_RESTRICTED_STATUS"
     )

    # validate docs
    required_docs = [
        DocumentTypeEnum.LIBRE
    ]

    is_valid = document_repo.has_required_documents(
        organization_id=organization_id,
        truck_id=truck_id,
        document_types=required_docs,
        allowed_statuses=[DocumentStatusEnum.APPROVED],
    )

    if not is_valid:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Truck Libre must be uploaded before assigning to ship item.",
            code="MISSING_TRUCK_DOCUMENT",
        )

    truck: Truck = truck_repo.get(id=truck_id)

    compliance = is_truck_compliant(repo.db, truck.id)
    if not compliance.compliant:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Truck has expired or missing compliance items: "
            + ", ".join(f"{i.item_type} ({i.reason})" for i in compliance.issues),
            code="TRUCK_NOT_COMPLIANT",
        )
    #  40ft container requires flatbed truck
    has_40ft_container = any( 
       c.container_size == ContainerSizeEnum.FORTY_FEET
       for c in ship_item.containers
     )

    if has_40ft_container and truck.truck_type != TruckTypeEnum.FLATBED:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Ship item contains 40ft container(s). Only FLATBED trucks can be assigned.",
            code="INVALID_TRUCK_TYPE_FOR_CONTAINER",
    )

    if ship_item.truck_id == truck.id:
        return ShipItemAssignTruckResponse(status=True, message="Truck assigend")

    if truck.assigend:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Truck already assigend on another ship",
            code="SHIP_ITEM_RESTRICTED_STATUS")

    # Release previously assigned truck
    if ship_item.truck is not None:
        ship_item.truck.assigend = False

    ship_item.truck_id = truck.id     # Assign new truck
    truck.assigend = True            # Mark new truck as assigned

    repo.commit()
    old_status, new_status = sync_ship_status(ship_item.ship_id, ship_repo, repo)
    if old_status != new_status:
        await on_ship_status_changed(ship_item.ship_id, old_status, new_status, sqs_client=sqs_client)
    return ShipItemAssignTruckResponse(status=True, message="Truck assigend")


@router.patch("/{ship_item_id}/assign_driver",
              dependencies=[Depends(transporter_only)],
              response_model=ShipItemAssignTruckResponse)
async def assign_driver(
    ship_item_id: int,
    driver_id: int,
    organization_id = Depends(get_current_user_tenant),
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    ship_repo: ShipRepository = Depends(get_ship_repo),
    driver_repo: DriverRepository = Depends(get_tenant_aware_repository(DriverRepository)),
    document_repo: DocumentRepository = Depends(get_document_repo),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    ship_item: ShipItem = get_transporter_ship_item(ship_item_id, organization_id, repo)

    if ship_item.status not in ASSIGN_ALLOWED_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot assign driver to ship item with status {ship_item.status.value}",
            code="SHIP_ITEM_RESTRICTED_STATUS"
     )

    # validate docs
    required_docs = [
        DocumentTypeEnum.DRIVER_ID,
        DocumentTypeEnum.DRIVER_LICENSE
    ]

    is_valid = document_repo.has_required_documents(
        organization_id=organization_id,
        driver_id=driver_id,
        document_types=required_docs,
        allowed_statuses=[DocumentStatusEnum.APPROVED],
    )

    if not is_valid:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Driver id and license must be uploaded before assigning to ship item.",
            code="MISSING_DRIVER_DOCUMENTS",
        )

    driver: Driver = driver_repo.get(id=driver_id)

    compliance = is_driver_compliant(repo.db, driver.id)
    if not compliance.compliant:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Driver has expired or missing compliance items: "
            + ", ".join(f"{i.item_type} ({i.reason})" for i in compliance.issues),
            code="DRIVER_NOT_COMPLIANT",
        )

    if ship_item.driver_id == driver.id:
        return ShipItemAssignTruckResponse(status=True, message="Driver assigend")

    if driver.assigend:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Driver already assigend on another ship",
            code="SHIP_ITEM_RESTRICTED_STATUS")

    # Release previously assigned driver
    if ship_item.driver is not None:
        ship_item.driver.assigend = False

    ship_item.driver_id = driver.id   # Assign new driver
    driver.assigend = True            # Mark new driver as assigned
    repo.commit()
    old_status, new_status = sync_ship_status(ship_item.ship_id, ship_repo, repo)
    if old_status != new_status:
        await on_ship_status_changed(ship_item.ship_id, old_status, new_status, sqs_client=sqs_client)
    return ShipItemAssignTruckResponse(status=True, message="Driver assigend")


@router.patch(
    "/{ship_item_id}/mark-as-picked-up",
    dependencies=[Depends(transporter_only)],
    response_model=GenericCUDResponse,
    summary="Mark ship item as picked up (truck loaded)",
)
async def mark_as_picked_up_ship_item(
    ship_item_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    ship_repo: ShipRepository = Depends(get_ship_repo),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    ship_item: ShipItem = get_transporter_ship_item(ship_item_id, organization_id, repo)

    if ship_item.status != ShipItemStatusEnum.STARTED:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot mark ship item as picked up with status {ship_item.status.value}. Required status: started",
            code="SHIP_ITEM_RESTRICTED_STATUS",
        )

    if not ship_item.truck_id or not ship_item.driver_id:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Truck and driver must be assigned before marking ship item as picked up",
            code="SHIP_ITEM_TRUCK_DRIVER_REQUIRED",
        )

    with unit_of_work(repo, ship_repo):
        ship_item = repo.update(id=ship_item_id, obj_in={"status": ShipItemStatusEnum.PICKED_UP})
        # Loaded at the port: stop the port demurrage clock (no-op without free-time setup)
        picked_up_at = ship_item.updated_at
        for container in ship_item.containers:
            demurrage_service.on_container_gate_out(repo.db, container.id, picked_up_at)
        old_status, new_status = sync_ship_status(ship_item.ship_id, ship_repo, repo)

    tracking_hooks.on_ship_item_picked_up(repo.db, ship_item_id)
    if old_status != new_status:
        await on_ship_status_changed(ship_item.ship_id, old_status, new_status, sqs_client=sqs_client)

    return GenericCUDResponse(
        status=True,
        success_message="Ship item marked as picked up",
        result=ShipItemResponse.model_validate(ship_item),
    )

"""
-- end
"""

@router.post(
    "/{ship_item_id}/documents/",
    dependencies=[Depends(transporter_only)],
    response_model=ShipItemDocumentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create ship item document metadata",
)
async def upload_ship_item_document(
    ship_item_id: int,
    document_type: ShipItemDocumentTypeEnum = Form(..., description="Type of the document"),
    file: UploadFile = File(..., description="The document file to upload"),
    container_id: Optional[int] = Form(
        None, description="Container ID if document is for a specific container"
    ),
    organization_id: int = Depends(get_current_user_tenant),
    repo_document: ShipItemDocumentRepository = Depends(get_user_aware_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    repo_ship: ShipRepository = Depends(get_ship_repo),
    repo_container: ContainerRepository = Depends(get_container_repo),
    repo_ship_item_container: ShipItemContainerRepository = Depends(
        get_ship_item_container_repo
    ),
):
    ship_item = get_transporter_ship_item(ship_item_id, organization_id, repo_ship_item)

    # Validate ship item status before allowing document upload
    if ship_item.status not in (ShipItemStatusEnum.STARTED, ShipItemStatusEnum.PICKED_UP):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Document upload is only allowed after ship item has started. "
                f"Current ship item status: {ship_item.status.value}. "
                "Required status: started or picked_up"
            ),
        )

    # Validate ship status before allowing document upload
    ship = repo_ship.get(ship_item.ship_id)
    if ship.status not in ACTIVE_SHIP_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Document upload is only allowed while the shipment is active. "
                f"Current ship status: {ship.status.value}. "
                f"Allowed statuses: {', '.join(s.value for s in ACTIVE_SHIP_STATUSES)}"
            ),
        )

    # Validate file extension
    file_ext = validate_extension_from_filename(file.filename)

    # Validate container rules if container_id is provided
    if container_id:
        container = repo_container.get(container_id)

        # Verify container belongs to this ship item
        container_link_id = repo_ship_item_container.get_id(
            ship_item_id=ship_item_id,
            container_id=container_id,
        )

        if not container_link_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Container {container_id} does not belong to ship item {ship_item_id}",
            )

        # Extra rule for container interchange documents
        if (
            document_type == ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT
            and not container.is_returning
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Container is not returning",
            )

    # Delete existing documents before uploading new ones
    if container_id:
        # Container level upload - delete existing documents for this specific container
        existing_docs = [
            doc
            for doc in ship_item.ship_item_documents
            if doc.container_id == container_id
            and doc.document_type == document_type
            and not doc.deleted
        ]
        for existing_doc in existing_docs:
            repo_document.soft_delete(existing_doc.id)
    else:
        # Ship level upload - delete ALL documents of this type (both ship level and container level)
        existing_docs = [
            doc
            for doc in ship_item.ship_item_documents
            if doc.document_type == document_type and not doc.deleted
        ]
        for existing_doc in existing_docs:
            repo_document.soft_delete(existing_doc.id)

    # Create document record
    document = {
        "document_type": document_type,
        "file_path": str(await DocumentService.save_on_aws(file=file)),
        "ship_id": ship_item.ship_id,
        "ship_item_id": ship_item_id,
        "file_ext": file_ext,
        "status": DocumentStatusEnum.APPROVED,
        "container_id": container_id,
        # stamped with the uploading transporter's organization (previous tenant-aware behaviour)
        "organization_id": organization_id,
    }

    doc = repo_document.create(document)

    # Interchange document = empty container returned: stop the detention clock
    if document_type == ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT:
        targets = [container_id] if container_id else [c.id for c in ship_item.containers if c.is_returning]
        for cid in targets:
            demurrage_service.on_empty_container_returned(repo_document.db, cid, doc.created_at)
        repo_document.db.commit()

    return doc





@router.get(
    "/{ship_item_id}/documents/",
    response_model=List[ShipItemDocument_Response],
    dependencies=[Depends(transporter_only)],
    summary="List all metadata for a ship item"
)
async def list_ship_item_documents(
    ship_item_id: int,
    container_id: Optional[int] = Query(None, description="Filter by container ID"),
    organization_id: int = Depends(get_current_user_tenant),
    repo_ship_item: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
):
    ship_item: ShipItem = get_transporter_ship_item(ship_item_id, organization_id, repo_ship_item)
    documents = list(filter(lambda doc: not doc.deleted, ship_item.ship_item_documents))
    
    # Filter by container if specified
    if container_id is not None:
        documents = [doc for doc in documents if doc.container_id == container_id]
    
    result = [await DocumentService.to_ship_item_document_response(doc=document) for document in documents ]
    return result


@router.get(
    "/{ship_item_id}/documents/cs",
    response_model=List[ShipItemDocument_Response],
    dependencies=[Depends(require_roles(Roles.CS))],
    summary="List all metadata for a ship item cs user"
)
async def list_ship_item_documents_cs(
    ship_item_id: int,
    container_id: Optional[int] = Query(None, description="Filter by container ID"),
    repo_ship_item: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
):
    ship_item: ShipItem = repo_ship_item.get(ship_item_id)
    documents = list(filter(lambda doc: not doc.deleted, ship_item.ship_item_documents))

    # Filter by container if specified
    if container_id is not None:
        documents = [doc for doc in documents if doc.container_id == container_id]

    result = [await DocumentService.to_ship_item_document_response(doc=document) for document in documents ]
    return result


@router.get(
    "/{ship_item_id}/documents/shipper",
    response_model=List[ShipItemDocument_Response],
    dependencies=[Depends(require_roles(Roles.SHIPPER))],
    summary="List all metadata for a ship item for shipper"
)
async def list_ship_item_documents_shipper(
    ship_item_id: int,
    container_id: Optional[int] = Query(None, description="Filter by container ID"),
    repo_ship_item: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    repo_ship: ShipItemRepository = Depends(get_user_aware_repository(ShipRepository)),
    organization_id: int = Depends(get_current_user_tenant),
):
    ship_item: ShipItem = repo_ship_item.get(ship_item_id)
    ship: Ship = repo_ship.get(id=ship_item.ship_id)
    if ship.organization_id != organization_id:
        return []

    documents = list(filter(lambda doc: not doc.deleted, ship_item.ship_item_documents))

    # Filter by container if specified
    if container_id is not None:
        documents = [doc for doc in documents if doc.container_id == container_id]

    result = [await DocumentService.to_ship_item_document_response(doc=document) for document in documents ]
    return result

@router.get(
    "/{ship_item_id}/documents/{document_id}",
    dependencies=[Depends(transporter_only)],
    summary="Get metadata for a specific ship item document"
)
async def get_ship_item_document(
    ship_item_id: int,
    document_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    repo_document: ShipItemDocumentRepository = Depends(get_user_aware_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
):
    ship_item = get_transporter_ship_item(ship_item_id, organization_id, repo_ship_item)
    document = validate_document_belongs_to_ship_item(document_id, ship_item, repo_document)

    return await DocumentService.to_document_response(doc=document)


@router.patch(
    "/{ship_item_id}/documents/{document_id}",
    dependencies=[Depends(transporter_only)],
    summary="Update ship item document metadata"
)
async def update_ship_item_document(
    ship_item_id: int,
    document_id: int,
    document_type: Optional[ShipItemDocumentTypeEnum] = Form(None, description="Type of the document"),
    file: Optional[UploadFile] = File(None, description="The document file to upload"),
    organization_id: int = Depends(get_current_user_tenant),
    repo_document: ShipItemDocumentRepository = Depends(get_user_aware_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
):
    ship_item = get_transporter_ship_item(ship_item_id, organization_id, repo_ship_item)
    document = validate_document_belongs_to_ship_item(document_id, ship_item, repo_document)

    if file:
        file_ext = validate_extension_from_filename(file.filename)
        document.file_path = str(await DocumentService.save_on_aws(file=file))
        document.file_ext = file_ext

    if document_type:
        document.document_type = document_type

    repo_document.commit()
    repo_document.refresh(document)
    return document

@router.delete(
    "/{ship_item_id}/documents/{document_id}",
    dependencies=[Depends(transporter_only)],
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Soft delete ship item document metadata",
)
async def delete_ship_item_document(
    ship_item_id: int,
    document_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    repo_document: ShipItemDocumentRepository = Depends(get_user_aware_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
):
    ship_item = get_transporter_ship_item(ship_item_id, organization_id, repo_ship_item)
    document = validate_document_belongs_to_ship_item(document_id, ship_item, repo_document)

    success = repo_document.soft_delete(document.id)
    if not success:
        raise HTTPException(status_code=404, detail="Document not found or already deleted")

    return None  # 204 No Content


@router.patch(
    "/{ship_item_id}/mark-as-delivered",
    dependencies=[Depends(transporter_only)],
    status_code=status.HTTP_200_OK,
    summary="Mark ship item as delivered"
)
async def mark_as_delivered_ship_item(
    ship_item_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    repo_ship_item_document: ShipItemDocumentRepository = Depends(get_user_aware_repository(ShipItemDocumentRepository)),
    repo_ship_item: ShipItemRepository =  Depends(get_user_aware_repository(ShipItemRepository)),
    repo_container: ContainerRepository =  Depends(get_user_aware_repository(ContainerRepository)),
    repo_ship: ShipRepository =  Depends(get_user_aware_repository(ShipRepository)),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    
    ship_item: ShipItem = repo_ship_item.get(id=ship_item_id)
    if ship_item.transporter_id != organization_id: #CHECK IF SHIP ITEM IS ASSIGNED TO TRANSPORTER
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                detail="Ship item not found")
    
    containers: List[Container] = repo_container.get_containers_for_ship_item(ship_item_id=ship_item_id)

    if ship_item.status == ShipItemStatusEnum.DELIVERED:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ship item is already delivered")
    # STARTED kept for backward compatibility (items started before the picked_up step existed)
    if ship_item.status not in (ShipItemStatusEnum.STARTED, ShipItemStatusEnum.PICKED_UP):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Ship item is not in STARTED or PICKED_UP status")

    #FIXME ADD SHIP STATUS VALIDATION ALSO

    for container in containers:
        if container.is_returning:    
            if not repo_ship_item_document.exists_ship_item_document(
                container_id=container.id,
                ship_item_id=ship_item_id,
                status=DocumentStatusEnum.APPROVED,
                document_type=ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT
            ): raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Document type {ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT.value} not fulfilled for returning container {container.id}")
    
    if not repo_ship_item_document.exists_ship_item_document(
        ship_item_id=ship_item_id,
        status=DocumentStatusEnum.APPROVED,
        document_type=ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY
        ): raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail=f"Document type {ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY.value} not fulfilled")
    
    
    if not repo_ship_item_document.exists_ship_item_document(
        ship_item_id=ship_item_id,
        status=DocumentStatusEnum.APPROVED,
        document_type=ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY_OF_DOCUMENT
        ): raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,detail=f"Document type {ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY_OF_DOCUMENT.value} not fulfilled")


    # Release truck and driver so they can be assigned to other ship items
    if ship_item.truck is not None:
        ship_item.truck.assigend = False
    if ship_item.driver is not None:
        ship_item.driver.assigend = False

    # Status change, transporter payable and shipper invoice line commit together
    with unit_of_work(repo_ship_item, repo_ship):
        repo_ship_item.update(id=ship_item_id, obj_in={"status": ShipItemStatusEnum.DELIVERED})
        payable = finance_hooks.on_ship_item_delivered(repo_ship_item.db, ship_item_id)
        old_ship_status, new_ship_status = sync_ship_status(ship_item.ship_id, repo_ship, repo_ship_item)

    for message in getattr(payable, "_pending_messages", None) or []:
        await sqs_client.publish_message(message_body=message)
    tracking_hooks.on_ship_item_delivered(repo_ship_item.db, ship_item_id)
    if old_ship_status != new_ship_status:
        await on_ship_status_changed(ship_item.ship_id, old_ship_status, new_ship_status, sqs_client=sqs_client)

    if new_ship_status == ShipStatusEnum.COMPLETED and old_ship_status != new_ship_status:
        ship = repo_ship.get(id=ship_item.ship_id)
        # Push SQS job for shipper notification
        await sqs_client.publish_message(
            message_body={
                "job_type": "send_ship_completed_email",
                "payload": {
                    "to_email": ship.shipper.email,
                    "shipper_name": ship.shipper.name,
                    "ship_tracking_number": ship.tracking_number,
                    "ship_item_count": len(ship.ship_items),
                    "origin": ship.origin.value,
                    "destination": ship.destination.value,
                    "delivery_date": ship.delivery_date.strftime("%Y-%m-%d"),
                },
            }
        )

    return None
