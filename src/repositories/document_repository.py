from typing import Iterable, Optional
from sqlalchemy import select, func
from src.repositories.base_repository import BaseRepository
from src.domain.enums.document import DocumentTypeEnum, DocumentStatusEnum
from src.models.models import Document


class DocumentRepository(BaseRepository[Document]):
    model = Document

    def has_required_documents(
        self,
        *,
        organization_id: int,
        document_types: Iterable[DocumentTypeEnum],
        allowed_statuses: Iterable[DocumentStatusEnum],
        truck_id: Optional[int] = None,
        driver_id: Optional[int] = None,
    ) -> bool:
        """
        Check whether the organization has ALL required document types,
        optionally scoped to a specific truck or driver.
        """

        stmt = select(func.count(func.distinct(Document.document_type)))

        conditions = [
            Document.organization_id == organization_id,
            Document.document_type.in_(document_types),
            Document.status.in_(allowed_statuses),
            Document.deleted.is_(False),
        ]

        # Optional scoping
        if truck_id is not None:
            conditions.append(Document.truck_id == truck_id)

        if driver_id is not None:
            conditions.append(Document.driver_id == driver_id)

        stmt = stmt.where(*conditions)

        def action() -> int:
            return self.db.scalar(stmt) or 0

        found_count = self._execute(action)
        return found_count == len(set(document_types))
