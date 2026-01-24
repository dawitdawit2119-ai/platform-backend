from typing import Iterable
from sqlalchemy import select, func
from src.repositories.base_repository import BaseRepository
from src.models.models import ShipItemDocument
from src.domain.enums.document import DocumentStatusEnum
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum


class ShipItemDocumentRepository(BaseRepository[ShipItemDocument]):
    model = ShipItemDocument

    def has_required_documents(
        self,
        *,
        ship_item_id: int,
        document_types: Iterable[ShipItemDocumentTypeEnum],
        allowed_statuses: Iterable[DocumentStatusEnum],
    ) -> bool:
        """
        Check whether a ship item has ALL required document types
        with allowed statuses.

        Returns:
            True  -> all required ship-item documents exist
            False -> one or more required ship-item documents are missing
        """

        stmt = (
            select(func.count(func.distinct(ShipItemDocument.document_type)))
            .where(
                ShipItemDocument.ship_item_id == ship_item_id,
                ShipItemDocument.document_type.in_(document_types),
                ShipItemDocument.status.in_(allowed_statuses),
                ShipItemDocument.deleted.is_(False),
            )
        )

        def action() -> int:
            return self.db.scalar(stmt) or 0

        found_count = self._execute(action)
        return found_count == len(set(document_types))
