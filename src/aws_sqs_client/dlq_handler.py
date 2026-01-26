from datetime import datetime
from typing import Any, Dict
import logging

from src.aws_sqs_client.sqs_client import SQSClient

logger = logging.getLogger(__name__)

class DLQHandler:
    """Dead Letter Queue handler for failed messages"""
    
    def __init__(self, sqs_client: SQSClient, dlq_url: str):
        self.sqs_client = sqs_client
        self.dlq_url = dlq_url
        
    async def move_to_dlq(
        self, 
        message_body: Dict[str, Any], 
        error_info: Dict[str, Any]
    ):
        """Move failed message to DLQ"""
        dlq_message = {
            "original_message": message_body,
            "error": error_info,
            "moved_at": datetime.utcnow().isoformat(),
            "retry_count": error_info.get("retry_count", 0)
        }
        
        try:
            await self.sqs_client.publish_message(
                message_body=dlq_message,
                delay_seconds=0
            )
            logger.info(f"Moved failed message to DLQ")
            return True
        except Exception as e:
            logger.error(f"Failed to move to DLQ: {e}")
            return False