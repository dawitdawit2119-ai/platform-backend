from datetime import datetime
from decimal import Decimal
from typing import List, Optional
from uuid import UUID
from pydantic import UUID4, BaseModel, ConfigDict, Field, computed_field, condecimal

from src.api.schemas.generic import PaginatedResponse
from src.api.schemas.verification import VerificationSummary
from src.domain.enums.payment import ConfirmationMethodEnum, PaymentMethodEnum, PaymentTypeEnum

class ManualPaymenConfirmationtDetails(BaseModel):
    """Structured details for manual (cash / bank transfer / check / etc.) payments"""

    reference_id: Optional[str] = Field(
        None, description="Bank slip number, deposit reference, receipt ID, etc."
    )
    reference_doc: Optional[str] = Field(None, description="Reference to uploaded receipt")
    reference_doc_ext: Optional[str] = Field(None, description="Reference to ext uploaded receipt")
    reference_url: Optional[str] = Field(None, description="Reference url")
    date: Optional[datetime] = None
    note: Optional[str] = Field(None, description="Any extra comment or description")
    presigned_url: Optional[str] = Field(None, description="Pre-signed url")
    # Document verification (commission receipt) - declared by the transporter
    amount: Optional[float] = Field(None, description="Amount paid (ETB) as typed by the transporter")
    bank: Optional[str] = Field(None, description="cbe | telebirr | cbe_birr | awash | dashen | abyssinia | other")
    account_suffix: Optional[str] = Field(None, description="Last 8 digits of the paying account (CBE lookup)")
    # Set when CS rejects the manual confirmation request (the transporter can submit again)
    rejection_reason: Optional[str] = Field(None, description="Why CS rejected the receipt")
    model_config = {"extra": "forbid"}

    
class PaymentResponse(BaseModel):

    model_config = ConfigDict(from_attributes=True)

    id: int
    # payment_id: UUID
    payment_type: PaymentTypeEnum
    total: Decimal
    vat: Decimal
    payment_method: PaymentMethodEnum
    transaction_receipt: Optional[str]
    paid: bool
    confirmation_method: ConfirmationMethodEnum
    manual_payment_details: Optional[ManualPaymenConfirmationtDetails]
    # Document verification summary of the manual confirmation request (commission receipt)
    verification: Optional[VerificationSummary] = None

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



class ManualPaymentConfirmationRequest(BaseModel):
    payment_id: int
    ship_id: int
    reference_id: Optional[str]
    reference_url: Optional[str]
    date: Optional[datetime] = None
    note: Optional[str]






class PaginatedPaymentResponse(PaginatedResponse):
    items: List[PaymentResponse]
