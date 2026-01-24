from typing import Iterable, Optional
from sqlalchemy import select, func
from src.repositories.base_repository import BaseRepository
from src.domain.enums.document import DocumentTypeEnum, DocumentStatusEnum
from src.models.models import Document


class DocumentRepository(BaseRepository[Document]):
    model = Document

    ## FOR ORGANIZATION
    def hasApprovedDocumentType(self, documenr_type: DocumentTypeEnum) -> bool:
        stmt = select(func.count(func.distinct(Document.document_type)))
        stmt = self._apply_deleted_filter(stmt=stmt, deleted=[False
        ])
        stmt = self._apply_tenant_scope(stmt=stmt)
        conditions = [
            Document.document_type == documenr_type,
            Document.status == DocumentStatusEnum.APPROVED
        ]
        stmt = stmt.where(*conditions)

        def action() -> int:
            return self.db.scalar(stmt) or 0

        found_count = self._execute(action)
        return found_count > 0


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
