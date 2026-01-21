from sqlalchemy import func, select, and_
from typing import Optional, List, Dict, Any, Iterable
from src.repositories.base_repository import BaseRepository
from src.models.models import ShipDocument
from src.domain.enums.document import DocumentStatusEnum,ShipDocumentTypeEnum

class ShipDocumentRepository(BaseRepository[ShipDocument]):
    model = ShipDocument

    def get_by_ship_id(
        self, 
        ship_id: int, 
        deleted: List[bool] = [False]
    ) -> List[ShipDocument]:
       
        stmt = select(self.model).where(self.model.ship_id == ship_id)
        stmt = self._apply_deleted_filter(stmt, deleted)
        stmt = stmt.order_by(self.model.created_at.desc())
        
        def action():
            return list(self.db.scalars(stmt).all())
        return self._execute(action)

    def get_by_ship_id_and_type(
        self, 
        ship_id: int, 
        document_type: str,
        deleted: List[bool] = [False]
    ) -> Optional[ShipDocument]:
      
        stmt = select(self.model).where(
            and_(
                self.model.ship_id == ship_id,
                self.model.document_type == document_type
            )
        )
        stmt = self._apply_deleted_filter(stmt, deleted)
        
        def action():
            return self.db.scalars(stmt).first()
        return self._execute(action)

    def exists_for_ship(
        self, 
        ship_id: int, 
        document_type: str,
        deleted: List[bool] = [False]
    ) -> bool:
        """
        Check if a document of specific type exists for a ship.
        """
        stmt = select(self.model).where(
            and_(
                self.model.ship_id == ship_id,
                self.model.document_type == document_type
            )
        )
        stmt = self._apply_deleted_filter(stmt, deleted)
        
        def action():
            return self.db.scalar(stmt) is not None
        return self._execute(action)

    def paginated_list_by_ship(
        self,
        ship_id: int,
        page: int = 1,
        per_page: int = 20,
        filters: Optional[Dict[str, Any]] = None,
        order_by: Optional[Any] = None,
    ):
        """
        Get paginated list of documents for a specific ship.
        """
        filters = filters or {}
        page = max(page, 1)
        per_page = min(max(per_page, 1), 100)

        offset = (page - 1) * per_page

        stmt = select(self.model).where(self.model.ship_id == ship_id)
        stmt = self._apply_deleted_filter(stmt, [False])
        stmt = self._apply_filters(stmt, filters)

        if order_by:
            stmt = stmt.order_by(order_by)
        else:
            stmt = stmt.order_by(self.model.created_at.desc())

        items = list(self.db.scalars(stmt.offset(offset).limit(per_page)).all())

        count_stmt = select(self.model.id).where(self.model.ship_id == ship_id)
        count_stmt = self._apply_deleted_filter(count_stmt, [False])
        count_stmt = self._apply_filters(count_stmt, filters)
        total = len(list(self.db.scalars(count_stmt).all()))

        pages = (total + per_page - 1) // per_page if total else 0
        return items, total, page, per_page, pages



    def has_required_documents(
        self,
        *,
        ship_id: int,
        document_types: Iterable[ShipDocumentTypeEnum],
        allowed_statuses: Iterable[DocumentStatusEnum],
    ) -> bool:
        """
        Check whether a ship has ALL required document types
        with allowed statuses.

        Returns:
            True  -> all required ship documents exist
            False -> one or more required ship documents are missing
        """

        stmt = (
            select(func.count(func.distinct(ShipDocument.document_type)))
            .where(
                ShipDocument.ship_id == ship_id,
                ShipDocument.document_type.in_(document_types),
                ShipDocument.status.in_(allowed_statuses),
                ShipDocument.deleted.is_(False),
            )
        )

        def action() -> int:
            return self.db.scalar(stmt) or 0

        found_count = self._execute(action)
        return found_count == len(set(document_types))