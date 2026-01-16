from decimal import Decimal
from typing import Optional
from pydantic import UUID4, BaseModel, computed_field, condecimal

from src.domain.enums.payment import PaymentMethodEnum, PaymentTypeEnum




class PaymentResponse(BaseModel):
    id: int
    payment_id: UUID4
    payment_type: PaymentTypeEnum
    total: Decimal
    vat: Decimal
    payment_method: PaymentMethodEnum
    transaction_receipt: Optional[str]
    paid: bool

     # Extra fields for string representation


    class Config:
        orm_mode = True

    @computed_field
    @property
    def total_str(self) -> str:
        return str(self.total)

    @computed_field
    @property
    def vat_str(self) -> str:
        return str(self.vat)