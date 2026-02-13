from datetime import datetime
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field
from typing import List, Optional, Dict

from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator

from src.api.schemas.container import ContainerResponse
from src.api.schemas.generic import PaginatedResponse
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum, ShipItemStatusEnum
from src.domain.enums.document import DocumentStatusEnum

# Ship Item Document


class ShipItemDocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ship_item_id: int
    ship_id: int
    document_type: ShipItemDocumentTypeEnum
    file_path: str
    file_ext: str
    status: DocumentStatusEnum
    expired_at: Optional[datetime] = None
    rejection_reason: Optional[str] = None


# Create


class ShipItemCreate(BaseModel):
    ship_id: int = Field(..., gt=0)
    transporter_id: int = Field(..., gt=0)

    container_ids: List[int] = Field(..., min_length=1)

    computed_price: Decimal = Field(..., ge=0)

    @field_validator("container_ids")
    @classmethod
    def validate_container_ids(cls, v: List[int]) -> List[int]:
        if any(cid <= 0 for cid in v):
            raise ValueError("container_ids must contain only positive integers")
        return v

# Update

class ShipItemUpdate(BaseModel):
    transporter_id: Optional[int] = Field(None, gt=0)
    container_ids: Optional[List[int]] = None
    computed_price: Optional[Decimal] = Field(None, ge=0)

    # @field_validator("container_ids")
    # @classmethod
    # def validate_container_ids(cls, v: Optional[List[int]]) -> Optional[List[int]]:
    #     if v is not None:
    #         if not v:
    #             raise ValueError("container_ids cannot be empty")
    #         if any(cid <= 0 for cid in v):
    #             raise ValueError("container_ids must contain only positive integers")
    #     return v

    @field_validator("computed_price")
    @classmethod
    def validate_computed_price(cls, v, info):
        container_ids = info.data.get("container_ids")
        if container_ids and v is None:
            raise ValueError("Price is required")
        return v
    

# Response

class ShipItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ship_id: int
    truck_id: Optional[int] = None
    driver_id: Optional[int] = None
    transporter_id: int
    transporter_name: Optional[str] = None
    containers: List[ContainerResponse] = []

    computed_price: Decimal
    currency: str

    deleted: bool
    created_at: datetime
    updated_at: datetime
    # Ship-level information (same for all items in this ship)
    origin: Optional[str] = None
    destination: Optional[str] = None
    pickup_date: Optional[datetime] = None
    delivery_date: Optional[datetime] = None
    status: Optional[ShipItemStatusEnum] = None,



class ShipItemPaginatedResponse(PaginatedResponse):
    items: List[ShipItemResponse]

# Assign Truck Response

class ShipItemAssignTruckResponse(BaseModel):
    status: bool
    message: str


class TransporterShipItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ship_id: int
    truck_id: Optional[int] = None
    driver_id: Optional[int] = None
    transporter_id: int
    containers: List[ContainerResponse] = []
    computed_price: Decimal
    currency: str
    deleted: bool
    created_at: datetime
    updated_at: datetime



class TransporterGroupedResponse(BaseModel):
    transporter_id: int
    ship_items: List[TransporterShipItem] = []
    total_price: Decimal
    total_containers: int
    currency: str
    # Ship-level information (same for all items in this group)
    pickup_date: Optional[datetime] = None
    delivery_date: Optional[datetime] = None


class PricedShipItemsAggregatedResponse(PaginatedResponse):
    items: List[TransporterGroupedResponse]
