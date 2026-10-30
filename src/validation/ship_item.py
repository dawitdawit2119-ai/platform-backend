

from typing import List, Optional, Tuple
from fastapi import status
from src.api.schemas.ship_item import ShipItemCreate, ShipItemUpdate
from src.core.exceptions import CustomHTTPException
from src.domain.enums.container import ContainerSizeEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.models.models import Container, ShipItem


def validate_create(
    data: ShipItemCreate,
    containers: List[Container],
    assigned_container_exisits: bool
):
    """
    Validates the containers for a ShipItem and computes any extra price (e.g. returning fee).
    
    Rules enforced:
    - Must provide 1 or 2 container IDs (configurable via require_at_least_one)
    - If exactly 2 containers → both must be 20ft
    - All provided container IDs must exist
    - Returns list of Container objects + extra price to add
    
    Returns:
        (containers: List[Container], extra_price: float)
    
    Raises:
        CustomHTTPException on validation failure
    """
    
    validate_container_selection(container_ids=data.container_ids, containers=containers)
    
    if assigned_container_exisits:
        raise CustomHTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    message="Container already assigned",
                    code="ALREADY_ASSIGNED_CONTAINER"
                )

 

RESTRICTED_STATUSES = [
  ShipItemStatusEnum.ACCEPTED_BY_SHIPPER,
  ShipItemStatusEnum.REJECTED_BY_SHIPPER,
  ShipItemStatusEnum.STARTED,
  ShipItemStatusEnum.PICKED_UP,
  ShipItemStatusEnum.DELIVERED,
]

def validate_update(data: ShipItemUpdate, ship_item: ShipItem, containers: List[Container],
                    assigned_container_exisits: bool):
    if ship_item.status in RESTRICTED_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot update ship_item with status {ship_item.status.value}",
            code="SHIP_ITEM_RESTRICTED_STATUS",
        )
    
    # container_ids = [ container.id for container in ship_item.containers].append(data.container_ids)
    if data.container_ids is not None and len(data.container_ids) > 0:
        validate_container_selection(container_ids=data.container_ids, containers=containers)
    
    if assigned_container_exisits:
        raise CustomHTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    message="Container already assigned",
                    code="ALREADY_ASSIGNED_CONTAINER"
                )

    # if data.container_ids is not None or len(data.container_ids) > 0:




"""Validator"""


def validate_container_selection(container_ids: Optional[List[int]] = [], containers: List[Container] = []) -> None:
    """
    Validates container selection rules:
    - Must select 1 or 2 containers
    - If 2 containers are selected, both must be 20ft
    """

    container_count = len(container_ids)

    if container_count < 1:
        raise CustomHTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            message="Please select one or two containers",
            code="INVALID_CONTAINER_COUNT",
        )
    if container_count > 2:
        raise CustomHTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            message="Container selection exceeds the allowed limit",
            code="INVALID_CONTAINER_COUNT",
        )

    if container_count == 2:
        invalid_container = next(
            (c for c in containers if c.container_size != ContainerSizeEnum.TWENTY_FEET),
            None
        )
        if invalid_container:
            raise CustomHTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                message="For two containers, both must be 20ft",
                code="INVALID_CONTAINER_SIZE",
            )
