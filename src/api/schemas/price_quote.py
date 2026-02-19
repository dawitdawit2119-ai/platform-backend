from decimal import Decimal
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from typing import List, Optional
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
from src.domain.enums.container import ContainerSizeEnum, ContainerWeightUnitEnum
from src.domain.enums.price_quote import PriceQuoteStatusEnum
from src.domain.enums.location import LocationEnum
from src.api.schemas.generic import PaginatedResponse

# Create

class PriceQuoteCreate(BaseModel):
    origin: LocationEnum
    destination: LocationEnum
    gross_weight_min: int
    gross_weight_max: int
    gross_weight_unit: ContainerWeightUnitEnum
    truck_type: TruckTypeEnum
    container_size: ContainerSizeEnum
    axle_type: Optional[TruckAxleTypeEnum] = None
    amount: Decimal
    currency: Optional[str] = Field(None, max_length= 3)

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
    amount: Optional[Decimal] = None
    currency: Optional[str] = Field(None, max_length=3)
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
    gross_weight_unit: Optional[ContainerWeightUnitEnum] = None
    truck_type: TruckTypeEnum
    container_size: ContainerSizeEnum
    axle_type: Optional[TruckAxleTypeEnum] = None
    amount: Decimal
    currency: str
    valid_from: Optional[datetime] = None
    valid_to: Optional[datetime] = None
    status: PriceQuoteStatusEnum
    organization_id: int


class PriceQuotePaginatedResponse(PaginatedResponse):
    items: List[PriceQuoteResponse]



class OrganizationPriceQoute(BaseModel):
    id: int
    type: str
    name: str
    email: EmailStr
    phone: str
    amount: Decimal
    # ── New fields for proximity + availability ──
    available_trucks: Optional[int] = None
    nearest_distance: Optional[float] = None


# class PriceQuoteSchema(BaseModel):
#     id: int
#     origin: LocationEnum
#     destination: LocationEnum
#     gross_weight_min: int
#     gross_weight_max: int
#     truck_type: TruckTypeEnum
#     container_size: ContainerSizeEnum
#     axle_type: Optional[TruckAxleTypeEnum] = None
#     amount: Decimal
#     currency: str
#     valid_from: Optional[datetime] = None
#     valid_to: Optional[datetime] = None
#     status: PriceQuoteStatusEnum

class OrganizationPriceQuotesSchema(BaseModel):
    organization: OrganizationPriceQoute
    price_quotes: List[PriceQuoteResponse]


# class PriceQuoteGroupedResponseSchema(BaseModel):
#     __root__: List[OrganizationPriceQuotesSchema]