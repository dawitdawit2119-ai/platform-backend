from decimal import Decimal
from pydantic import BaseModel, Field
from datetime import datetime
from typing import List, Optional, Dict
from src.api.schemas.container import ContainerResponse
from src.api.schemas.generic import PaginatedResponse
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum
from src.domain.enums.document import DocumentStatusEnum

class ShipItemDocumentResponse(BaseModel):
    id: int
    ship_item_id: int
    ship_id: int
    document_type: ShipItemDocumentTypeEnum
    file_path: str
    file_ext: str
    status: DocumentStatusEnum
    expired_at: Optional[datetime] = None
    rejection_reason: Optional[str] = None

    model_config = {
        "from_attributes": True
    }



class ShipItemCreate(BaseModel):
    ship_id: int
    transporter_id: int
    container_ids:List[int]
    computed_price: Decimal = Field(..., ge=0)



class ShipItemUpdate(BaseModel):
    transporter_id: Optional[int] = None
    container_ids: Optional[List[int]] = None
    computed_price: Optional[Decimal] = Field(None, ge=0)


class ShipItemResponse(BaseModel):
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

    model_config = {
        "from_attributes": True
    }

class ShipItemPaginatedResponse(PaginatedResponse):
    items: List[ShipItemResponse]


class ShipItemAssignTruckResponse(BaseModel):
    status: bool
    message: str


class TransporterShipItem(BaseModel):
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

    model_config = {
        "from_attributes": True
    }


class TransporterGroupedResponse(BaseModel):
    transporter_id: int
    ship_items: List[TransporterShipItem] = []
    total_price: Decimal
    total_containers: int
    currency: str


class PricedShipItemsAggregatedResponse(PaginatedResponse):
    items: List[TransporterGroupedResponse]
