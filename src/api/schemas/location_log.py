from datetime import datetime
from pydantic import BaseModel, ConfigDict


class LatLng(BaseModel):
    latitude: float
    longitude: float



class TruckLocationResponse(BaseModel):
    truck_id: int
    latitude: float
    longitude: float
    gps_time: datetime

    model_config = ConfigDict(from_attributes=True)