"""
Direct service testing - Test DocumentExpirationService without Lambda handler.

This script tests the service layer directly, useful for debugging.
"""
import os
import sys
from pathlib import Path
from dotenv import load_dotenv

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

# Load environment variables
env_path = project_root / ".env"
if env_path.exists():
    load_dotenv(env_path)
    print(f"✅ Loaded environment from {env_path}")
else:
    print("⚠️  No .env file found. Make sure database credentials are set.")
    sys.exit(1)

from src.core.db.session import SessionLocal
from src.services.document_expiration_service import DocumentExpirationService

def test_service():
    """Test the DocumentExpirationService directly."""
    print("🧪 Testing DocumentExpirationService directly...")
    print("-" * 50)
    
    db = SessionLocal()
    try:
        # Execute expiration service
        result = DocumentExpirationService.expire_documents(db)
        
        print("\n✅ Service executed successfully!")
        print(f"Total found: {result['total_found']}")
        print(f"Expired count: {result['expired_count']}")
        print(f"Already expired: {result['already_expired']}")
        print(f"Timestamp: {result['timestamp']}")
        
        return result
        
    except Exception as e:
        print(f"\n❌ Service failed with error: {str(e)}")
        import traceback
        traceback.print_exc()
        return None
        
    finally:
        db.close()
        print("\n✅ Database session closed")

if __name__ == "__main__":
    test_service()

