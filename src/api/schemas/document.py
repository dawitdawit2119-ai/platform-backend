from datetime import datetime
from pydantic import BaseModel
from typing import Optional, Union

from src.domain.enums.document import DocumentTypeEnum
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum


class DocumentResponse(BaseModel):
    id: int
    document_type: Optional[Union[DocumentTypeEnum, ShipItemDocumentTypeEnum]]
    file_path: str
    truck_id: Optional[int]
    driver_id: Optional[int]
    presigned_url: Optional[str]
    created_at: Optional[datetime]
    updated_at: Optional[datetime]