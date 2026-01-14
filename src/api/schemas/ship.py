from pydantic import BaseModel, ConfigDict, Field, EmailStr
from typing import List, Optional
from datetime import datetime, date

from src.domain.enums.container import (
    ContainerSizeEnum,
    ContainerStatusEnum,
    ContainerTypeEnum,
    ContainerWeightUnitEnum,
)
from src.domain.enums.driver import DriverStatusEnum
from src.domain.enums.location import LocationEnum
from src.domain.enums.ship import ShipStatusEnum
from src.api.schemas.generic import PaginatedResponse
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.truck import TruckAxleTypeEnum, TruckStatusEnum, TruckTypeEnum

# Facility

class FacilityDetails(BaseModel):
    country: str
    region: str
    name: str
    address: str
    contact_name: str
    contact_phone_number: str
    contact_email: Optional[EmailStr] = None


class FacilityDetailsResponse(BaseModel):
    country: Optional[str]
    region: Optional[str]
    name: Optional[str]
    address: Optional[str]
    contact_name: Optional[str]
    contact_phone_number: Optional[str]
    contact_email: Optional[EmailStr] = None

# Shipment Details

class ShipmentDetails(BaseModel):
    bill_of_lading_number: str = Field(..., max_length=100)
    pickup_number: Optional[str] = Field(None, max_length=10)
    delivery_number: Optional[str] = Field(None, max_length=10)


class ShipmentDetailsResponse(BaseModel):
    bill_of_lading_number: Optional[str]
    pickup_number: Optional[str]
    delivery_number: Optional[str]

# Ship Create / Update


class ShipCreate(BaseModel):
    shipper_id: Optional[int] = None
    origin: LocationEnum
    destination: LocationEnum
    pickup_date: datetime
    delivery_date: datetime
    pickup_facility: Optional[FacilityDetails]
    delivery_facility: Optional[FacilityDetails]
    shipment_details: Optional[ShipmentDetails]
    status: Optional[ShipStatusEnum]


class ShipUpdate(BaseModel):
    origin: Optional[LocationEnum] = None
    destination: Optional[LocationEnum] = None
    pickup_date: Optional[datetime] = None
    delivery_date: Optional[datetime] = None
    pickup_facility: Optional[FacilityDetails] = None
    delivery_facility: Optional[FacilityDetails] = None
    shipment_details: Optional[ShipmentDetails] = None
    status: Optional[ShipStatusEnum] = None


# Ship Response


class ShipResponse(BaseModel):
    id: int
    shipper_id: int
    origin: LocationEnum
    destination: LocationEnum
    pickup_date: datetime
    delivery_date: datetime
    pickup_facility: Optional[FacilityDetails]
    delivery_facility: Optional[FacilityDetails]
    shipment_details: Optional[ShipmentDetails]
    status: ShipStatusEnum

    model_config = ConfigDict(from_attributes=True)


class ShipPaginatedResponse(PaginatedResponse):
    items: List[ShipResponse]


# Ship Item (Light)

class ShipItemSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: ShipItemStatusEnum
    computed_price: float
    currency: str
    truck_id: Optional[int] = None
    driver_id: Optional[int] = None
    transporter_id: int

# Transporter Ship View

class ShipTransporterResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    shipper_id: int
    origin: LocationEnum
    destination: LocationEnum
    pickup_date: datetime
    delivery_date: datetime
    pickup_facility: Optional[FacilityDetailsResponse]
    delivery_facility: Optional[FacilityDetailsResponse]
    shipment_details: Optional[ShipmentDetailsResponse]
    status: ShipStatusEnum
    ship_items: List[ShipItemSchema] = []


class ShipTransporterPaginatedResponse(PaginatedResponse):
    items: List[ShipTransporterResponse]

# Assignments

class AssignContainersRequest(BaseModel):
    container_ids: List[int] = Field(..., min_length=1)


class AssignShipItemsRequest(BaseModel):
    ship_item_ids: List[int] = Field(..., min_length=1)

# Transporter Suggestion


class TransporterSuggestion(BaseModel):
    id: int
    name: str
    phone: str
    email: str
    containers_covered: int


class TransporterSuggestionResponse(PaginatedResponse):
    items: List[TransporterSuggestion]

# Supporting Responses

class TruckResponse(BaseModel):
    id: int
    status: TruckStatusEnum
    truck_type: TruckTypeEnum
    vin: str
    plate_number: str
    registration_date: date
    capacity_quintal: int

    model_config = ConfigDict(from_attributes=True)


class DriverResponse(BaseModel):
    id: int
    phone_number: str
    email: str
    driver_license_number: str
    status: DriverStatusEnum

    model_config = ConfigDict(from_attributes=True)


class ContainerResponse(BaseModel):
    id: int
    container_number: str
    container_size: ContainerSizeEnum
    container_type: ContainerTypeEnum
    gross_weight: float
    gross_weight_unit: ContainerWeightUnitEnum
    tare_weight: Optional[float]
    is_returning: bool
    status: ContainerStatusEnum

    model_config = ConfigDict(from_attributes=True)


class ShipItemResponse(BaseModel):
    id: int
    transporter_id: int
    computed_price: float
    currency: str
    status: ShipItemStatusEnum

    truck: Optional[TruckResponse]
    driver: Optional[DriverResponse]
    containers: List[ContainerResponse] = []

    model_config = ConfigDict(from_attributes=True)
