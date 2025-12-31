"""
Local testing script for document expiration Lambda handler.

Run this to test the handler locally before deploying to AWS.
"""
import os
import sys
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

# Set environment variables if .env exists
from dotenv import load_dotenv
env_path = project_root / ".env"
if env_path.exists():
    load_dotenv(env_path)
    print(f"✅ Loaded environment from {env_path}")
else:
    print("⚠️  No .env file found. Make sure database credentials are set.")

from src.lambda_handlers.document_expiration_handler import lambda_handler

def test_handler():
    """Test the Lambda handler locally."""
    print("🧪 Testing document expiration Lambda handler...")
    print("-" * 50)
    
    # Mock event and context
    event = {
        "source": "aws.events",
        "detail-type": "Scheduled Event",
        "time": "2025-01-01T00:00:00Z"
    }
    
    class MockContext:
        function_name = "document-expiration-cron-job"
        function_version = "$LATEST"
        invoked_function_arn = "arn:aws:lambda:us-east-1:123456789012:function:document-expiration-cron-job"
        memory_limit_in_mb = 512
        aws_request_id = "test-request-id"
    
    context = MockContext()
    
    try:
        result = lambda_handler(event, context)
        print("\n✅ Handler executed successfully!")
        print(f"Status Code: {result['statusCode']}")
        print(f"Response: {result['body']}")
        return result
    except Exception as e:
        print(f"\n❌ Handler failed with error: {str(e)}")
        import traceback
        traceback.print_exc()
        return None

if __name__ == "__main__":
    test_handler()

