

from datetime import datetime, timezone
from sqlalchemy.orm import Session
from sqlalchemy import select, and_
from src.models.models import Document
from src.domain.enums.document import DocumentStatusEnum



# servie class for docuemtn expiration , process doucments only with expired at set (not null).
class DocumentExpirationService:
    REJECTION_REASON= "Document expired by daily scheduler"
 
    @staticmethod
    def expire_documents(db:Session)->dict:
        
        now = datetime.now(timezone.utc)

        stmt = select(Document).where(and_(
            Document.deleted == False,
            Document.status.in_([DocumentStatusEnum.APPROVED, DocumentStatusEnum.PENDING]),
            Document.expired_at.isnot(None),
            Document.expired_at <= now
        ))

        expired_docs = db.scalars(stmt).all()

        expired_count = 0

        for doc in expired_docs:
            if doc.status != DocumentStatusEnum.IN_ACTIVE:  # idempotent operation
                doc.status = DocumentStatusEnum.IN_ACTIVE
                doc.rejection_reason = DocumentExpirationService.REJECTION_REASON
                expired_count += 1

        db.commit()

        return {
            "total_found": len(expired_docs),
            "expired_count": expired_count,
            "already_expired": len(expired_docs) - expired_count,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }