from pydantic import BaseModel
from datetime import datetime
from typing import Optional
from src.domain.enums.shipi_item import ShipItemDocumentTypeEnum
from src.domain.enums.document import DocumentStatusEnum


class ShipItemDocumentCreate(BaseModel):
    document_type: ShipItemDocumentTypeEnum
    file_path: str
    file_ext: str
    expired_at: Optional[datetime] = None
    rejection_reason: Optional[str] = None


class ShipItemDocumentUpdate(BaseModel):
    document_type: Optional[ShipItemDocumentTypeEnum] = None
    status: Optional[DocumentStatusEnum] = None
    file_path: Optional[str] = None
    file_ext: Optional[str] = None
    expired_at: Optional[datetime] = None
    rejection_reason: Optional[str] = None


class ShipItemDocumentResponse(BaseModel):
    id: int
    ship_item_id: int
    ship_id: int
    document_type: ShipItemDocumentTypeEnum
    file_path: str
    file_ext: str
    status: Optional[DocumentStatusEnum] = None
    expired_at: Optional[datetime] = None
    rejection_reason: Optional[str] = None

    model_config = {
        "from_attributes": True
    }
