from datetime import datetime
from typing import List, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from src.domain.enums.document import ShipDocumentTypeEnum, DocumentStatusEnum
from src.api.schemas.generic import PaginatedResponse
from src.api.schemas.verification import VerificationSummary


# Create

class ShipDocumentCreate(BaseModel):
    document_type: ShipDocumentTypeEnum = Field(..., description="Type of document")

    file_path: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description="Path to the file",
    )

    file_ext: str = Field(
        ...,
        min_length=1,
        max_length=10,
        description="File extension (e.g. pdf, jpg)",
    )

    expired_at: Optional[datetime] = Field(
        None,
        description="Optional expiry date",
    )

    rejection_reason: Optional[str] = Field(
        None,
        max_length=500,
        description="Reason for rejection if applicable",
    )

    # validators

    @field_validator("file_path", "file_ext")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Field cannot be empty")
        return v.lower() if isinstance(v, str) else v

    @field_validator("expired_at")
    @classmethod
    def expiry_must_be_future(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v and v <= datetime.utcnow():
            raise ValueError("expired_at must be a future date")
        return v

# Update

class ShipDocumentUpdate(BaseModel):
    document_type: Optional[ShipDocumentTypeEnum] = None
    status: Optional[DocumentStatusEnum] = None

    file_path: Optional[str] = Field(
        None,
        min_length=1,
        max_length=500,
        description="Path to the file",
    )

    file_ext: Optional[str] = Field(
        None,
        min_length=1,
        max_length=10,
        description="File extension",
    )

    expired_at: Optional[datetime] = None

    rejection_reason: Optional[str] = Field(
        None,
        max_length=500,
        description="Reason for rejection if applicable",
    )

    # validators

    @field_validator("file_path", "file_ext")
    @classmethod
    def optional_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("Field cannot be empty")
        return v.lower() if isinstance(v, str) else v

    @field_validator("expired_at")
    @classmethod
    def expiry_must_be_future(cls, v: Optional[datetime]) -> Optional[datetime]:
        if v and v <= datetime.utcnow():
            raise ValueError("expired_at must be a future date")
        return v

    @model_validator(mode="after")
    def rejection_reason_requires_rejected_status(self):
        if self.rejection_reason and self.status != DocumentStatusEnum.REJECTED:
            raise ValueError(
                "rejection_reason can only be provided when status is REJECTED"
            )
        return self

# CS review

class ShipDocumentCSUpdateRequest(BaseModel):
    status: DocumentStatusEnum = Field(..., description="approved or in_active (rejected)")
    rejection_reason: Optional[str] = Field(
        None,
        max_length=500,
        description="Reason for rejection, shown to the shipper",
    )

    @field_validator("status")
    @classmethod
    def status_must_be_review_outcome(cls, v: DocumentStatusEnum) -> DocumentStatusEnum:
        if v not in (DocumentStatusEnum.APPROVED, DocumentStatusEnum.IN_ACTIVE):
            raise ValueError("status must be 'approved' or 'in_active'")
        return v

# Response
class ShipDocumentResponse(BaseModel):
    model_config = ConfigDict(extra="allow", from_attributes=True)

    id: int
    ship_id: int
    document_type: ShipDocumentTypeEnum
    status: DocumentStatusEnum
    file_path: str
    file_ext: str
    expired_at: Optional[datetime]
    rejection_reason: Optional[str]

    presigned_url: Optional[str] = None

    created_at: datetime
    updated_at: datetime
    # Document verification summary (None for documents without a verification record)
    verification: Optional[VerificationSummary] = None
# pagination
class ShipDocumentPaginatedResponse(PaginatedResponse):
    items: List[ShipDocumentResponse]

class ShipDocumentsResponse(BaseModel):
    model_config = ConfigDict(extra="allow", from_attributes=True)

    ship_id: int
    documents: List[ShipDocumentResponse]