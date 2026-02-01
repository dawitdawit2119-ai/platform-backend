from decimal import Decimal
from typing import Optional
from pydantic import UUID4, BaseModel, ConfigDict, computed_field, condecimal

from src.domain.enums.payment import PaymentMethodEnum, PaymentTypeEnum


class PaymentResponse(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: int
    payment_id: UUID4
    payment_type: PaymentTypeEnum
    total: Decimal
    vat: Decimal
    payment_method: PaymentMethodEnum
    transaction_receipt: Optional[str]
    paid: bool

     # Extra fields for string representation


    @computed_field
    @property
    def total_str(self) -> str:
        return str(self.total)

    @computed_field
    @property
    def vat_str(self) -> str:
        return str(self.vat)


class ReceiptResponse(BaseModel):
    """Response model for receipt generation endpoint"""
    success: bool
    message: str
    receipt_url: Optional[str] = None