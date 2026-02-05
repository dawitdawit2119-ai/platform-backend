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
router = APIRouter()


get_ship_item_repo = get_tenant_aware_repository(ShipItemRepository)
get_ship_item_doc_repo = get_tenant_aware_repository(ShipItemDocumentRepository)
get_user_aware_ship_item_repo = get_user_aware_repository(ShipItemRepository)
get_container_repo = get_user_aware_repository(ContainerRepository)
get_ship_item_container_repo = get_user_aware_repository(ShipItemContainerRepository)
get_ship_repo = get_user_aware_repository(ShipRepository)
get_organization_repo = get_user_aware_repository(OrganizationRepository)

get_document_repo = get_tenant_aware_repository(DocumentRepository)
# restricted statuses
RESTRICTED_STATUSES = [
  ShipItemStatusEnum.ACCEPTED_BY_SHIPPER,
  ShipItemStatusEnum.REJECTED_BY_SHIPPER
]
RETURNING_FEE = Decimal("10000")

def validate_document_belongs_to_ship_item(
    document_id: int,
    ship_item_id: int,
    repo_document: ShipItemDocumentRepository,
    repo_ship_item: ShipItemRepository
) -> ShipItemDocument:
    """
    Ensure the document belongs to the given ship item.
    Raises 404 if not found or mismatch.
    Returns the document if valid.
    """
    ship_item: ShipItem = repo_ship_item.get(ship_item_id)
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
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    ship_repo: ShipRepository = Depends(get_ship_repo),
):
    # First get ships with PRICED status for the current shipper
    ship_filters = {
        "status": ShipStatusEnum.PRICED.value
    }
    
    # Get PRICED ships for the current user
    ships_with_items, ship_total, ship_page, ship_per_page, ship_pages = ship_repo.paginated_list(
        page=1, per_page=1000, filters=ship_filters  # Get all PRICED ships
    )
    
    if not ships_with_items:
        return PricedShipItemsAggregatedResponse(
            status=True,
            message="Priced ship items fetched successfully",
            items=[],
            total=0,
            page=page,
            pages=0,
            per_page=per_page
        )
    
    # Get ship IDs from PRICED ships
    priced_ship_ids = [ship.id for ship in ships_with_items]
    
    # Filter by specific ship_id if provided
    if ship_id and ship_id not in priced_ship_ids:
        return PricedShipItemsAggregatedResponse(
            status=True,
            message="Priced ship items fetched successfully",
            items=[],
            total=0,
            page=page,
            pages=0,
            per_page=per_page
        )
    elif ship_id:
        priced_ship_ids = [ship_id]
    
    # Now get ship items for PRICED ships
    if len(priced_ship_ids) == 1:
        filters = {"ship_id": priced_ship_ids[0]}
        items, total, page, per_page, pages = repo.paginated_list(page=page, per_page=per_page, filters=filters)
    else:
        # For multiple ship IDs, we need to handle this differently
        # Let's get items for each ship individually and combine them
        all_items = []
        total_count = 0
        
        for ship_id in priced_ship_ids:
            ship_filters = {"ship_id": ship_id}
            items_for_ship, ship_total, _, _, _ = repo.paginated_list(page=1, per_page=1000, filters=ship_filters)
            all_items.extend(items_for_ship)
            total_count += ship_total
        
        # Apply pagination to the combined results
        start_idx = (page - 1) * per_page
        end_idx = start_idx + per_page
        items = all_items[start_idx:end_idx]
        total = total_count
        pages = (total + per_page - 1) // per_page
    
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
    
    # Load ship data once per unique ship (we already have the ships)
    ships = {ship.id: ship for ship in ships_with_items}
    
    # Group ship items by transporter
    transporter_groups = {}
    for item in items:
        transporter_id = item.transporter_id
        if transporter_id not in transporter_groups:
            # Find the ship for this transporter's items
            ship = ships.get(item.ship_id)
            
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
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    ship_repo: ShipRepository = Depends(get_ship_repo),
):
    ship_item = repo.get(id)
    
    if not ship_item:
        raise HTTPException(
            status_code=404,
            detail="Ship item not found"
        )
    
    # Check if the ship has PRICED status
    ship = ship_repo.get(ship_item.ship_id)
    if not ship or ship.status != ShipStatusEnum.PRICED:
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

    repo.soft_delete(ship_item_id)
    return

"""

TRANSPORTER ASSIGN

"""

ASSIGN_TRUCK_RESTRICTED_STATUSES = [
  ShipItemStatusEnum.CREATED,
  ShipItemStatusEnum.REJECTED_BY_SHIPPER
]

@router.patch("/{ship_item_id}/assign_truck",
              dependencies=[Depends(transporter_only)], 
              response_model=ShipItemAssignTruckResponse)
def assign_truck(
    ship_item_id: int,
    truck_id: int,
    organization_id = Depends(get_current_user_tenant),
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    truck_repo: TruckRepository = Depends(get_tenant_aware_repository(TruckRepository)),
    document_repo: DocumentRepository = Depends(get_document_repo),
): 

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

    ship_item: ShipItem = repo.get(ship_item_id)
    if(ship_item.transporter_id != organization_id):
         raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Invalid Shipper",
            code="SHIP_ITEM_RESTRICTED_STATUS")

    truck: Truck = truck_repo.get(id=truck_id)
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

    if truck.assigend:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Truck already assigend on another ship",
            code="SHIP_ITEM_RESTRICTED_STATUS")

    if ship_item.status in RESTRICTED_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot assign truck ship item with status {ship_item.status.value}",
            code="SHIP_ITEM_RESTRICTED_STATUS"
     )
    
    # Missing unassignment logic
    if ship_item.truck_id:  # If truck already assigned
        old_truck = truck_repo.get(ship_item.truck_id)
        old_truck.assigend = False  # Unassign previous truck

    ship_item.truck_id = truck.id     # Assign new truck
    truck.assigend = True            # Mark new truck as assigned

    repo.commit()
    return ShipItemAssignTruckResponse(status=True, message="Truck assigend")

@router.patch("/{ship_item_id}/assign_driver",
              dependencies=[Depends(transporter_only)], 
              response_model=ShipItemAssignTruckResponse)
def assign_driver(
    ship_item_id: int,
    driver_id: int,
    organization_id = Depends(get_current_user_tenant),
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    driver_repo: DriverRepository = Depends(get_tenant_aware_repository(DriverRepository)),
    document_repo: DocumentRepository = Depends(get_document_repo),

):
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
    ship_item: ShipItem = repo.get(ship_item_id)
    if(ship_item.transporter_id != organization_id):
        raise CustomHTTPException(
        status.HTTP_400_BAD_REQUEST,
        f"Invalid Shipper",
        code="SHIP_ITEM_RESTRICTED_STATUS")
    
    driver: Driver = driver_repo.get(id=driver_id)

    if driver.assigend:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Driver already assigend on another ship",
            code="SHIP_ITEM_RESTRICTED_STATUS")
    
    if ship_item.status in RESTRICTED_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot assign truck ship item with status {ship_item.status.value}",
            code="SHIP_ITEM_RESTRICTED_STATUS"
     )
    
    # Missing unassignment logic
    if ship_item.driver_id:  # If driver already assigned
        old_driver = driver_repo.get(ship_item.driver_id)
        old_driver.assigend = False  # Unassign previous driver

    ship_item.driver_id = driver.id   # Assign new driver
    driver.assigend = True            # Mark new driver as assigned
    repo.commit()
    return ShipItemAssignTruckResponse(status=True, message="Driver assigend")

"""
-- end
"""

@router.post(
    "/{ship_item_id}/documents/",
    dependencies=[Depends(transporter_only)],
    response_model=ShipItemDocumentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create ship item document metadata"
)
async def upload_ship_item_document(
    ship_item_id: int,
    document_type: ShipItemDocumentTypeEnum = Form(..., description="Type of the document"),
    file: UploadFile = File(..., description="The document file to upload"),
    container_id: Optional[int] = Form(None, description="Container ID if document is for a specific container"),
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
):
    try:
        ship_item = repo_ship_item.get(ship_item_id)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Ship item with ID {ship_item_id} not found or access denied"
        )
    
    file_ext = validate_extension_from_filename(file.filename)
    

    # Validate shipment has started
    from src.domain.enums.ship import ShipStatusEnum
    from src.domain.enums.container import ContainerStatusEnum
    from src.repositories.container_repository import ContainerRepository
    from src.models.models import Ship, Container
    
    try:
        ship = repo_ship_item.db.query(Ship).filter(Ship.id == ship_item.ship_id).first()
        if not ship:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Ship with ID {ship_item.ship_id} not found"
            )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Ship with ID {ship_item.ship_id} not found or access denied"
        )
    
    # Shipment must be in progress or completed
     # Shipment must be in progress or completed
    if ship.status not in [
        ShipStatusEnum.READY_FOR_PICKUP,
        ShipStatusEnum.IN_TRANSIT, 
        ShipStatusEnum.DELIVERED,
        ShipStatusEnum.COMPLETED
    ]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Document upload is only allowed after shipment has started. Current ship status: {ship.status.value}. Required statuses: ready_for_pickup, in_transit, delivered, or completed"
        )

    
    # Validate container and document type rules
    if document_type == ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT and container_id:
        
        # For container-level interchange documents, validate container
        try:
            # Use direct database access to bypass repository tenant filtering
            container = repo_ship_item.db.query(Container).filter(Container.id == container_id).first()
            if not container:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Container with ID {container_id} not found"
                )
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Container with ID {container_id} not found or access denied"
            )
        
        # Verify container belongs to this ship item
        from src.models.models import ShipItemContainer
        from sqlalchemy import select
        stmt = select(ShipItemContainer).where(
            ShipItemContainer.ship_item_id == ship_item_id,
            ShipItemContainer.container_id == container_id
        )
        container_link = repo_ship_item.db.scalar(stmt)
        
        if not container_link:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Container {container_id} does not belong to ship item {ship_item_id}"
            )
        
        # Check if container is marked as returning
        if not container.is_returning:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Container is not returning"
            )

    elif container_id:
        # For other document types, still validate container belongs to ship item if container_id is provided
        try:
            # Use direct database access to bypass repository tenant filtering
            container = repo_ship_item.db.query(Container).filter(Container.id == container_id).first()
            if not container:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Container with ID {container_id} not found"
                )
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Container with ID {container_id} not found or access denied"
            )
        
        # Verify container belongs to this ship item
        from src.models.models import ShipItemContainer
        from sqlalchemy import select
        stmt = select(ShipItemContainer).where(
            ShipItemContainer.ship_item_id == ship_item_id,
            ShipItemContainer.container_id == container_id
        )
        container_link = repo_ship_item.db.scalar(stmt)
        
        if not container_link:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Container {container_id} does not belong to ship item {ship_item_id}"
            )
    
    # Delete existing documents before uploading new ones
    if container_id:
        # Container level upload - delete existing documents for this specific container
        existing_docs = [
            doc for doc in ship_item.ship_item_documents 
            if doc.container_id == container_id and doc.document_type == document_type and not doc.deleted
        ]
        for existing_doc in existing_docs:
            repo_document.soft_delete(existing_doc.id)
    else:
        # Ship level upload - delete ALL documents of this type (both ship level and container level)
        existing_docs = [
            doc for doc in ship_item.ship_item_documents 
            if doc.document_type == document_type and not doc.deleted
        ]
        for existing_doc in existing_docs:
            repo_document.soft_delete(existing_doc.id)
    
    # Create Document record
    document = {
        "document_type": document_type,
        "file_path": str(await DocumentService.save_on_aws(file=file)),
        "ship_id": ship_item.ship_id,
        "ship_item_id": ship_item_id,
        "file_ext": file_ext,
        "status":DocumentStatusEnum.APPROVED,
        "container_id": container_id
    }
    return repo_document.create(document)

@router.get(
    "/{ship_item_id}/documents/",
    response_model=List[ShipItemDocument_Response],
    dependencies=[Depends(transporter_only)],
    summary="List all metadata for a ship item"
)
async def list_ship_item_documents(
    ship_item_id: int,
    container_id: Optional[int] = Query(None, description="Filter by container ID"),
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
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
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_ship_item_repo),
):
    document = validate_document_belongs_to_ship_item(
        document_id, ship_item_id, repo_document, repo_ship_item
    )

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
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_ship_item_repo),
):
    document = validate_document_belongs_to_ship_item(
        document_id, ship_item_id, repo_document, repo_ship_item
    )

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
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_ship_item_repo),
):
    document = validate_document_belongs_to_ship_item(
        document_id, ship_item_id, repo_document, repo_ship_item
    )

    success = repo_document.soft_delete(document.id)
    if not success:
        raise HTTPException(status_code=404, detail="Document not found or already deleted")

    return None  # 204 No Content


@router.patch(
    "/{ship_item_id}/complete",
    dependencies=[Depends(shipper_only)],
    status_code=status.HTTP_201_CREATED,
    summary="Make ship item complete"
)
async def complete_ship_item(
    ship_item_id: int,
    repo_ship_item_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_ship_item_repo),
    repo_container: ContainerRepository = Depends(get_container_repo),
    repo_ship: ShipRepository = Depends(get_ship_repo),
):
    
    ship_item: ShipItem = repo_ship_item.get(id=ship_item_id)
    containers: List[Container] = repo_container.get_containers_for_ship_item(ship_item_id=ship_item_id)
    
    if ship_item.status != ShipItemStatusEnum.STARTED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid status. Ship item must be in STARTED status to complete."
        )

    for container in containers:
        if container.is_returning:    
            if not repo_ship_item_document.exists_ship_item_document(
                container_id=container.id,
                ship_item_id=ship_item_id,
                status=DocumentStatusEnum.APPROVED,
                document_type=ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT
            ): raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Document type {ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT} not fulfilled for returning container {container.id}"
            )
    
    if not repo_ship_item_document.exists_ship_item_document(
        ship_item_id=ship_item_id,
        status=DocumentStatusEnum.APPROVED,
        document_type=ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY
        ): raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Document type {ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY} not fulfilled"
        )

    
    if not repo_ship_item_document.exists_ship_item_document(
        ship_item_id=ship_item_id,
        status=DocumentStatusEnum.APPROVED,
        document_type=ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY_OF_DOCUMENT
        ): raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Document type {ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY_OF_DOCUMENT} not fulfilled"
        )


    repo_ship_item.update(id=ship_item_id, obj_in={"status": ShipItemStatusEnum.DELIVERED})
    if repo_ship.are_all_ship_items_in_status(ship_id=ship_item.ship_id, expected_status=ShipItemStatusEnum.DELIVERED):
        repo_ship.update(id=ship_item.ship_id, obj_in={"status": ShipStatusEnum.COMPLETED})

    return None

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
router = APIRouter()


get_ship_item_repo = get_tenant_aware_repository(ShipItemRepository)
get_ship_item_doc_repo = get_tenant_aware_repository(ShipItemDocumentRepository)
get_user_aware_ship_item_repo = get_user_aware_repository(ShipItemRepository)
get_container_repo = get_user_aware_repository(ContainerRepository)
get_ship_item_container_repo = get_user_aware_repository(ShipItemContainerRepository)
get_ship_repo = get_user_aware_repository(ShipRepository)
get_organization_repo = get_user_aware_repository(OrganizationRepository)

get_document_repo = get_tenant_aware_repository(DocumentRepository)
# restricted statuses
RESTRICTED_STATUSES = [
  ShipItemStatusEnum.ACCEPTED_BY_SHIPPER,
  ShipItemStatusEnum.REJECTED_BY_SHIPPER
]
RETURNING_FEE = Decimal("10000")

def validate_document_belongs_to_ship_item(
    document_id: int,
    ship_item_id: int,
    repo_document: ShipItemDocumentRepository,
    repo_ship_item: ShipItemRepository
) -> ShipItemDocument:
    """
    Ensure the document belongs to the given ship item.
    Raises 404 if not found or mismatch.
    Returns the document if valid.
    """
    ship_item: ShipItem = repo_ship_item.get(ship_item_id)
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
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    ship_repo: ShipRepository = Depends(get_ship_repo),
):
    # First get ships with PRICED status for the current shipper
    ship_filters = {
        "status": ShipStatusEnum.PRICED.value
    }
    
    # Get PRICED ships for the current user
    ships_with_items, ship_total, ship_page, ship_per_page, ship_pages = ship_repo.paginated_list(
        page=1, per_page=1000, filters=ship_filters  # Get all PRICED ships
    )
    
    if not ships_with_items:
        return PricedShipItemsAggregatedResponse(
            status=True,
            message="Priced ship items fetched successfully",
            items=[],
            total=0,
            page=page,
            pages=0,
            per_page=per_page
        )
    
    # Get ship IDs from PRICED ships
    priced_ship_ids = [ship.id for ship in ships_with_items]
    
    # Filter by specific ship_id if provided
    if ship_id and ship_id not in priced_ship_ids:
        return PricedShipItemsAggregatedResponse(
            status=True,
            message="Priced ship items fetched successfully",
            items=[],
            total=0,
            page=page,
            pages=0,
            per_page=per_page
        )
    elif ship_id:
        priced_ship_ids = [ship_id]
    
    # Now get ship items for PRICED ships
    if len(priced_ship_ids) == 1:
        filters = {"ship_id": priced_ship_ids[0]}
        items, total, page, per_page, pages = repo.paginated_list(page=page, per_page=per_page, filters=filters)
    else:
        # For multiple ship IDs, we need to handle this differently
        # Let's get items for each ship individually and combine them
        all_items = []
        total_count = 0
        
        for ship_id in priced_ship_ids:
            ship_filters = {"ship_id": ship_id}
            items_for_ship, ship_total, _, _, _ = repo.paginated_list(page=1, per_page=1000, filters=ship_filters)
            all_items.extend(items_for_ship)
            total_count += ship_total
        
        # Apply pagination to the combined results
        start_idx = (page - 1) * per_page
        end_idx = start_idx + per_page
        items = all_items[start_idx:end_idx]
        total = total_count
        pages = (total + per_page - 1) // per_page
    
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
    
    # Load ship data once per unique ship (we already have the ships)
    ships = {ship.id: ship for ship in ships_with_items}
    
    # Group ship items by transporter
    transporter_groups = {}
    for item in items:
        transporter_id = item.transporter_id
        if transporter_id not in transporter_groups:
            # Find the ship for this transporter's items
            ship = ships.get(item.ship_id)
            
        transporter_groups[transporter_id] = {
             "transporter_id": transporter_id,
              "ship_items": [],
              "total_price": Decimal("0.0"),  
              "total_containers": 0,
              "currency": item.currency,
              "pickup_date": ship.pickup_date if ship else None,
              "delivery_date": ship.delivery_date if ship else None,
        }

        transporter_groups[transporter_id]["total_price"] += item.computed_price 

        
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
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    ship_repo: ShipRepository = Depends(get_ship_repo),
):
    ship_item = repo.get(id)
    
    if not ship_item:
        raise HTTPException(
            status_code=404,
            detail="Ship item not found"
        )
    
    # Check if the ship has PRICED status
    ship = ship_repo.get(ship_item.ship_id)
    if not ship or ship.status != ShipStatusEnum.PRICED:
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

    repo.soft_delete(ship_item_id)
    return

"""

TRANSPORTER ASSIGN

"""

ASSIGN_TRUCK_RESTRICTED_STATUSES = [
  ShipItemStatusEnum.CREATED,
  ShipItemStatusEnum.REJECTED_BY_SHIPPER
]

@router.patch("/{ship_item_id}/assign_truck",
              dependencies=[Depends(transporter_only)], 
              response_model=ShipItemAssignTruckResponse)
def assign_truck(
    ship_item_id: int,
    truck_id: int,
    organization_id = Depends(get_current_user_tenant),
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    truck_repo: TruckRepository = Depends(get_tenant_aware_repository(TruckRepository)),
    document_repo: DocumentRepository = Depends(get_document_repo),
): 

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

    ship_item: ShipItem = repo.get(ship_item_id)
    if(ship_item.transporter_id != organization_id):
         raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Invalid Shipper",
            code="SHIP_ITEM_RESTRICTED_STATUS")

    truck: Truck = truck_repo.get(id=truck_id)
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

    if truck.assigend:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Truck already assigend on another ship",
            code="SHIP_ITEM_RESTRICTED_STATUS")

    if ship_item.status in RESTRICTED_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot assign truck ship item with status {ship_item.status.value}",
            code="SHIP_ITEM_RESTRICTED_STATUS"
     )
    
    # Missing unassignment logic
    if ship_item.truck_id:  # If truck already assigned
        old_truck = truck_repo.get(ship_item.truck_id)
        old_truck.assigend = False  # Unassign previous truck

    ship_item.truck_id = truck.id     # Assign new truck
    truck.assigend = True            # Mark new truck as assigned

    repo.commit()
    return ShipItemAssignTruckResponse(status=True, message="Truck assigend")

@router.patch("/{ship_item_id}/assign_driver",
              dependencies=[Depends(transporter_only)], 
              response_model=ShipItemAssignTruckResponse)
def assign_driver(
    ship_item_id: int,
    driver_id: int,
    organization_id = Depends(get_current_user_tenant),
    repo: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
    driver_repo: DriverRepository = Depends(get_tenant_aware_repository(DriverRepository)),
    document_repo: DocumentRepository = Depends(get_document_repo),

):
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
    ship_item: ShipItem = repo.get(ship_item_id)
    if(ship_item.transporter_id != organization_id):
        raise CustomHTTPException(
        status.HTTP_400_BAD_REQUEST,
        f"Invalid Shipper",
        code="SHIP_ITEM_RESTRICTED_STATUS")
    
    driver: Driver = driver_repo.get(id=driver_id)

    if driver.assigend:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Driver already assigend on another ship",
            code="SHIP_ITEM_RESTRICTED_STATUS")
    
    if ship_item.status in RESTRICTED_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot assign truck ship item with status {ship_item.status.value}",
            code="SHIP_ITEM_RESTRICTED_STATUS"
     )
    
    # Missing unassignment logic
    if ship_item.driver_id:  # If driver already assigned
        old_driver = driver_repo.get(ship_item.driver_id)
        old_driver.assigend = False  # Unassign previous driver

    ship_item.driver_id = driver.id   # Assign new driver
    driver.assigend = True            # Mark new driver as assigned
    repo.commit()
    return ShipItemAssignTruckResponse(status=True, message="Driver assigend")

"""
-- end
"""

@router.post(
    "/{ship_item_id}/documents/",
    dependencies=[Depends(transporter_only)],
    response_model=ShipItemDocumentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create ship item document metadata"
)
async def upload_ship_item_document(
    ship_item_id: int,
    document_type: ShipItemDocumentTypeEnum = Form(..., description="Type of the document"),
    file: UploadFile = File(..., description="The document file to upload"),
    container_id: Optional[int] = Form(None, description="Container ID if document is for a specific container"),
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_user_aware_ship_item_repo),
):
    try:
        ship_item = repo_ship_item.get(ship_item_id)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Ship item with ID {ship_item_id} not found or access denied"
        )
    
    file_ext = validate_extension_from_filename(file.filename)
    

    # Validate shipment has started
    from src.domain.enums.ship import ShipStatusEnum
    from src.domain.enums.container import ContainerStatusEnum
    from src.repositories.container_repository import ContainerRepository
    from src.models.models import Ship, Container
    
    try:
        ship = repo_ship_item.db.query(Ship).filter(Ship.id == ship_item.ship_id).first()
        if not ship:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Ship with ID {ship_item.ship_id} not found"
            )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Ship with ID {ship_item.ship_id} not found or access denied"
        )
    
    # Shipment must be in progress or completed
    if ship.status not in [
        ShipStatusEnum.ACCEPTED_BY_SHIPPER
    ]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Document upload is only allowed after shipment has started. Current ship status: {ship.status.value}. Required statuses: ready_for_pickup, in_transit, delivered, or completed"
        )

    
    # Validate container and document type rules
    if document_type == ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT and container_id:
        # For container-level interchange documents, validate container
        try:
            # Use direct database access to bypass repository tenant filtering
            container = repo_ship_item.db.query(Container).filter(Container.id == container_id).first()
            if not container:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Container with ID {container_id} not found"
                )
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Container with ID {container_id} not found or access denied"
            )
        
        # Verify container belongs to this ship item
        from src.models.models import ShipItemContainer
        from sqlalchemy import select
        stmt = select(ShipItemContainer).where(
            ShipItemContainer.ship_item_id == ship_item_id,
            ShipItemContainer.container_id == container_id
        )
        container_link = repo_ship_item.db.scalar(stmt)
        
        if not container_link:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Container {container_id} does not belong to ship item {ship_item_id}"
            )
        
        # Check if container is marked as returning
        if not container.is_returning:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Container is not returning"
            )

    elif container_id:
        # For other document types, still validate container belongs to ship item if container_id is provided
        try:
            # Use direct database access to bypass repository tenant filtering
            container = repo_ship_item.db.query(Container).filter(Container.id == container_id).first()
            if not container:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Container with ID {container_id} not found"
                )
        except Exception as e:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Container with ID {container_id} not found or access denied"
            )
        
        # Verify container belongs to this ship item
        from src.models.models import ShipItemContainer
        from sqlalchemy import select
        stmt = select(ShipItemContainer).where(
            ShipItemContainer.ship_item_id == ship_item_id,
            ShipItemContainer.container_id == container_id
        )
        container_link = repo_ship_item.db.scalar(stmt)
        
        if not container_link:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Container {container_id} does not belong to ship item {ship_item_id}"
            )
    
    # Delete existing documents before uploading new ones
    if container_id:
        # Container level upload - delete existing documents for this specific container
        existing_docs = [
            doc for doc in ship_item.ship_item_documents 
            if doc.container_id == container_id and doc.document_type == document_type and not doc.deleted
        ]
        for existing_doc in existing_docs:
            repo_document.soft_delete(existing_doc.id)
    else:
        # Ship level upload - delete ALL documents of this type (both ship level and container level)
        existing_docs = [
            doc for doc in ship_item.ship_item_documents 
            if doc.document_type == document_type and not doc.deleted
        ]
        for existing_doc in existing_docs:
            repo_document.soft_delete(existing_doc.id)
    
    # Create Document record
    document = {
        "document_type": document_type,
        "file_path": str(await DocumentService.save_on_aws(file=file)),
        "ship_id": ship_item.ship_id,
        "ship_item_id": ship_item_id,
        "file_ext": file_ext,
        "status":DocumentStatusEnum.APPROVED,
        "container_id": container_id
    }
    return repo_document.create(document)

@router.get(
    "/{ship_item_id}/documents/",
    response_model=List[ShipItemDocument_Response],
    dependencies=[Depends(transporter_only)],
    summary="List all metadata for a ship item"
)
async def list_ship_item_documents(
    ship_item_id: int,
    container_id: Optional[int] = Query(None, description="Filter by container ID"),
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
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
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_ship_item_repo),
):
    document = validate_document_belongs_to_ship_item(
        document_id, ship_item_id, repo_document, repo_ship_item
    )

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
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_ship_item_repo),
):
    document = validate_document_belongs_to_ship_item(
        document_id, ship_item_id, repo_document, repo_ship_item
    )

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
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_ship_item_repo),
):
    document = validate_document_belongs_to_ship_item(
        document_id, ship_item_id, repo_document, repo_ship_item
    )

    success = repo_document.soft_delete(document.id)
    if not success:
        raise HTTPException(status_code=404, detail="Document not found or already deleted")

    return None  # 204 No Content


@router.patch(
    "/{ship_item_id}/complete",
    dependencies=[Depends(shipper_only)],
    status_code=status.HTTP_201_CREATED,
    summary="Make ship item complete"
)
async def complete_ship_item(
    ship_item_id: int,
    repo_ship_item_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_ship_item_repo),
    repo_container: ContainerRepository = Depends(get_container_repo),
    repo_ship: ShipRepository = Depends(get_ship_repo),
):
    
    ship_item: ShipItem = repo_ship_item.get(id=ship_item_id)
    containers: List[Container] = repo_container.get_containers_for_ship_item(ship_item_id=ship_item_id)
    
    if ship_item.status != ShipItemStatusEnum.STARTED:
        raise HTTPException(f"Invalid status")

    for container in containers:
        if container.is_returning:    
            if not repo_ship_item_document.exists_ship_item_document(
                container_id=container.id,
                ship_item_id=ship_item_id,
                status=DocumentStatusEnum.APPROVED,
                document_type=ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT
            ): raise HTTPException(f"Document type {ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT} not fulfiled")
    
    if not repo_ship_item_document.exists_ship_item_document(
        ship_item_id=ship_item_id,
        status=DocumentStatusEnum.APPROVED,
        document_type=ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY
        ): raise HTTPException(f"Document type {ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY} not fulfiled")

    
    if not repo_ship_item_document.exists_ship_item_document(
        ship_item_id=ship_item_id,
        status=DocumentStatusEnum.APPROVED,
        document_type=ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY_OF_DOCUMENT
        ): raise HTTPException(f"Document type {ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY_OF_DOCUMENT} not fulfiled")


    repo_ship_item.update(id=ship_item_id, obj_in={"status": ShipItemStatusEnum.DELIVERED})
    if repo_ship.are_all_ship_items_in_status(ship_id=ship_item.ship_id, expected_status=ShipItemStatusEnum.DELIVERED):
        repo_ship.update(id=ship_item.ship_id, obj_in={"status": ShipStatusEnum.COMPLETED})

    return None
