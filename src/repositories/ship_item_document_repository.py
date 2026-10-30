from typing import Iterable
from sqlalchemy import exists, select, func
from src.repositories.base_repository import BaseRepository
from src.models.models import ShipItemDocument
from src.domain.enums.document import DocumentStatusEnum
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum
from typing import Optional

class ShipItemDocumentRepository(BaseRepository[ShipItemDocument]):
    model = ShipItemDocument



    def search_ship_item_documents(
        self,
        ship_item_id: int,
        *,
        container_id: Optional[int] = None,  # None means "search for NULL container_id"
        document_type: Optional[ShipItemDocumentTypeEnum] = None,
        status: Optional[DocumentStatusEnum] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[ShipItemDocument]:
        """
        Search ShipItemDocument with flexible NULL handling for container_id.
        """
        stmt = (
            select(ShipItemDocument)
            .where(
                ShipItemDocument.ship_item_id == ship_item_id,
                ShipItemDocument.deleted.is_(False),
            )
            .order_by(ShipItemDocument.created_at.desc())
            .limit(limit)
            .offset(offset)
        )

        # Handle container_id specially (NULL or specific value)
        if container_id is None:
            stmt = stmt.where(ShipItemDocument.container_id.is_(None))  # item-level docs
        else:
            stmt = stmt.where(ShipItemDocument.container_id == container_id)  # container-specific

        if document_type is not None:
            stmt = stmt.where(ShipItemDocument.document_type == document_type)

        if status is not None:
            stmt = stmt.where(ShipItemDocument.status == status)

        result = self.db.execute(stmt)
        return result.scalars().all()
    
    def exists_ship_item_document(
        self,
        ship_item_id: int,
        *,
        container_id: Optional[int] = None,           # None means check for NULL container_id
        document_type: Optional[ShipItemDocumentTypeEnum] = None,
        status: Optional[DocumentStatusEnum] = None,
    ) -> bool:
        """
        Check if at least one ShipItemDocument exists matching the given criteria.
        
        Returns:
            True if a matching document exists, False otherwise.
        """
        stmt = select(exists().where(
            ShipItemDocument.ship_item_id == ship_item_id,
            ShipItemDocument.deleted.is_(False),
        ))

        # Handle container_id (NULL or specific value)
        if container_id is None:
            stmt = stmt.where(ShipItemDocument.container_id.is_(None))
        else:
            stmt = stmt.where(ShipItemDocument.container_id == container_id)

        if document_type is not None:
            stmt = stmt.where(ShipItemDocument.document_type == document_type)

        if status is not None:
            stmt = stmt.where(ShipItemDocument.status == status)

        # Execute scalar() → returns True/False directly
        result = self.db.scalar(stmt)
        return result or False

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
