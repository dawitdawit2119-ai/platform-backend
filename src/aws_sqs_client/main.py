# main.py
from datetime import datetime
from fastapi import FastAPI, Depends, BackgroundTasks
from contextlib import asynccontextmanager
from typing import Dict, Any, List
import asyncio
import logging
from src.aws_sqs_client.dependencies import get_sqs_client
from src.aws_sqs_client import sqs_settings
from src.aws_sqs_client.sqs_client import SQSClient
from src.aws_sqs_client.sqs_processor import SQSProcessor

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Store processor instance
_processor = None

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Lifespan context manager for background tasks"""
    # Startup
    logger.info("Starting up...")
    
    # Start background processor
    sqs_client = SQSClient()
    await sqs_client.connect()
    
    async def message_handler(message: Dict[str, Any]) -> Dict[str, Any]:
        """Your message processing logic"""
        logger.info(f"Processing message: {message}")
        # Your business logic here
        return {"status": "processed", "message": message}
    
    global _processor
    _processor = SQSProcessor(sqs_client, message_handler)
    
    # Start consumer in background
    consumer_task = asyncio.create_task(_processor.start_consuming())
    
    yield
    
    # Shutdown
    logger.info("Shutting down...")
    if _processor:
        await _processor.stop()
    consumer_task.cancel()
    await sqs_client.close()

app = FastAPI(lifespan=lifespan)

@app.post("/publish")
async def publish_job(
    job_data: Dict[str, Any],
    background_tasks: BackgroundTasks,
    sqs_client: SQSClient = Depends(get_sqs_client)
):
    """Publish job to SQS"""
    try:
        # Add metadata
        message = {
            "data": job_data,
            "published_at": datetime.utcnow().isoformat(),
            "source": "fastapi"
        }
        
        # Optional: Add message attributes for filtering
        message_attributes = {
            "JobType": {
                "StringValue": job_data.get("type", "default"),
                "DataType": "String"
            }
        }
        
        result = await sqs_client.publish_message(
            message_body=message,
            message_attributes=message_attributes
        )
        
        return {
            "success": True,
            "message_id": result["message_id"],
            "status": "queued"
        }
        
    except Exception as e:
        logger.error(f"Failed to publish job: {e}")
        return {"success": False, "error": str(e)}

@app.post("/publish-batch")
async def publish_batch_jobs(
    jobs: List[Dict[str, Any]],
    sqs_client: SQSClient = Depends(get_sqs_client)
):
    """Publish batch of jobs"""
    messages = []
    for job in jobs:
        messages.append({
            "data": job,
            "published_at": datetime.utcnow().isoformat()
        })
        
    result = await sqs_client.publish_batch(messages)
    return result

@app.get("/queue-status")
async def get_queue_status(
    sqs_client: SQSClient = Depends(get_sqs_client)
):
    """Get queue attributes"""
    # You can extend this to get queue metrics
    return {
        "queue_url": sqs_settings.SQS_QUEUE_URL,
        "queue_name": sqs_settings.SQS_QUEUE_NAME
    }

# Health check endpoint
@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "sqs-worker"}