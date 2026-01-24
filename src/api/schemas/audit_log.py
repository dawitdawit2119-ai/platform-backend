from typing import List, Optional, Dict, Any
from datetime import datetime

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)

from src.api.schemas.generic import PaginatedResponse


# Base

class AuditLogBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: Optional[int] = Field(None, gt=0)

    table_name: str = Field(..., min_length=1, max_length=255)
    record_id: int = Field(..., gt=0)

    action: str = Field(..., min_length=1, max_length=50)

    old_data: Optional[Dict[str, Any]] = None
    new_data: Optional[Dict[str, Any]] = None
    changes: Optional[Dict[str, Any]] = None

    # Validators

    @field_validator("table_name", "action")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Field cannot be empty")
        return v

# Create

class AuditLogCreate(AuditLogBase):
    """
    Used internally when creating audit logs.
    Validation is intentionally light to avoid blocking audit writes.
    """
    pass

# Read

class AuditLogRead(AuditLogBase):
    id: int
    deleted: bool
    created_at: datetime
    updated_at: datetime

# Pagination

class AuditLogPaginatedResponse(PaginatedResponse):
    items: List[AuditLogRead]
