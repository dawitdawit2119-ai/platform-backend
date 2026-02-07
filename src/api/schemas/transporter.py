from typing import Optional
from pydantic import BaseModel, ConfigDict


class TelebirrOrderCreate(BaseModel):
    payment_id: int
    ship_id: int
    title: Optional[str] = "Commission Payment"


class ShipperInfoResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    email: str
    phone: str