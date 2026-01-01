
import json
import logging
import os
import sys
from datetime import datetime, timezone
from typing import Dict, Any

# Add the src directory to the path for Lambda
# sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from src.core.db.session import SessionLocal
from src.services.document_expiration_service import DocumentExpirationService

# Configure logging
logger = logging.getLogger()
logger.setLevel(logging.INFO)

#  aws lambda hanfler for document expiration,     accept event from the  eventbridge cron 
def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
   
    logger.info("Document expiration cron job started")
    print("document expiration cron job started")
    logger.info(f"Event: {json.dumps(event)}")
    
    db: SessionLocal = None
    try:
       
        db = SessionLocal()
        logger.info("Database session created")
        
        #  run expiration service 
        result = DocumentExpirationService.expire_documents(db)
        
        logger.info(f"Expiration job completed: {json.dumps(result)}")
        print(f"Expiration job completed: {json.dumps(result)}")
        return {
            "statusCode": 200,
            "body": json.dumps({
                "message": "Document expiration job completed successfully",
                "result": result
            })
        }
        
    except Exception as e:
        logger.error(f"Error in document expiration handler: {str(e)}", exc_info=True)
        
        return {
            "statusCode": 500,
            "body": json.dumps({
                "message": "Document expiration job failed",
                "error": str(e),
                "timestamp": datetime.now(timezone.utc).isoformat()
            })
        }
        
    finally:
        if db:
            db.close()
            logger.info("Database session closed")
