from pydantic import BaseModel


class TelebirrOrderCreate(BaseModel):
    payment_id: int
    ship_id: int
    title: str
