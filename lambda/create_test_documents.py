
import os
import sys
from pathlib import Path
from dotenv import load_dotenv
from datetime import datetime, timezone, timedelta
import tzlocal

local_tz = tzlocal.get_localzone()
now_local = datetime.now(local_tz)
# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

# Load environment variables
env_path = project_root / ".env"
if env_path.exists():
    load_dotenv(env_path)
    print(f"✅ Loaded environment from {env_path}")
else:
    print("❌ No .env file found!")
    sys.exit(1)

from src.core.db.session import SessionLocal
from src.models.models import Document
from src.domain.enums.document import DocumentStatusEnum, DocumentTypeEnum, DocumentEntityType

def create_test_documents():
    """Create test documents with various expiration scenarios."""
    print("📝 Creating test documents...")
    print("-" * 50)
    
    db = SessionLocal()
    
    try:
        # Get organization ID (use first available or prompt)
        from src.models.models import Organization
        org = db.query(Organization).first()
        
        if not org:
            print("❌ No organization found in database!")
            print("   Please create an organization first.")
            return
        
        org_id = org.id
        print(f"✅ Using organization ID: {org_id}")
        
        now = datetime.now(timezone.utc)
        
        # Document 1: Should expire (expired yesterday)
        doc1 = Document(
            document_type=DocumentTypeEnum.TRADE_LICENCE,
            entity_type=DocumentEntityType.ORGANIZATION,
            status=DocumentStatusEnum.APPROVED,
            file_path="test/expired_yesterday.pdf",
            file_ext="pdf",
            expired_at=now - timedelta(days=1),
            organization_id=org_id
        )
        
        # Document 2: Should expire (expired today at midnight)
        doc2 = Document(
            document_type=DocumentTypeEnum.ID,
            entity_type=DocumentEntityType.DRIVER,
            status=DocumentStatusEnum.PENDING,
            file_path="test/expired_today.pdf",
            file_ext="pdf",
            expired_at=now.replace(hour=0, minute=0, second=0, microsecond=0),
            organization_id=org_id
        )
        
        # Document 3: Should NOT expire (expires tomorrow)
        doc3 = Document(
            document_type=DocumentTypeEnum.OTHER,
            entity_type=DocumentEntityType.TRUCK,
            status=DocumentStatusEnum.APPROVED,
            file_path="test/valid_tomorrow.pdf",
            file_ext="pdf",
            expired_at=now + timedelta(days=1),
            organization_id=org_id
        )
        
        # Document 4: Should NOT expire (no expiration date)
        doc4 = Document(
            document_type=DocumentTypeEnum.TRADE_LICENCE,
            entity_type=DocumentEntityType.ORGANIZATION,
            status=DocumentStatusEnum.APPROVED,
            file_path="test/no_expiry.pdf",
            file_ext="pdf",
            expired_at=None,
            organization_id=org_id
        )
        
        # Document 5: Already expired (should be skipped by idempotent check)
        doc5 = Document(
            document_type=DocumentTypeEnum.ID,
            entity_type=DocumentEntityType.DRIVER,
            status=DocumentStatusEnum.IN_ACTIVE,
            file_path="test/already_expired.pdf",
            file_ext="pdf",
            expired_at=now - timedelta(days=5),
            rejection_reason="Manually expired",
            organization_id=org_id
        )
        doc6 = Document(
        document_type=DocumentTypeEnum.ID,
    entity_type=DocumentEntityType.DRIVER,
    status=DocumentStatusEnum.APPROVED,
    file_path="test/will_expired_after_2minutes.pdf",
    file_ext="pdf",
    expired_at=datetime.now(timezone.utc) + timedelta(minutes=2),
  
    organization_id=org_id
)
        db.add_all([doc1, doc2, doc3, doc4, doc5,doc6])
        db.commit()
        
        print("\n✅ Test documents created!")
        print(datetime.now(timezone.utc)+timedelta(minutes=2))
        target = datetime.fromisoformat("2026-01-01 07:18:28.500203+00:00")
        
        print(target - datetime.now(timezone.utc))
        print(f"  📄 Document 1 (expired yesterday): ID {doc1.id}, Status: {doc1.status.value}")
        print(f"  📄 Document 2 (expired today): ID {doc2.id}, Status: {doc2.status.value}")
        print(f"  📄 Document 3 (expires tomorrow): ID {doc3.id}, Status: {doc3.status.value}")
        print(f"  📄 Document 4 (no expiry): ID {doc4.id}, Status: {doc4.status.value}")
        print(f"  📄 Document 5 (already expired): ID {doc5.id}, Status: {doc5.status.value}")
        print("\n💡 Expected behavior:")
        print("   - Documents 1 & 2 should be expired by the handler")
        print("   - Documents 3, 4, 5 should remain unchanged")
        
    except Exception as e:
        print(f"\n❌ Error creating test documents: {e}")
        db.rollback()
        import traceback
        traceback.print_exc()
        
    finally:
        db.close()

if __name__ == "__main__":
    create_test_documents()

