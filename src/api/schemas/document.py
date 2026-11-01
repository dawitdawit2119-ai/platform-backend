from datetime import datetime
from typing import List, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.domain.enums.document import DocumentTypeEnum,DocumentStatusEnum
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum
from src.api.schemas.generic import PaginatedResponse
from src.api.schemas.verification import VerificationSummary


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int

    document_type: Optional[
        Union[DocumentTypeEnum, ShipItemDocumentTypeEnum]
    ] = None

    file_path: str = Field(..., min_length=1)

    truck_id: Optional[int] = Field(default=None, gt=0)
    driver_id: Optional[int] = Field(default=None, gt=0)

    presigned_url: Optional[str] = None

    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    status:DocumentStatusEnum
    rejection_reason: Optional[str] = None
    expired_at: Optional[datetime] = None
    # Document verification summary (None for documents without a verification record)
    verification: Optional[VerificationSummary] = None

    # validators
  
    @field_validator("file_path")
    @classmethod
    def file_path_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("file_path cannot be empty")
        return v

    @field_validator("presigned_url")
    @classmethod
    def presigned_url_not_blank(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("presigned_url cannot be empty")
        return v


class DocumentPaginatedResponse(PaginatedResponse):
    items: List[DocumentResponse]


class DocumentCSUpdateRequest(BaseModel):
    status: DocumentStatusEnum
    rejection_reason: Optional[str] = None