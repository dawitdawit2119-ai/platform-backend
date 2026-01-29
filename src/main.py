import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
from typing import Any, Dict

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles

from src.aws_sqs_client.schema import SQSMessageConsume
from src.aws_sqs_client.sqs_client import SQSClient, SQSMessage
from src.aws_sqs_client.sqs_processor import SQSProcessor
from src.core.db.migrations import run_migrations
from src.core.db.session import SessionLocal
from src.core.exception.database_exceptions import DatabaseException
from src.middlewares.request_logging import RequestLoggingMiddleware
from src.middlewares.security_headers import SecurityHeadersMiddleware
from src.api.router import api_router
from src.core.exceptions import (
    CustomHTTPException,
    database_exception_handler,
    http_exception_handler,
    validation_exception_handler,
    custom_exception_handler,
    unhandled_exception_handler,
)
from src.core.settings.env import Environment
from src.core.settings.settings import settings
from src.middlewares.request_logging import RequestLoggingMiddleware
from src.middlewares.security_headers import SecurityHeadersMiddleware
from src.services.on_start import register_admin
from src.services.payment import PaymentService
from src.services.payment_fulfillment_service import PaymentFulfillmentService

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Run database migrations during application startup.
    Note: For asynchronous engines, you need specific async handling in env.py.
    """    
    run_migrations()
    db = SessionLocal()
    try:
        register_admin(db)
    finally:
        db.close()

        # Start background processor
    sqs_client = SQSClient()
    await sqs_client.connect()
    
    # async def message_handler(message: SQSMessageConsume) -> Dict[str, Any]:
    #     """Your message processing logic"""
    #     print(f"Processing message: {message}")
    #     # Your business logic here
    #     return {"status": "processed", "message": message}

    async def message_handler(message: str) -> Dict[str, Any]:
        """Changed signature - now accepts SQSMessageConsume"""
        # Access structured message properties

        sqs_message: SQSMessageConsume = SQSMessageConsume(**json.loads(message))
        
        payment_service: PaymentService = PaymentService()
        fulfillment_service = PaymentFulfillmentService()

        payment = payment_service.update_payment_status(request=sqs_message)
        if payment:
            fulfillment_service.start_ship_items(payment)
        # Your processing logic here
        return {
            "success": True,
            "message_id": sqs_message.shi,
            "should_delete": True
        }
    
    global _processor
    _processor = SQSProcessor(sqs_client, message_handler)
    
    # Start consumer in background
    consumer_task = asyncio.create_task(_processor.start_consuming())
    
    yield
    # Code after yield runs during application shutdown (optional)

    # Shutdown
    # logger.info("Shutting down...")
    if _processor:
        await _processor.stop()
    consumer_task.cancel()
    await sqs_client.close()

app = FastAPI(
    title="Platform Backend API",
    description="Platform Backend API",
    version="1.0.0",
    lifespan=lifespan
)


# if use_local_swagger:
#     app.mount("/static/swagger", StaticFiles(directory=SWAGGER_DIR), name="swagger")
if settings.env in (Environment.DEV, Environment.LOCAL):
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "https://dev-transporter.wetruck.ai",
            "https://dev-shipper.wetruck.ai",
            "https://dev-driver.wetruck.ai",
            "https://dev-bd.wetruck.ai",
            "http://dev.web.wetruck.ai:8991",
            "http://dev.web.wetruck.ai:8992",
            "http://dev.web.wetruck.ai:8993",
            "http://dev.web.wetruck.ai:8994",
            "http://localhost:8991",
            "http://dev.web.wetruck.ai:8991",
            "http://127.0.0.1:8000",
            "http://localhost:8992",
            "http://localhost:8993",
            "http://localhost:8994",
            "http://localhost:5173",
            "http://localhost:3000",      # ✅ Add this - Next.js dev server
            "http://127.0.0.1:3000",
            "http://localhost:3001",      # ✅ Add this - Next.js dev server
            "http://127.0.0.1:3001",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Captcha-Id"],  # Expose custom header for CAPTCHA
    )

elif settings.env == Environment.PROD:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "https://transporter.wetruck.ai",
            "https://shipper.wetruck.ai",
            "https://driver.wetruck.ai",
            "https://bd.wetruck.ai",
            "https://www.wetruck.ai",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Captcha-Id"],  # Expose custom header for CAPTCHA
    )

else:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "https://www.wetruck.ai",
            "http://dev.web.wetruck.ai",
            "http://dev.web.wetruck.ai:8991",
            "http://dev.web.wetruck.ai:3000",
            "http://localhost:8991",
            "http://localhost:8992",
            "http://localhost:8993",
            "http://localhost:3000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Captcha-Id"],  # Expose custom header for CAPTCHA
    )

# -------------------------
# Middleware
# -------------------------

# Logs method, path, IP, status code
app.add_middleware(RequestLoggingMiddleware)

app.add_middleware(GZipMiddleware, minimum_size=1000)
app.add_middleware(SecurityHeadersMiddleware)

# -------------------------
# Global Exception Handlers
# -------------------------
# Register specific handlers first, then generic ones
# FastAPI matches handlers in reverse order (last registered = first checked)
app.add_exception_handler(CustomHTTPException, custom_exception_handler)
app.add_exception_handler(RequestValidationError, validation_exception_handler)
app.add_exception_handler(HTTPException, http_exception_handler)
# DatabaseException must be registered before Exception to be matched first
app.add_exception_handler(
    DatabaseException,
    database_exception_handler,
)
app.add_exception_handler(Exception, unhandled_exception_handler)
# -------------------------
# Routes
# -------------------------
app.include_router(api_router)
