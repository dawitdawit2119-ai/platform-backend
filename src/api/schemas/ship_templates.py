"""Schemas for shipment templates (repeat bookings on regular routes)."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.api.schemas.container import ContainerDetails, ContainerResponse, ReturnLocationInfo
from src.api.schemas.generic import PaginatedResponse
from src.api.schemas.ship import FacilityDetails, ShipmentDetails, ShipResponse
from src.domain.enums.container import ContainerSizeEnum, ContainerTypeEnum, ContainerWeightUnitEnum
from src.domain.enums.location import LocationEnum
from src.domain.enums.truck import TruckTypeEnum

MAX_SPECS = 30
MAX_QUANTITY_PER_SPEC = 30


class TemplateContainerSpec(BaseModel):
    """One container line of a template; `quantity` containers are created from it."""
    container_size: ContainerSizeEnum
    container_type: ContainerTypeEnum
    gross_weight: float = Field(..., gt=0)
    gross_weight_unit: ContainerWeightUnitEnum = ContainerWeightUnitEnum.KG
    tare_weight: Optional[float] = Field(None, gt=0)
    is_returning: bool = False
    recommended_truck_type: Optional[TruckTypeEnum] = None
    container_details: Optional[ContainerDetails] = None
    return_location_info: Optional[ReturnLocationInfo] = None
    sequencing_priority: Optional[int] = Field(None, ge=1, le=10)
    quantity: int = Field(1, ge=1, le=MAX_QUANTITY_PER_SPEC)

    @model_validator(mode="after")
    def validate_weights(self):
        if self.tare_weight is not None and self.tare_weight >= self.gross_weight:
            raise ValueError("tare_weight must be less than gross_weight")
        return self


class TemplateShipmentDetails(BaseModel):
    """Like ShipmentDetails, but every field is optional (the BL number usually changes per shipment)."""
    bill_of_lading_number: Optional[str] = Field(None, max_length=100)
    pickup_number: Optional[str] = Field(None, max_length=10)
    delivery_number: Optional[str] = Field(None, max_length=10)


class ShipTemplateCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    origin: LocationEnum
    destination: LocationEnum
    pickup_facility: Optional[FacilityDetails] = None
    delivery_facility: Optional[FacilityDetails] = None
    shipment_details: Optional[TemplateShipmentDetails] = None
    container_specs: List[TemplateContainerSpec] = Field(default_factory=list, max_length=MAX_SPECS)
    default_clearing_agent_id: Optional[int] = None
    default_insurance_product_id: Optional[int] = None
    notes: Optional[str] = Field(None, max_length=1000)

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name cannot be empty")
        return v


class ShipTemplateUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    origin: Optional[LocationEnum] = None
    destination: Optional[LocationEnum] = None
    pickup_facility: Optional[FacilityDetails] = None
    delivery_facility: Optional[FacilityDetails] = None
    shipment_details: Optional[TemplateShipmentDetails] = None
    container_specs: Optional[List[TemplateContainerSpec]] = Field(None, max_length=MAX_SPECS)
    default_clearing_agent_id: Optional[int] = None
    default_insurance_product_id: Optional[int] = None
    notes: Optional[str] = Field(None, max_length=1000)

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("name cannot be empty")
        return v


class ShipTemplateFromShipRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    notes: Optional[str] = Field(None, max_length=1000)
    include_containers: bool = True
    # The bill of lading number is never copied; this keeps pickup / delivery numbers
    include_shipment_details: bool = False

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name cannot be empty")
        return v


class CreateShipFromTemplateRequest(BaseModel):
    pickup_date: datetime
    delivery_date: datetime
    # One list per template container spec (same order); each list has up to `quantity` numbers.
    # Missing numbers get a placeholder the shipper replaces later with PATCH /container/{id}.
    container_numbers: Optional[List[List[str]]] = None
    # Overrides the template's shipment details (e.g. the new bill of lading number)
    shipment_details: Optional[ShipmentDetails] = None
    include_containers: bool = True
    assign_clearing_agent: bool = True
    # With the template's default insurance product: opt in to insurance for this declared value
    insurance_declared_value: Optional[Decimal] = Field(None, gt=0, max_digits=14, decimal_places=2)

    @model_validator(mode="after")
    def check_dates(self):
        if self.delivery_date < self.pickup_date:
            raise ValueError("delivery_date must be on or after pickup_date")
        return self

    @field_validator("container_numbers")
    @classmethod
    def strip_numbers(cls, v: Optional[List[List[str]]]) -> Optional[List[List[str]]]:
        if v is None:
            return v
        out: List[List[str]] = []
        for group in v:
            cleaned = []
            for n in group:
                n = (n or "").strip()
                if not n:
                    raise ValueError("container numbers cannot be empty")
                if len(n) > 100:
                    raise ValueError("container number is too long (max 100)")
                cleaned.append(n)
            out.append(cleaned)
        return out


class ShipTemplateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organization_id: int
    name: str
    origin: LocationEnum
    destination: LocationEnum
    pickup_facility: Optional[dict] = None
    delivery_facility: Optional[dict] = None
    shipment_details: Optional[dict] = None
    container_specs: List[dict] = Field(default_factory=list)
    default_clearing_agent_id: Optional[int] = None
    default_insurance_product_id: Optional[int] = None
    notes: Optional[str] = None
    last_used_at: Optional[datetime] = None
    use_count: int = 0
    source_ship_id: Optional[int] = None
    created_by_user_id: Optional[int] = None
    created_at: datetime
    updated_at: datetime


class ShipTemplatePaginatedResponse(PaginatedResponse):
    items: List[ShipTemplateResponse]


class CreateShipFromTemplateResult(BaseModel):
    ship: ShipResponse
    containers: List[ContainerResponse] = Field(default_factory=list)
    placeholder_container_ids: List[int] = Field(default_factory=list)
    clearing_agent_id: Optional[int] = None
    ship_insurance_id: Optional[int] = None
    next_steps: List[str] = Field(default_factory=list)
