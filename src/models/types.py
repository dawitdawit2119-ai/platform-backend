import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from pydantic import BaseModel
from typing import Any, Optional, TypeVar, Generic

PydanticModel = TypeVar("PydanticModel", bound=BaseModel)


class PydanticJSONB(sa.types.TypeDecorator, Generic[PydanticModel]):
    """Custom SQLAlchemy type to store/load a Pydantic model as PostgreSQL JSONB."""

    impl = JSONB
    cache_ok = True  # Required in SQLAlchemy 2.0+ for caching

    def __init__(self, pydantic_type: type[PydanticModel]):
        super().__init__()
        self.pydantic_type = pydantic_type

    def process_bind_param(self, value: Optional[PydanticModel], dialect: sa.Dialect) -> Optional[dict]:
        """Pydantic → dict (called when saving to DB)"""
        if value is None:
            return None
        return value.model_dump(mode="json")  # serializable JSON-friendly dict

    def process_result_value(self, value: Optional[dict], dialect: sa.Dialect) -> Optional[PydanticModel]:
        """dict → Pydantic (called when loading from DB)"""
        if value is None:
            return None
        return self.pydantic_type.model_validate(value)