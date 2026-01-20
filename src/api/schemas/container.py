from pydantic import BaseModel, ConfigDict, Field
from typing import List, Optional
from src.domain.enums.container import (
    ContainerSizeEnum,
    ContainerTypeEnum,
    ContainerWeightUnitEnum,
    ContainerStatusEnum
)
from src.domain.enums.truck import TruckTypeEnum, TruckAxleTypeEnum
from src.api.schemas.generic import PaginatedResponse


# --- JSON restriction schemas ---
class ContainerDetails(BaseModel):
    commodity: List[str] = Field(..., min_length=1)
    instruction: str = Field(..., min_length=1, max_length=1000)


class ReturnLocationInfo(BaseModel):
    country: str
    city: str
    port: str
    address: str


# --- Main schemas ---
class ContainerCreate(BaseModel):
    container_number: str = Field(..., max_length=100)
    container_size: ContainerSizeEnum
    container_type: ContainerTypeEnum
    gross_weight: float = Field(..., ge=0)
    gross_weight_unit: ContainerWeightUnitEnum
    tare_weight: Optional[float] = Field(None, ge=0)

    container_details: Optional[ContainerDetails] = None
    return_location_info: Optional[ReturnLocationInfo] = None

    sequencing_priority: Optional[int] = Field(None, ge=1, le=10)
    recommended_truck_type: Optional[TruckTypeEnum] = None
    is_returning: bool


class ContainerUpdate(BaseModel):
    container_number: Optional[str] = Field(None, max_length=100)
    container_size: Optional[ContainerSizeEnum] = None
    container_type: Optional[ContainerTypeEnum] = None
    gross_weight: Optional[float] = Field(None, ge=0)
    gross_weight_unit: Optional[ContainerWeightUnitEnum] = None
    tare_weight: Optional[float] = Field(None, ge=0)

    container_details: Optional[ContainerDetails] = None
    return_location_info: Optional[ReturnLocationInfo] = None

    sequencing_priority: Optional[int] = Field(None, ge=1, le=10)
    recommended_truck_type: Optional[TruckTypeEnum] = None
    is_returning: Optional[bool] = None


class ContainerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    container_number: str
    container_size: ContainerSizeEnum
    container_type: ContainerTypeEnum
    gross_weight: float
    gross_weight_unit: ContainerWeightUnitEnum
    tare_weight: Optional[float] = None

    container_details: Optional[ContainerDetails] = None
    return_location_info: Optional[ReturnLocationInfo] = None

    sequencing_priority: Optional[int] = None
    recommended_truck_type: Optional[TruckTypeEnum] = None
    recommended_axle_type: Optional[TruckAxleTypeEnum] = None
    is_returning: bool
    status: ContainerStatusEnum
    ship_id:Optional[int] = None


class ContainerPaginatedResponse(PaginatedResponse):
    items: List[ContainerResponse]
