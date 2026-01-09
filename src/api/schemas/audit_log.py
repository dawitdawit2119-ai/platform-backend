from typing import List, Optional, Dict, Any
from datetime import datetime
from pydantic import BaseModel, ConfigDict

from src.api.schemas.generic import PaginatedResponse

class AuditLogBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: Optional[int]
    table_name: str
    record_id: int
    action: str
    old_data: Optional[Dict[str, Any]] = None
    new_data: Optional[Dict[str, Any]] = None
    changes: Optional[Dict[str, Any]] = None


class AuditLogCreate(AuditLogBase):
    pass


class AuditLogRead(AuditLogBase):
    id: int
    deleted: bool
    created_at: datetime
    updated_at: datetime

class AuditLogPaginatedResponse(PaginatedResponse):
    items: List[AuditLogRead]