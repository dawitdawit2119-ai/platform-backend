from typing import List, Optional

from pydantic import (
    BaseModel,
    Field,
    ConfigDict,
    field_validator,
    model_validator,
    field_serializer
)

from src.domain.enums.container import (
    ContainerSizeEnum,
    ContainerTypeEnum,
    ContainerWeightUnitEnum,
    ContainerStatusEnum
)
from src.domain.enums.truck import TruckTypeEnum, TruckAxleTypeEnum
from src.domain.enums.country import CountryEnum

from src.api.schemas.generic import PaginatedResponse

# JSONB Restricted Schemas

class ContainerDetails(BaseModel):
    commodity: List[str] = Field(..., min_length=1)
    instruction: str = Field(..., min_length=1, max_length=1000)

    @field_validator("commodity")
    @classmethod
    def validate_commodity(cls, v: List[str]) -> List[str]:
        if any(not item.strip() for item in v):
            raise ValueError("commodity list cannot contain empty values")
        return v

    @field_validator("instruction")
    @classmethod
    def instruction_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("instruction cannot be empty")
        return v


class ReturnLocationInfo(BaseModel):
    country: CountryEnum
    city: str = Field(..., min_length=2, max_length=100)
    port: Optional[str] = Field(None, min_length=2, max_length=100)
    address: str = Field(..., min_length=5, max_length=500)

    @field_validator("city", "address", "port")
    @classmethod
    def not_blank(cls, v):
        if v is not None and not v.strip():
            raise ValueError("Field cannot be empty")
        return v

    @model_validator(mode="after")
    def validate_port_by_country(self):
        if self.country == CountryEnum.DJIBOUTI and not self.port:
            raise ValueError("port is required when country is Djibouti")
        return self

    @field_serializer("country")
    def serialize_country(self, v: CountryEnum):
        return v.value

# Create

class ContainerCreate(BaseModel):
    container_number: str = Field(..., min_length=1, max_length=100)
    container_size: ContainerSizeEnum
    container_type: ContainerTypeEnum
    gross_weight: float = Field(..., gt=0)
    gross_weight_unit: ContainerWeightUnitEnum
    tare_weight: Optional[float] = Field(None, gt=0)

    container_details: Optional[ContainerDetails] = None
    return_location_info: Optional[ReturnLocationInfo] = None

    sequencing_priority: Optional[int] = Field(None, ge=1, le=10)
    recommended_truck_type: Optional[TruckTypeEnum] = None
    is_returning: bool
    ship_id: Optional[int] = None

    @field_validator("container_number")
    @classmethod
    def container_number_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("container_number cannot be empty")
        return v

    @model_validator(mode="after")
    def validate_weights(self):
        if self.tare_weight is not None and self.tare_weight >= self.gross_weight:
            raise ValueError("tare_weight must be less than gross_weight")
        return self

# Update

class ContainerUpdate(BaseModel):
    container_number: Optional[str] = Field(None, min_length=1, max_length=100)
    container_size: Optional[ContainerSizeEnum] = None
    container_type: Optional[ContainerTypeEnum] = None

    gross_weight: Optional[float] = Field(None, gt=0)
    gross_weight_unit: Optional[ContainerWeightUnitEnum] = None
    tare_weight: Optional[float] = Field(None, gt=0)

    container_details: Optional[ContainerDetails] = None
    return_location_info: Optional[ReturnLocationInfo] = None

    sequencing_priority: Optional[int] = Field(None, ge=1, le=10)
    recommended_truck_type: Optional[TruckTypeEnum] = None
    is_returning: Optional[bool] = None

    @field_validator("container_number")
    @classmethod
    def optional_container_number_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("container_number cannot be empty")
        return v

    @model_validator(mode="after")
    def validate_partial_weights(self):
        if (
            self.gross_weight is not None
            and self.tare_weight is not None
            and self.tare_weight >= self.gross_weight
        ):
            raise ValueError("tare_weight must be less than gross_weight")
        return self

# Response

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
    ship_id: Optional[int] = None


class ContainerPaginatedResponse(PaginatedResponse):
    items: List[ContainerResponse]
