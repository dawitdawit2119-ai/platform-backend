from datetime import datetime
from typing import Optional
from pydantic import BaseModel, ConfigDict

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
