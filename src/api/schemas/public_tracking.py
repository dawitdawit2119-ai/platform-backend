from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict, computed_field

from src.api.schemas.container import ReturnLocationInfo
from src.domain.enums.container import ContainerSizeEnum, ContainerTypeEnum
from src.domain.enums.ship_item import ShipItemStatusEnum


class PublicContainerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    container_number: str
    container_size: ContainerSizeEnum
    container_type: ContainerTypeEnum
    return_location_info: Optional[ReturnLocationInfo] = None
    is_returning: bool


class PublicShipItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")


    transporter_name: Optional[str] = None
    containers: List[PublicContainerResponse] = []

    # Ship-level information (same for all items in this ship)
    origin: Optional[str] = None
    destination: Optional[str] = None
    pickup_date: Optional[datetime] = None
    delivery_date: Optional[datetime] = None
    status: Optional[ShipItemStatusEnum] = None

class PublicTrackingFilter(BaseModel):
    truck_id: int
    updated_at: Optional[datetime]
    ship_item: PublicShipItemResponse



class LocationLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, extra="ignore")

    # truck_id: int
    # device_id: str
    latitude: float
    longitude: float
    speed: Optional[float] = None
    direction: Optional[int] = None
    is_moving: bool
    accuracy_radius: Optional[int] = None
    parking: Optional[bool] = None
    park_duration: Optional[int] = None
    total_distance: Optional[int] = None
    gps_time: datetime
    server_arrived_time: Optional[datetime] = None
    update_time: Optional[datetime] = None
    # valid_position_time: Optional[datetime] = None


# DTO for final public tracking result
class PublicTrackingResponse(BaseModel):
    truck_id: int

    @computed_field
    @property
    def count_location_log(self) -> int:
        return len(self.location_log)
    ship_item: PublicShipItemResponse  # from your existing DTO
    location_log: List[LocationLogResponse] = []

