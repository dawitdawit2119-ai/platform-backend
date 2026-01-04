from pydantic import BaseModel, Field, EmailStr
from typing import List, Optional
from datetime import datetime
from src.domain.enums.location import LocationEnum
from src.domain.enums.ship import ShipStatusEnum
from src.api.schemas.generic import PaginatedResponse

# JSONB restricted schema for facilities
class FacilityDetails(BaseModel):
    country: str
    region: str
    name: str
    address: str
    contact_name: str
    contact_phone_number: str
    contact_email: Optional[EmailStr] = None

# JSONB restricted schema for shipment details
class ShipmentDetails(BaseModel):
    bill_of_lading_number: str = Field(..., max_length=100)
    pickup_number: Optional[str] = Field(None, max_length=10)
    delivery_number: Optional[str] = Field(None, max_length=10)

# Create schema
class ShipCreate(BaseModel):
    shipper_id: Optional[int] = None  # not required from client
    origin: LocationEnum
    destination: LocationEnum
    pickup_date: datetime
    delivery_date: datetime
    pickup_facility: FacilityDetails
    delivery_facility: FacilityDetails
    shipment_details: ShipmentDetails
    status: Optional[ShipStatusEnum]

# Update schema
class ShipUpdate(BaseModel):
    origin: Optional[LocationEnum] = None
    destination: Optional[LocationEnum] = None
    pickup_date: Optional[datetime] = None
    delivery_date: Optional[datetime] = None
    pickup_facility: Optional[FacilityDetails] = None
    delivery_facility: Optional[FacilityDetails] = None
    shipment_details: Optional[ShipmentDetails] = None
    status: Optional[ShipStatusEnum] = None

# Response schema
class ShipResponse(BaseModel):
    id: int
    shipper_id: int
    origin: LocationEnum
    destination: LocationEnum
    pickup_date: datetime
    delivery_date: datetime
    pickup_facility: FacilityDetails
    delivery_facility: FacilityDetails
    shipment_details: ShipmentDetails
    status: ShipStatusEnum

    model_config = {
        "from_attributes": True
    }

# Paginated response
class ShipPaginatedResponse(PaginatedResponse):
    items: List[ShipResponse]

class AssignContainersRequest(BaseModel):
    container_ids: List[int] = Field(..., min_items=1, description="IDs of containers to assign to the ship")


class TransporterSuggestion(BaseModel):
    id: int
    name: str
    phone: str
    email: str
    containers_covered: int

class TransporterSuggestionResponse(PaginatedResponse):
    items: List[TransporterSuggestion]
