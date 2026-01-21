from typing import Generic, TypeVar, List, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

T = TypeVar("T")

# Generic List Response


class GenericResponse(BaseModel, Generic[T]):
    """
    Generic response for list-based endpoints
    """
    model_config = ConfigDict(from_attributes=True)

    items: List[T] = Field(default_factory=list)
    total: int = Field(..., ge=0)
    page: int = Field(..., ge=1)
    per_page: int = Field(..., ge=1)
    pages: int = Field(..., ge=1)

    @model_validator(mode="after")
    def validate_pagination(self):
        if self.page > self.pages and self.pages != 0:
            raise ValueError("page cannot be greater than pages")
        return self

# Generic Create / Update / Delete Response


class GenericCUDResponse(BaseModel, Generic[T]):
    """
    Generic response for create/update/delete endpoints
    """
    model_config = ConfigDict(from_attributes=True)

    status: bool = Field(default=True)
    error_message: Optional[str] = None
    success_message: Optional[str] = None
    result: Optional[T] = None

    @model_validator(mode="after")
    def validate_messages(self):
        if not self.status and not self.error_message:
            raise ValueError("error_message is required when status is False")

        if self.status and not self.success_message and self.result is None:
            raise ValueError(
                "success_message or result must be provided when status is True"
            )

        return self

# Paginated Metadata Only

class PaginatedResponse(BaseModel):
    """
    Pagination metadata wrapper (used by most list responses)
    """
    status: bool = Field(default=True)
    message: Optional[str] = None

    total: int = Field(..., ge=0)
    page: int = Field(..., ge=1)
    per_page: int = Field(..., ge=1)
    pages: int = Field(..., ge=1)

    @model_validator(mode="after")
    def validate_pagination(self):
        if self.page > self.pages and self.pages != 0:
            raise ValueError("page cannot be greater than pages")
        return self
