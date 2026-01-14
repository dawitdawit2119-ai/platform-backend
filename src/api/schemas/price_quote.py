from datetime import datetime
from typing import List, Optional

from pydantic import (
    BaseModel,
    Field,
    ConfigDict,
    field_validator,
    model_validator,
)

from src.domain.enums.truck import TruckTypeEnum, TruckAxleTypeEnum
from src.domain.enums.container import ContainerSizeEnum
from src.domain.enums.price_quote import PriceQuoteStatusEnum
from src.domain.enums.location import LocationEnum
from src.api.schemas.generic import PaginatedResponse

# Create

class PriceQuoteCreate(BaseModel):
    origin: LocationEnum
    destination: LocationEnum

    gross_weight_min: int = Field(..., gt=0)
    gross_weight_max: int = Field(..., gt=0)

    truck_type: TruckTypeEnum
    container_size: ContainerSizeEnum
    axle_type: Optional[TruckAxleTypeEnum] = None

    amount: float = Field(..., gt=0)
    currency: Optional[str] = Field(None, min_length=3, max_length=3)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            if not v.strip():
                raise ValueError("currency cannot be empty")
            return v.upper()
        return v

    @model_validator(mode="after")
    def validate_business_rules(self):
        if self.origin == self.destination:
            raise ValueError("origin and destination cannot be the same")

        if self.gross_weight_min >= self.gross_weight_max:
            raise ValueError(
                "gross_weight_max must be greater than gross_weight_min"
            )

        return self

# Update

class PriceQuoteUpdate(BaseModel):
    origin: Optional[LocationEnum] = None
    destination: Optional[LocationEnum] = None

    gross_weight_min: Optional[int] = Field(None, gt=0)
    gross_weight_max: Optional[int] = Field(None, gt=0)

    truck_type: Optional[TruckTypeEnum] = None
    container_size: Optional[ContainerSizeEnum] = None
    axle_type: Optional[TruckAxleTypeEnum] = None

    amount: Optional[float] = Field(None, gt=0)
    currency: Optional[str] = Field(None, min_length=3, max_length=3)

    status: Optional[PriceQuoteStatusEnum] = None

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            if not v.strip():
                raise ValueError("currency cannot be empty")
            return v.upper()
        return v

    @model_validator(mode="after")
    def validate_partial_business_rules(self):
        if (
            self.gross_weight_min is not None
            and self.gross_weight_max is not None
            and self.gross_weight_min >= self.gross_weight_max
        ):
            raise ValueError(
                "gross_weight_max must be greater than gross_weight_min"
            )

        if (
            self.origin is not None
            and self.destination is not None
            and self.origin == self.destination
        ):
            raise ValueError("origin and destination cannot be the same")

        return self



# Response


class PriceQuoteResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    origin: LocationEnum
    destination: LocationEnum

    gross_weight_min: int
    gross_weight_max: int

    truck_type: TruckTypeEnum
    container_size: ContainerSizeEnum
    axle_type: Optional[TruckAxleTypeEnum] = None

    amount: float
    currency: str

    valid_from: Optional[datetime] = None
    valid_to: Optional[datetime] = None

    status: PriceQuoteStatusEnum
    organization_id: int

class PriceQuotePaginatedResponse(PaginatedResponse):
    items: List[PriceQuoteResponse]
