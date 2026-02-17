from typing import Iterable, List, Optional
from sqlalchemy import select, func
from src.repositories.base_repository import BaseRepository
from src.domain.enums.document import DocumentEntityType, DocumentTypeEnum, DocumentStatusEnum
from src.models.models import Document


class DocumentRepository(BaseRepository[Document]):
    model = Document


    def _apply_allowed_entity_types_filter(self, stmt, allowed_entity_types: List[DocumentEntityType]):
        return stmt.where(self.model.entity_type.in_(allowed_entity_types))
    def _apply_allowed_document_types_filter(self, stmt, allowed_document_types: List[DocumentTypeEnum]):
        return stmt.where(self.model.document_type.in_(allowed_document_types))
    ## FOR ORGANIZATION
    def get_allowed(self, id: int, 
            allowed_entity_types: List[DocumentEntityType],
            allowed_document_types: List[DocumentTypeEnum],
            deleted: List[bool] = [False]) -> Optional[Document]:
        stmt = select(self.model).where(self.model.id == id)
        stmt = self._apply_tenant_scope(stmt)
        stmt = self._apply_deleted_filter(stmt, deleted)
        stmt = self._apply_allowed_document_types_filter(stmt, allowed_document_types)
        stmt = self._apply_allowed_entity_types_filter(stmt, allowed_entity_types)

        def action():
            return self.db.scalars(stmt).one()
        return self._execute(action)

    ## FOR ORGANIZATION
    def hasApprovedDocumentType(self, document_type: DocumentTypeEnum, entity_type: DocumentEntityType) -> bool:
        stmt = select(func.count(func.distinct(Document.document_type)))
        stmt = self._apply_deleted_filter(stmt=stmt, deleted=[False
        ])
        stmt = self._apply_tenant_scope(stmt=stmt)
        conditions = [
            Document.document_type == document_type,
            Document.entity_type == entity_type,
            Document.status.in_(
             [
                DocumentStatusEnum.APPROVED,
                DocumentStatusEnum.PENDING,
             ]
            ),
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
