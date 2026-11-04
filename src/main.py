from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import src.load_secrets

import asyncio
import base64
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
from typing import Any, Dict
from fastapi import FastAPI, HTTPException, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.openapi.docs import get_swagger_ui_html, get_redoc_html
from fastapi.security import HTTPBasic, HTTPBasicCredentials
import secrets
from mangum import Mangum

from src.aws_sqs_client.schema import SQSMessageConsume
from src.aws_sqs_client.sqs_client import SQSClient, SQSMessage
from src.aws_sqs_client.sqs_processor import SQSProcessor
from src.core.db.migrations import run_migrations
from src.core.db.session import SessionLocal
from src.core.exception.database_exceptions import DatabaseException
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
from src.otel_setup import init_tracer_provider, instrument_fastapi_app



@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Run database migrations during application startup.
    Note: For asynchronous engines, you need specific async handling in env.py.
    """    
    # Skip migrations on Lambda cold start to avoid connection exhaustion
    # Migrations should be run manually via script or separate migration Lambda
    # Only run migrations in non-Lambda environments (local dev, ECS, etc.)
    if not os.environ.get('AWS_LAMBDA_FUNCTION_NAME'):
        run_migrations()
    else:
        import logging
        logger = logging.getLogger(__name__)
        logger.info("Skipping migrations on Lambda cold start (run manually via scripts/run-migrations-dev.sh)")
    
    # Register admin user
    db = SessionLocal()
    try:
        register_admin(db)
    finally:
        db.close()

    if settings.s3_auto_create_bucket:
        try:
            from src.services.s3_service import S3FileService
            S3FileService().ensure_bucket()
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Could not create the storage bucket")

    # Job consumers. With QUEUE_BACKEND=postgres jobs run in `python -m src.worker` (or in this
    # process with RUN_EMBEDDED_WORKER=true for local development). With SQS, a local consumer
    # runs when NOT in Lambda (rest-backend uses the job-handler Lambda for SQS).
    _processor = None
    consumer_task = None
    sqs_client = None
    embedded_worker = None
    embedded_worker_task = None
    if settings.queue_backend == "postgres" and settings.run_embedded_worker:
        from src.worker import Worker
        embedded_worker = Worker()
        embedded_worker_task = asyncio.create_task(embedded_worker.run())
    elif settings.queue_backend == "sqs" and not os.environ.get('AWS_LAMBDA_FUNCTION_NAME'):
        sqs_client = SQSClient()
        await sqs_client.connect()

        async def message_handler(message: Any) -> Dict[str, Any]:
            """
            Local SQS consumer: dispatch by job_type via JOB_REGISTRY, same as the
            job-handler Lambda (src/job_handler.py). Raising leaves the message on the
            queue for redelivery; jobs are expected to be idempotent.
            """
            import logging
            from src.jobs import JOB_REGISTRY

            _log = logging.getLogger(__name__)

            body = message
            # SQSClient.receive_messages already json-decodes the body; legacy publishers
            # double-encoded it, so decode until we get a dict.
            for _ in range(2):
                if isinstance(body, (str, bytes)):
                    body = json.loads(body)
            if not isinstance(body, dict):
                _log.error("Unsupported SQS message body: %r", message)
                return {"success": False, "should_delete": True}

            job_type = body.get("job_type")
            job_cls = JOB_REGISTRY.get(job_type)
            if not job_cls:
                _log.error("Unknown job type: %s", job_type)
                return {"success": False, "job_type": job_type, "should_delete": True}

            await job_cls().run(body.get("payload") or {})
            return {"success": True, "job_type": job_type, "should_delete": True}

        _processor = SQSProcessor(sqs_client, message_handler)
        consumer_task = asyncio.create_task(_processor.start_consuming())

    yield
    # Code after yield runs during application shutdown (optional)

    if embedded_worker:
        embedded_worker.stop()
        await embedded_worker_task

    # Shutdown SQS consumer if it was started
    if _processor and sqs_client:
        await _processor.stop()
        if consumer_task:
            consumer_task.cancel()
        await sqs_client.close()

otel_tracer_provider = init_tracer_provider()

app = FastAPI(
    title="Platform Backend API",
    description="Platform Backend API",
    version="1.0.0",
    lifespan=lifespan,  # Enable migrations on startup
    docs_url=None,
    redoc_url=None,
    openapi_url=None
)

instrument_fastapi_app(app)


# Get current working directory
BASE_DIR = Path(__file__).resolve().parent

# Mount the static directory to serve static files
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

@app.get("/pay/")
@app.get("/pay/index.html")
async def serve_payment_bridge():
    """Serve the payment bridge HTML file"""
    file_path = BASE_DIR / "static" / "index.html"
    if file_path.is_file():
        return FileResponse(file_path)
    return {"error": "File not found"}






# Lambda handler
# Initialize Mangum globally
# Mangum 0.21.0 handles binary content by default (everything not in text_mime_types)
# Configure text MIME types explicitly to ensure binary support for other types
handler = Mangum(
    app,
    text_mime_types=[
        "text/plain",
        "text/html",
        "text/css",
        "text/javascript",
        "application/json",
        "application/xml",
        "application/x-www-form-urlencoded",
    ]
)

# ============================================================================
# Middleware for Basic Auth (Simpler approach)
# ============================================================================

@app.middleware("http")
async def basic_auth_middleware(request: Request, call_next):
    #Middleware to handle Basic Authentication for Swagger endpoints
    # Only protect Swagger endpoints when enabled
    if settings.env != Environment.LOCAL and request.url.path in ["/docs", "/redoc", "/openapi.json"]:
        # Check for Authorization header
        auth_header = request.headers.get("Authorization")
        
        if not auth_header or not auth_header.startswith("Basic "):
            # Return 401 with WWW-Authenticate header
            return Response(
                content="Authentication required",
                status_code=401,
                headers={
                    "WWW-Authenticate": 'Basic realm="Swagger UI"',
                    "Cache-Control": "no-cache, no-store, must-revalidate",
                    "Pragma": "no-cache",
                    "Expires": "0"
                }
            )
        
        # Extract and verify credentials
        try:
            encoded_credentials = auth_header.split(" ")[1]
            decoded_credentials = base64.b64decode(encoded_credentials).decode("utf-8")
            username, password = decoded_credentials.split(":", 1)
            
            correct_username = secrets.compare_digest(username, settings.swagger_username)
            correct_password = secrets.compare_digest(password, settings.swagger_password)
            
            if not (correct_username and correct_password):
                return Response(
                    content="Invalid credentials",
                    status_code=401,
                    headers={
                        "WWW-Authenticate": 'Basic realm="Swagger UI"',
                        "Cache-Control": "no-cache, no-store, must-revalidate"
                    }
                )
        except Exception:
            return Response(
                content="Invalid authentication",
                status_code=401,
                headers={
                    "WWW-Authenticate": 'Basic realm="Swagger UI"',
                    "Cache-Control": "no-cache, no-store, must-revalidate"
                }
            )
    
    return await call_next(request)


# ============================================================================
# Swagger Documentation Endpoints
# ============================================================================

@app.get("/docs", include_in_schema=False)
async def get_swagger_ui():
    """Swagger UI (protected by middleware)"""
    return get_swagger_ui_html(
        openapi_url="/openapi.json",
        title="Platform Backend API - Swagger UI",
        swagger_js_url="https://unpkg.com/swagger-ui-dist@5.9.0/swagger-ui-bundle.js",
        swagger_css_url="https://unpkg.com/swagger-ui-dist@5.9.0/swagger-ui.css",
    )

@app.get("/redoc", include_in_schema=False)
async def get_redoc_ui():
    """ReDoc UI (protected by middleware)"""
    return get_redoc_html(
        openapi_url="/openapi.json",
        title="Platform Backend API - ReDoc",
        redoc_js_url="https://unpkg.com/redoc@next/bundles/redoc.standalone.js",
    )

def custom_openapi():
    """Generate OpenAPI schema"""
    if app.openapi_schema:
        return app.openapi_schema
    
    # Generate the base schema
    openapi_schema = get_openapi(
        title="Platform Backend API",
        version="1.0.0",
        description="Platform Backend API Documentation",
        routes=app.routes,
    )
    
    # Add Bearer token security scheme for API endpoints
    openapi_schema.setdefault("components", {}).setdefault("securitySchemes", {})
    openapi_schema["components"]["securitySchemes"]["Bearer"] = {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "JWT",
    }
    
    # Apply security globally
    openapi_schema["security"] = [{"Bearer": []}]
    
    app.openapi_schema = openapi_schema
    return app.openapi_schema

app.openapi = custom_openapi

@app.get("/openapi.json", include_in_schema=False)
async def get_openapi_json():
    """OpenAPI JSON (protected by middleware)"""
    return app.openapi()

# ============================================================================
# Other Middleware
# ============================================================================








# Configure CORS middleware
if settings.env == Environment.LOCAL and settings.should_allow_all_origins():
    # Local development only: allow all origins using regex.
    # Never combine a wildcard with allow_credentials outside LOCAL.
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r".*",  # Allow all origins
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        # Headers the frontend must read: captcha id, throttling, download filenames, bank batch checks
        expose_headers=["X-Captcha-Id", "Retry-After", "Content-Disposition", "X-Batch-Sha256", "X-Download-Count"],
    )
else:
    # For production, use specific allowed origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.get_cors_origins(),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        # Headers the frontend must read: captcha id, throttling, download filenames, bank batch checks
        expose_headers=["X-Captcha-Id", "Retry-After", "Content-Disposition", "X-Batch-Sha256", "X-Download-Count"],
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
