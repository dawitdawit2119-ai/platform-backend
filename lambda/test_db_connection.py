"""
Test database connection before running Lambda tests.

This script verifies that database credentials are correct and connection works.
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
    print("❌ No .env file found!")
    print("   Create .env file in project root with database credentials.")
    sys.exit(1)

from src.core.db.session import SessionLocal, engine
from sqlalchemy import text

def test_connection():
    """Test database connection."""
    print("🔌 Testing database connection...")
    print("-" * 50)
    
    # Check environment variables
    required_vars = ["DB_HOST", "DB_NAME", "DB_USERNAME", "DB_PASSWORD"]
    missing = [var for var in required_vars if not os.getenv(var)]
    
    if missing:
        print(f"❌ Missing environment variables: {', '.join(missing)}")
        return False
    
    print(f"✅ Environment variables found:")
    print(f"   DB_HOST: {os.getenv('DB_HOST')}")
    print(f"   DB_NAME: {os.getenv('DB_NAME')}")
    print(f"   DB_USERNAME: {os.getenv('DB_USERNAME')}")
    print(f"   DB_PORT: {os.getenv('DB_PORT', '5432')}")
    
    # Test connection
    db = SessionLocal()
    try:
        # Simple query to test connection
        result = db.execute(text("SELECT 1 as test"))
        test_value = result.scalar()
        
        if test_value == 1:
            print("\n✅ Database connection successful!")
            
            # Test document table exists
            try:
                result = db.execute(text("""
                    SELECT column_name, data_type 
                    FROM information_schema.columns 
                    WHERE table_name = 'document' 
                    AND column_name IN ('expired_at', 'rejection_reason')
                """))
                columns = result.fetchall()
                
                if len(columns) == 2:
                    print("✅ Required columns found in 'document' table:")
                    for col in columns:
                        print(f"   - {col[0]} ({col[1]})")
                else:
                    print("⚠️  Warning: Some required columns missing!")
                    print("   Run: python -m alembic upgrade heads")
                    
            except Exception as e:
                print(f"⚠️  Could not verify table structure: {e}")
            
            return True
            
        else:
            print("❌ Database connection test failed!")
            return False
            
    except Exception as e:
        print(f"\n❌ Database connection failed: {str(e)}")
        print("\nTroubleshooting:")
        print("1. Check database is running")
        print("2. Verify credentials in .env file")
        print("3. Check network/firewall settings")
        print("4. Verify DB_PORT is correct")
        return False
        
    finally:
        db.close()

if __name__ == "__main__":
    success = test_connection()
    sys.exit(0 if success else 1)

