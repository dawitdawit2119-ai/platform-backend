from pydantic import BaseModel, ConfigDict, Field
from typing import List, Optional
from datetime import datetime
from src.domain.enums.document import ShipDocumentTypeEnum, DocumentStatusEnum
from src.api.schemas.generic import PaginatedResponse


class ShipDocumentCreate(BaseModel):
    document_type: ShipDocumentTypeEnum = Field(..., description="Type of document")
    file_path: str = Field(..., max_length=500, description="Path to the file")
    file_ext: str = Field(..., max_length=10, description="File extension")
    expired_at: Optional[datetime] = Field(None, description="Optional expiry date")
    rejection_reason: Optional[str] = Field(None, max_length=500, description="Reason for rejection if applicable")


class ShipDocumentUpdate(BaseModel):
    document_type: Optional[ShipDocumentTypeEnum] = Field(None, description="Type of document")
    status: Optional[DocumentStatusEnum] = Field(None, description="Document status")
    file_path: Optional[str] = Field(None, max_length=500, description="Path to the file")
    file_ext: Optional[str] = Field(None, max_length=10, description="File extension")
    expired_at: Optional[datetime] = Field(None, description="Optional expiry date")
    rejection_reason: Optional[str] = Field(None, max_length=500, description="Reason for rejection if applicable")


class ShipDocumentResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: int
    ship_id: int
    document_type: ShipDocumentTypeEnum
    status: DocumentStatusEnum
    file_path: str
    file_ext: str
    expired_at: Optional[datetime]
    rejection_reason: Optional[str]
    presigned_url: Optional[str] =None
    created_at: datetime
    updated_at: datetime

    model_config = {
        "from_attributes": True
    }


class ShipDocumentPaginatedResponse(PaginatedResponse):
    items: List[ShipDocumentResponse]
