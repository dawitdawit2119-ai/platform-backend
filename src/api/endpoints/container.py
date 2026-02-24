from fastapi import APIRouter, Depends, Query, status
from typing import Optional
from src.repositories.dependencies import get_tenant_aware_repository,get_user_aware_repository
from src.repositories.container_repository import ContainerRepository
from src.core.security.dependencies import shipper_only,cs_only
from src.core.exceptions import CustomHTTPException
from src.api.schemas.container import (
    ContainerCreate, ContainerUpdate, ContainerResponse, ContainerPaginatedResponse
)
from src.api.schemas.generic import GenericCUDResponse
from src.domain.enums.container import ContainerStatusEnum, ContainerSizeEnum
from src.domain.enums.truck import TruckTypeEnum, TruckAxleTypeEnum

router = APIRouter()
get_container_repo = get_tenant_aware_repository(ContainerRepository)
get_user_aware_container_repo = get_user_aware_repository(ContainerRepository)


# restricted statuses
RESTRICTED_STATUSES = [
    ContainerStatusEnum.ALLOCATED,
    ContainerStatusEnum.READY_FOR_PICKUP,
    ContainerStatusEnum.IN_TRANSIT,
    ContainerStatusEnum.DELIVERED,
    ContainerStatusEnum.COMPLETED,
    ContainerStatusEnum.PRICED,
]


@router.get("/",dependencies=[Depends(shipper_only)], response_model=ContainerPaginatedResponse)
def list_containers(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),

    container_number: Optional[str] = None,
    status: Optional[ContainerStatusEnum] = None,
    container_size: Optional[ContainerSizeEnum] = None,
    truck_type: Optional[TruckTypeEnum] = None,
    axle_type: Optional[TruckAxleTypeEnum] = None,
    ship_id:Optional[int] = None,

    repo: ContainerRepository = Depends(get_container_repo),
):
    filters = {
        "container_number": container_number,
        "status": status.value if status else None,
        "container_size": container_size.value if container_size else None,
        "recommended_truck_type": truck_type.value if truck_type else None,
        "recommended_axle_type": axle_type.value if axle_type else None,
        "ship_id": ship_id,

    }

    items, total, page, per_page, pages = repo.paginated_list(page=page, per_page=per_page, filters=filters)

    return ContainerPaginatedResponse(
        status=True,
        message="Containers fetched successfully",
        items=items,
        total=total,
        page=page,
        pages=pages,
        per_page=per_page
    )

@router.get("/cs",dependencies=[Depends(cs_only)], response_model=ContainerPaginatedResponse)
def list_containers_for_cs(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),

    container_number: Optional[str] = None,
    status: Optional[ContainerStatusEnum] = None,
    container_size: Optional[ContainerSizeEnum] = None,
    truck_type: Optional[TruckTypeEnum] = None,
    axle_type: Optional[TruckAxleTypeEnum] = None,
    ship_id:Optional[int] = None,

    repo: ContainerRepository = Depends(get_user_aware_container_repo),
):
    filters = {
        "container_number": container_number,
        "status": status.value if status else None,
        "container_size": container_size.value if container_size else None,
        "recommended_truck_type": truck_type.value if truck_type else None,
        "recommended_axle_type": axle_type.value if axle_type else None,
        "ship_id": ship_id,

    }

    items, total, page, per_page, pages = repo.paginated_list(page=page, per_page=per_page, filters=filters)

    return ContainerPaginatedResponse(
        status=True,
        message="Containers fetched successfully",
        items=items,
        total=total,
        page=page,
        pages=pages,
        per_page=per_page
    )



@router.post("/",dependencies=[Depends(shipper_only)], status_code=status.HTTP_201_CREATED)
def create_container(payload: ContainerCreate, repo: ContainerRepository = Depends(get_container_repo)):
    data = payload.model_dump()
    if data.get("ship_id") is not None:
        if repo.is_container_number_duplicate_in_ship(
            ship_id=data["ship_id"],
            container_number=data["container_number"]
        ):
            raise CustomHTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Container number '{data['container_number']}' already exists in this ship",
                code="DUPLICATE_CONTAINER_NUMBER_IN_SHIP"
            )

    container = repo.create(data)
    return GenericCUDResponse(
        status=True,
        success_message="Container created successfully",
        result=ContainerResponse.model_validate(container)
    )

@router.get("/{id}",dependencies=[Depends(shipper_only)],response_model=ContainerResponse)
def get_container(
    id: int,
    repo: ContainerRepository = Depends(get_container_repo)
    ):
    container = repo.get(id)
    return ContainerResponse.model_validate(container).model_dump()


@router.patch("/{id}",dependencies=[Depends(shipper_only)], response_model=GenericCUDResponse)
def update_container(id: int, req: ContainerUpdate, repo: ContainerRepository = Depends(get_container_repo)):
    container = repo.get(id)
    if container.status in RESTRICTED_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot update container with status {container.status.value}",
            code="CONTAINER_RESTRICTED_STATUS"
        )


    update_data = req.model_dump(exclude_unset=True)
    #Only validate if container_number is being changed and container belongs to a ship
    if "container_number" in update_data and container.ship_id is not None:
        if repo.is_container_number_duplicate_in_ship(
            ship_id=container.ship_id,
            container_number=update_data["container_number"],
            exclude_container_id=container.id
        ):
            raise CustomHTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Container number '{update_data['container_number']}' already exists in this ship",
                code="DUPLICATE_CONTAINER_NUMBER_IN_SHIP"
            )
    updated = repo.update(id, update_data)
    return GenericCUDResponse(
        status=True,
        success_message="Container updated successfully",
        result=ContainerResponse.model_validate(updated)
    )


@router.delete("/{id}", dependencies=[Depends(shipper_only)], status_code=status.HTTP_204_NO_CONTENT)
def delete_container(id: int, repo: ContainerRepository = Depends(get_container_repo)):
    container = repo.get(id)
    if container.status in RESTRICTED_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Cannot delete container with status {container.status.value}",
            code="CONTAINER_RESTRICTED_STATUS"
        )

    repo.soft_delete(id)
    return

