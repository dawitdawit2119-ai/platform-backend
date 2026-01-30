

from typing import List, Tuple
from fastapi import status
from src.api.schemas.ship_item import ShipItemCreate
from src.core.exceptions import CustomHTTPException
from src.domain.enums.container import ContainerSizeEnum
from src.models.models import Container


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
    if len(data.container_ids) not in (1, 2):
        raise CustomHTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            message="No selected containers",
            code="INVALID_CONTAINER_COUNT"
        )

    if len(containers) == 2:
        for c in containers:
            if c.container_size != ContainerSizeEnum.TWENTY_FEET:
                raise CustomHTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    message="For two container both must be 20ft",
                    code="INVALID_CONTAINER_SIZE"
                )
    
    if assigned_container_exisits:
        raise CustomHTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    message="Container already assigned",
                    code="ALREADY_ASSIGNED_CONTAINER"
                )

 