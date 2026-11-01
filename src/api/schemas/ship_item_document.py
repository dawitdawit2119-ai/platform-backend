from datetime import datetime
from decimal import Decimal
from typing import Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.domain.enums.document import DocumentStatusEnum
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum


class ShipItemDocument_Response(BaseModel):
    model_config = ConfigDict(extra="allow", from_attributes=True)

    id: int
    ship_item_id: int
    ship_id: int
    organization_id: int

    document_type: ShipItemDocumentTypeEnum
    status: DocumentStatusEnum

    file_path: str
    file_ext: str

    container_id: Optional[int] = None
    expired_at: Optional[datetime] = None
    rejection_reason: Optional[str] = None

    deleted: bool

    presigned_url: Optional[str] = None

    created_at: datetime
    updated_at: datetime

    # Added for the proof-of-payment flow (additive; older rows: file_name derived from file_path)
    file_name: Optional[str] = None
    upload_date: Optional[datetime] = None          # = created_at (back-office pop.md name)
    uploader: Optional[str] = None                  # "Shipper" | "Transporter"
    uploaded_by_user_id: Optional[int] = None
    reviewed_by_user_id: Optional[int] = None
    reviewed_at: Optional[datetime] = None


# ---------------------------------------------------------------------------- proof of payment

class PopStatusUpdateRequest(BaseModel):
    """Transporter review of a proof of payment. Status is case-insensitive (APPROVED / approved)."""
    status: DocumentStatusEnum = Field(..., description="approved | rejected (case-insensitive)")
    rejection_reason: Optional[str] = Field(None, max_length=500, description="Required when rejecting")

    @field_validator("status", mode="before")
    @classmethod
    def _normalize_status(cls, v):
        if isinstance(v, str):
            return v.strip().lower()
        return v

    @model_validator(mode="after")
    def _check(self):
        if self.status not in (DocumentStatusEnum.APPROVED, DocumentStatusEnum.REJECTED):
            raise ValueError("status must be 'approved' or 'rejected'")
        if self.status == DocumentStatusEnum.REJECTED:
            if not (self.rejection_reason or "").strip():
                raise ValueError("rejection_reason is required when rejecting")
            self.rejection_reason = self.rejection_reason.strip()
        else:
            self.rejection_reason = None
        return self


class PopShipItemSummary(BaseModel):
    id: int
    shipment_id: int
    ship_id: int
    tracking_number: Optional[str] = None
    customer_name: Optional[str] = None
    transporter_id: Optional[int] = None
    transporter_name: Optional[str] = None
    price: Optional[Decimal] = None
    currency: Optional[str] = None
    status: Optional[str] = None


class PopDocumentWithShipItem(ShipItemDocument_Response):
    ship_item: Optional[PopShipItemSummary] = None


class PopDocumentListResponse(BaseModel):
    """Search (CS) and batch (transporter) listings."""
    documents: List[PopDocumentWithShipItem]
    total: int
    limit: int
    offset: int


class PopDocumentStatsResponse(BaseModel):
    pending: int = 0
    approved: int = 0
    rejected: int = 0
    total: int = 0


class DocumentStatusSummaryResponse(BaseModel):
    ship_item_id: int
    document_type: Optional[str] = None
    status_counts: Dict[str, int]
    total_documents: int


class DocumentRequiredCheckResponse(BaseModel):
    ship_item_id: int
    has_required_documents: bool
    required_document_types: List[str]
    allowed_statuses: List[str]
    found_document_types: List[str]
    missing_document_types: List[str]


class DocumentHistoryEntry(BaseModel):
    action: str
    timestamp: Optional[datetime] = None
    user: Optional[str] = None
    user_role: Optional[str] = None
    details: Optional[str] = None
    document_id: Optional[int] = None


class DocumentHistoryResponse(BaseModel):
    document_id: int
    history: List[DocumentHistoryEntry]


class PaymentSummaryDocument(BaseModel):
    id: int
    document_type: str
    file_name: Optional[str] = None
    status: str
    upload_date: Optional[datetime] = None
    uploader: Optional[str] = None
    container_id: Optional[int] = None
    rejection_reason: Optional[str] = None
    verified_by: Optional[str] = None
    verified_date: Optional[datetime] = None
    presigned_url: Optional[str] = None


class PaymentSummaryResponse(BaseModel):
    ship_item_id: int
    shipment_id: int
    tracking_number: Optional[str] = None
    customer_name: Optional[str] = None
    transporter_name: Optional[str] = None
    total_amount: Decimal
    currency: str
    # NOT_UPLOADED | PENDING | VERIFIED | REJECTED
    payment_status: str
    payment_documents: List[PaymentSummaryDocument]
    payment_timeline: List[Dict[str, object]]
