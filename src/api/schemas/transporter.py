from pydantic import BaseModel, ConfigDict


class TelebirrOrderCreate(BaseModel):
    payment_id: int
    ship_id: int
    title: str


class ShipperInfoResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    email: str
    phone: str