# Dev Environment Deployment Guide

## Overview

This document outlines the deployment process for the platform-backend to AWS Lambda in the development environment. It includes detailed code changes made to resolve deployment issues during PR #91, with before/after code examples and explanations of why each fix works.

## Environment Details

- **API Endpoint:** https://dev-api.wetruck.ai/api/v1
- **ECR Repository:** 577638353021.dkr.ecr.us-east-1.amazonaws.com/backend-dev
- **Lambda Functions:**
  - `rest-backend-dev` - REST API handler
  - `job-handler-dev` - SQS event processor
- **Region:** us-east-1
- **Secrets Manager Secret:** backend-dev

## Code Fixes Applied

This section documents the specific code changes made to resolve deployment issues. Each fix includes the actual code modifications with explanations.

### Fix 1: Load Secrets Before Settings Initialization

**File:** `src/main.py`

**Problem:** Settings module was initialized before environment variables were loaded from Secrets Manager, causing ValidationError.

**Solution:** Import `load_secrets` as the very first import statement, before any other imports that might trigger settings initialization.

**Code Change:**

```python
# BEFORE (incorrect order):
import asyncio
import os
# ... other imports
from src.core.settings.settings import settings

# AFTER (correct order):
import src.load_secrets  # Must be first - loads Secrets Manager before settings init

import asyncio
import os
# ... other imports
from src.core.settings.settings import settings
```

**Why This Works:** Python imports execute in order. By importing `load_secrets` first, the module's top-level code runs immediately, which calls `load_secrets_from_aws()` and populates `os.environ` before any other module can import and initialize `settings`.

---

### Fix 2: Skip AWS Credential Override in Lambda

**File:** `src/load_secrets.py`

**Problem:** Lambda functions were getting InvalidClientTokenId errors because AWS credentials from Secrets Manager were overriding the IAM role credentials.

**Solution:** Detect Lambda environment and skip setting AWS credentials from Secrets Manager.

**Code Change:**

```python
# BEFORE:
# Map secret keys to environment variable names that Settings expects
key_mapping = {
    'AWS_ACCESS_KEY_ID': 'AWS_ACCESS_KEY_ID',
    'AWS_SECRET_ACCESS_KEY': 'AWS_SECRET_ACCESS_KEY',
    # ... other mappings
}

# Set environment variables from secrets
for secret_key, env_key in key_mapping.items():
    if secret_key in secrets and env_key not in os.environ:
        os.environ[env_key] = str(value)

# AFTER:
# Map secret keys to environment variable names that Settings expects
key_mapping = {
    'AWS_ACCESS_KEY_ID': 'AWS_ACCESS_KEY_ID',
    'AWS_SECRET_ACCESS_KEY': 'AWS_SECRET_ACCESS_KEY',
    # ... other mappings
}

# In Lambda, never override AWS credentials - use IAM role to avoid InvalidClientTokenId
skip_keys = set()
if os.environ.get('AWS_LAMBDA_FUNCTION_NAME'):
    skip_keys = {'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY'}

# Set environment variables from secrets (only if not already set)
for secret_key, env_key in key_mapping.items():
    if secret_key in secrets and env_key not in skip_keys:
        value = secrets[secret_key]
        if value is not None and env_key not in os.environ:
            os.environ[env_key] = str(value)
```

**Why This Works:** Lambda functions authenticate using their IAM role, not static credentials. When `AWS_LAMBDA_FUNCTION_NAME` is present, we skip setting credentials from Secrets Manager, allowing Lambda to use its role credentials.

---

### Fix 3: Conditional SQS Consumer Startup

**File:** `src/main.py`

**Problem:** SQS consumer was starting in the REST Lambda function, causing errors and blocking HTTP request handling.

**Solution:** Only start SQS consumer when not running in Lambda environment.

**Code Change:**

```python
# BEFORE:
@asynccontextmanager
async def lifespan(app: FastAPI):
    run_migrations()
    db = SessionLocal()
    try:
        register_admin(db)
    finally:
        db.close()

    # Always start SQS consumer
    sqs_client = SQSClient()
    await sqs_client.connect()
    
    async def message_handler(message: str) -> Dict[str, Any]:
        # ... handler code
    
    _processor = SQSProcessor(sqs_client, message_handler)
    consumer_task = asyncio.create_task(_processor.start_consuming())
    
    yield
    
    await _processor.stop()
    consumer_task.cancel()
    await sqs_client.close()

# AFTER:
@asynccontextmanager
async def lifespan(app: FastAPI):
    run_migrations()
    db = SessionLocal()
    try:
        register_admin(db)
    finally:
        db.close()

    # SQS consumer: only run when NOT in Lambda (rest-backend uses job-handler Lambda for SQS)
    _processor = None
    consumer_task = None
    sqs_client = None
    if not os.environ.get('AWS_LAMBDA_FUNCTION_NAME'):
        sqs_client = SQSClient()
        await sqs_client.connect()

        async def message_handler(message: str) -> Dict[str, Any]:
            sqs_message: SQSMessageConsume = SQSMessageConsume(**json.loads(message))
            payment_service: PaymentService = PaymentService()
            fulfillment_service = PaymentFulfillmentService()
            payment = payment_service.update_payment_status(request=sqs_message)
            if payment:
                fulfillment_service.start_ship_items(payment)
            return {
                "success": True,
                "message_id": str(sqs_message.payload.shipment_id),
                "should_delete": True
            }

        _processor = SQSProcessor(sqs_client, message_handler)
        consumer_task = asyncio.create_task(_processor.start_consuming())

    yield

    if _processor and sqs_client:
        await _processor.stop()
        if consumer_task:
            consumer_task.cancel()
        await sqs_client.close()
```

**Why This Works:** Lambda functions are event-driven and should not run background processes. By checking for `AWS_LAMBDA_FUNCTION_NAME`, we ensure SQS processing only happens in traditional server environments. In Lambda, SQS events are handled by the dedicated `job-handler-dev` Lambda function.

---

### Fix 4: Create Job Handler Module

**File:** `src/job_handler.py` (new file)

**Problem:** The `job-handler-dev` Lambda was configured to use `src.job_handler.handler` but the module didn't exist.

**Solution:** Create a new module with a handler function that processes SQS events.

**Code Created:**

```python
"""
AWS Lambda handler for SQS-triggered job processing.
Invoked by SQS event source mapping - processes payment completion and ship item fulfillment.
"""
import json
from typing import Any, Dict

import src.load_secrets  # Must run first to load Secrets Manager config

from src.aws_sqs_client.schema import SQSMessageConsume
from src.services.payment import PaymentService
from src.services.payment_fulfillment_service import PaymentFulfillmentService


def handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """
    Process SQS events. Event format from SQS event source mapping:
    {"Records": [{"messageId": "...", "body": "{\"job_type\": \"...\", \"payload\": {...}}", ...}]}
    """
    records = event.get("Records", [])
    batch_item_failures = []

    for record in records:
        try:
            body = json.loads(record.get("body", "{}"))
            sqs_message = SQSMessageConsume(**body)

            payment_service = PaymentService()
            fulfillment_service = PaymentFulfillmentService()

            payment = payment_service.update_payment_status(request=sqs_message)
            if payment:
                fulfillment_service.start_ship_items(payment)
        except Exception as e:
            print(f"Error processing message {record.get('messageId', 'unknown')}: {e}")
            batch_item_failures.append({"itemIdentifier": record.get("messageId", "")})

    return {"batchItemFailures": batch_item_failures}
```

**Why This Works:** This handler matches the expected Lambda handler signature and processes SQS events in batches. Failed messages are reported in `batchItemFailures` so SQS can retry them.

---

### Fix 5: Use /tmp Directory for Lambda Uploads

**Files:** `src/api/endpoints/document.py`, `src/services/document.py`

**Problem:** Lambda filesystem is read-only except `/tmp`. Document uploads were failing because they tried to write to `uploads/documents`.

**Solution:** Detect Lambda environment and use `/tmp` directory for uploads.

**Code Change:**

```python
# BEFORE:
from pathlib import Path
UPLOAD_DIR = Path("uploads/documents")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

# AFTER:
import os
from pathlib import Path
UPLOAD_DIR = Path("/tmp/uploads/documents") if os.environ.get("AWS_LAMBDA_FUNCTION_NAME") else Path("uploads/documents")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
```

**Why This Works:** Lambda provides a writable `/tmp` directory with 512MB-10GB of space (depending on configuration). By checking `AWS_LAMBDA_FUNCTION_NAME`, we automatically use the correct path for each environment.

---

### Fix 6: CORS Origins String Parsing

**File:** `src/core/settings/settings.py`

**Problem:** Pydantic-settings couldn't parse comma-separated CORS origins from environment variables when using `List[str]` type.

**Solution:** Store CORS origins as a string and provide a parser method.

**Code Change:**

```python
# BEFORE:
from typing import List
cors_origins: List[str] = ["http://localhost:3000"]

# AFTER:
from typing import List
cors_origins: str = "http://localhost:3000"

def get_cors_origins(self) -> List[str]:
    """Return cors_origins as list (handles post-validator)."""
    o = self.cors_origins
    return o if isinstance(o, list) else [x.strip() for x in str(o).split(",") if x.strip()]
```

**Usage in main.py:**

```python
# BEFORE:
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,  # Would fail with comma-separated string
    # ...
)

# AFTER:
if settings.env in (Environment.DEV, Environment.LOCAL):
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r".*",  # Flexible for dev
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Captcha-Id"],
    )
else:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.get_cors_origins(),  # Parses comma-separated string
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Captcha-Id"],
    )
```

**Why This Works:** Pydantic-settings expects JSON format for `List[str]` from environment variables. By storing as `str` and parsing manually, we support both comma-separated strings (common in env vars) and JSON arrays.

---

### Fix 7: Create Dockerfile for Lambda

**File:** `Dockerfile` (new file)

**Problem:** PR #91 removed the Dockerfile, but Lambda container image deployment requires it.

**Solution:** Create a Dockerfile optimized for Lambda container images.

**Code Created:**

```dockerfile
# Use AWS Lambda Python 3.11 base image
FROM public.ecr.aws/lambda/python:3.11

# Set environment variables
ENV PYTHONUNBUFFERED=1

# Copy requirements file
COPY requirements.txt .

# Install dependencies (no need for PostgreSQL dev packages with psycopg2-binary)
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Set the Lambda handler (overridden by image_config for job-handler)
CMD ["src.main.handler"]
```

**Why This Works:** The AWS Lambda Python base image includes the Lambda runtime and handler interface. Using `psycopg2-binary` avoids needing PostgreSQL development libraries. The CMD can be overridden per Lambda function via `image_config.command`.

---

### Fix 8: Update Dependencies

**File:** `requirements.txt`

**Problem:** Missing dependencies and version conflicts prevented installation.

**Solution:** Add missing packages and resolve version conflicts.

**Key Changes:**

```python
# Added missing packages:
pwdlib[argon2]>=0.2.0
captcha>=0.7
httpx>=0.27.0

# Changed for Lambda compatibility:
psycopg2-binary==2.9.11  # Instead of psycopg2 (no dev libs needed)

# Relaxed version constraints to avoid conflicts:
boto3>=1.35.0,<1.40.62  # Instead of strict pin (allows aiobotocore compatibility)

# Removed strict pins that caused conflicts:
# botocore==... (removed)
# s3transfer==... (removed)
```

**Why This Works:** `psycopg2-binary` includes compiled binaries, avoiding the need for PostgreSQL development libraries in the Lambda container. Relaxed `boto3` version allows `aiobotocore` to resolve compatible versions automatically.

---

## Issue Report

### Issue Summary

During the deployment of PR #91 to the dev Lambda environment, multiple issues were identified that prevented the API from functioning correctly. The primary symptom was a 502 Bad Gateway error when accessing the dev API endpoint.

### Root Causes Identified

#### Issue 1: Settings Validation Error

**Symptom:** Application failed to start with ValidationError for missing required configuration fields.

**Root Cause:** The settings module was being imported and initialized before environment variables were loaded from AWS Secrets Manager. Since settings read from environment variables at import time, the secrets had not yet been populated.

**Resolution:** Modified `src/main.py` to import `src.load_secrets` as the very first import, before any other modules that might import settings. This ensures Secrets Manager values are loaded into the environment before settings initialization.

**Code Fix:** See Fix 1 in the "Code Fixes Applied" section above.

**Files Changed:**
- `src/main.py` - Added `import src.load_secrets` as first line

**Impact:** Critical - Without this fix, the application cannot start.

---

#### Issue 2: Invalid AWS Credentials Error

**Symptom:** Lambda functions encountered `InvalidClientTokenId` errors when attempting to call AWS services such as SQS or Secrets Manager.

**Root Cause:** The `load_secrets.py` module was overriding AWS credentials from Secrets Manager even when running in Lambda. Lambda functions use IAM roles for authentication, and overriding these credentials with potentially stale or incorrect values from Secrets Manager caused authentication failures.

**Resolution:** Modified `src/load_secrets.py` to skip setting `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` when the `AWS_LAMBDA_FUNCTION_NAME` environment variable is present, indicating the code is running in a Lambda environment.

**Code Fix:** See Fix 2 in the "Code Fixes Applied" section above.

**Files Changed:**
- `src/load_secrets.py` - Added conditional check to skip AWS credential override in Lambda

**Impact:** Critical - Without this fix, Lambda functions cannot authenticate to AWS services.

---

#### Issue 3: SQS Consumer Running in REST Lambda

**Symptom:** The REST API Lambda function attempted to start an SQS consumer process, causing errors and preventing proper HTTP request handling.

**Root Cause:** The `lifespan` function in `main.py` was starting an SQS consumer regardless of the execution environment. In Lambda, background processes are not appropriate, and SQS processing is handled by a separate Lambda function (`job-handler-dev`).

**Resolution:** Modified the `lifespan` function to only start the SQS consumer when `AWS_LAMBDA_FUNCTION_NAME` is not set, meaning the code is running in a traditional server environment rather than Lambda.

**Files Changed:**
- `src/main.py` - Added conditional check in lifespan function

**Impact:** High - This caused 502 errors and prevented the REST API from handling requests correctly.

---

#### Issue 4: Missing Dockerfile

**Symptom:** Docker build process failed because the Dockerfile was missing.

**Root Cause:** PR #91 removed the Dockerfile, but Lambda container image deployment requires a Dockerfile to build the image.

**Resolution:** Re-added the Dockerfile with appropriate configuration for Lambda container images.

**Code Fix:** See Fix 7 in the "Code Fixes Applied" section above.

**Files Changed:**
- `Dockerfile` - Created new Dockerfile for Lambda deployment

**Impact:** Critical - Without a Dockerfile, the Lambda container image cannot be built.

---

#### Issue 5: Missing Job Handler Module

**Symptom:** The `job-handler-dev` Lambda function failed to start because the handler module was missing.

**Root Cause:** The Terraform configuration specified `src.job_handler.handler` as the Lambda handler, but the `src/job_handler.py` file did not exist.

**Resolution:** Created `src/job_handler.py` with a handler function that processes SQS events for payment completion and shipment fulfillment.

**Code Fix:** See Fix 4 in the "Code Fixes Applied" section above.

**Files Changed:**
- `src/job_handler.py` - Created new file

**Impact:** Critical - The job handler Lambda cannot process SQS events without this module.

---

#### Issue 6: Lambda Read-Only Filesystem

**Symptom:** Document uploads failed with permission errors.

**Root Cause:** Lambda's filesystem is read-only except for the `/tmp` directory. The application was attempting to write to `uploads/documents` which is not writable in Lambda.

**Resolution:** Modified document upload paths to use `/tmp/uploads/documents` when running in Lambda, detected by the presence of `AWS_LAMBDA_FUNCTION_NAME` environment variable.

**Code Fix:** See Fix 5 in the "Code Fixes Applied" section above.

**Files Changed:**
- `src/api/endpoints/document.py` - Updated upload directory path
- `src/services/document.py` - Updated upload directory path

**Impact:** Medium - Document upload functionality would fail without this fix.

---

#### Issue 7: CORS Configuration Parsing

**Symptom:** CORS origins from environment variables failed to parse correctly.

**Root Cause:** Pydantic-settings expects JSON format for `List[str]` types when reading from environment variables. Comma-separated strings from environment variables were not being parsed correctly.

**Resolution:** Changed `cors_origins` field type from `List[str]` to `str` in the Settings class, and added a `get_cors_origins()` method to parse comma-separated values into a list when needed.

**Code Fix:** See Fix 6 in the "Code Fixes Applied" section above.

**Files Changed:**
- `src/core/settings/settings.py` - Changed cors_origins type and added parser method
- `src/main.py` - Updated CORS middleware configuration

**Impact:** Medium - CORS would fail, preventing frontend applications from accessing the API.

---

#### Issue 8: Dependency Conflicts and Missing Packages

**Symptom:** Application failed to start due to missing dependencies or version conflicts.

**Root Cause:** Several dependencies required by PR #91 were missing from requirements.txt, and there were version conflicts between boto3 and aiobotocore.

**Resolution:**
- Added missing packages: `pwdlib[argon2]>=0.2.0`, `captcha>=0.7`, `httpx>=0.27.0`
- Changed `psycopg2` to `psycopg2-binary==2.9.11` for Lambda compatibility
- Relaxed `boto3` version constraint to `>=1.35.0,<1.40.62` to avoid conflicts
- Removed strict pins for `botocore` and `s3transfer` to allow dependency resolution

**Code Fix:** See Fix 8 in the "Code Fixes Applied" section above.

**Files Changed:**
- `requirements.txt` - Updated dependencies

**Impact:** Critical - Application cannot start without correct dependencies.

---

#### Issue 9: SQS Message Payload Attribute Error

**Symptom:** SQS message processing failed with AttributeError.

**Root Cause:** Code referenced `sqs_message.shi` which does not exist. The correct attribute path is `sqs_message.payload.shipment_id`.

**Resolution:** Updated the message handler to use the correct attribute path.

**Files Changed:**
- `src/main.py` - Fixed attribute reference in message handler

**Impact:** Low - Only affects SQS message processing in non-Lambda environments.

---

## Deployment Process

### Prerequisites

- AWS CLI configured with appropriate credentials
- Docker installed and running
- Access to ECR repository: `577638353021.dkr.ecr.us-east-1.amazonaws.com/backend-dev`
- Access to Lambda functions: `rest-backend-dev` and `job-handler-dev`

### Step-by-Step Deployment

1. **Navigate to the platform-backend directory:**
   ```bash
   cd platform-backend
   ```

2. **Run the deployment script:**
   ```bash
   bash scripts/build-push-update-lambda-dev.sh
   ```

   This script will:
   - Build the Docker image
   - Tag it with the current git commit SHA (or 'dev' if not in a git repo)
   - Push the image to ECR
   - Update both Lambda functions with the new image
   - Wait for Lambda updates to complete

3. **Verify deployment:**
   - Check CloudWatch logs for both Lambda functions
   - Test the API endpoint: https://dev-api.wetruck.ai/api/v1/health (if available)
   - Monitor for any errors in the first few minutes after deployment

### Manual Deployment Steps

If you need to deploy manually:

1. **Login to ECR:**
   ```bash
   aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin 577638353021.dkr.ecr.us-east-1.amazonaws.com
   ```

2. **Build the image:**
   ```bash
   docker build -t backend-dev:$(git rev-parse --short HEAD) .
   ```

3. **Tag for ECR:**
   ```bash
   docker tag backend-dev:$(git rev-parse --short HEAD) 577638353021.dkr.ecr.us-east-1.amazonaws.com/backend-dev:$(git rev-parse --short HEAD)
   ```

4. **Push to ECR:**
   ```bash
   docker push 577638353021.dkr.ecr.us-east-1.amazonaws.com/backend-dev:$(git rev-parse --short HEAD)
   ```

5. **Update Lambda functions:**
   ```bash
   TAG=$(git rev-parse --short HEAD)
   aws lambda update-function-code \
     --function-name rest-backend-dev \
     --image-uri "577638353021.dkr.ecr.us-east-1.amazonaws.com/backend-dev:${TAG}"
   
   aws lambda update-function-code \
     --function-name job-handler-dev \
     --image-uri "577638353021.dkr.ecr.us-east-1.amazonaws.com/backend-dev:${TAG}"
   ```

## Required Environment Variables

The following environment variables must be set on both Lambda functions or available via Secrets Manager:

| Variable | Description | Example |
|----------|-------------|---------|
| ENV | Environment name | DEV |
| SECRET_NAME | Secrets Manager secret name | backend-dev |
| SQS_QUEUE_URL | SQS queue URL for job processing | https://sqs.us-east-1.amazonaws.com/.../job-queue-dev |
| SQS_QUEUE_NAME | SQS queue name | job-queue-dev |
| MAIL_USERNAME | Email server username | (from secret) |
| MAIL_PASSWORD | Email server password | (from secret) |
| MAIL_FROM | Email sender address | (from secret) |
| MAIL_PORT | Email server port | (from secret) |
| MAIL_SERVER | Email server hostname | (from secret) |
| SWAGGER_USERNAME | Swagger UI basic auth username | (from secret) |
| SWAGGER_PASSWORD | Swagger UI basic auth password | (from secret) |
| COMPANY_NAME | Company name for emails/documents | WeTruck |
| CORS_ORIGINS | Comma-separated list of allowed origins | http://localhost:3000,http://localhost:5173,https://dev-api.wetruck.ai |

Note: If the Lambda functions are in a VPC without a Secrets Manager VPC endpoint or NAT gateway, these values should be set directly as environment variables on the Lambda functions rather than relying on Secrets Manager.

## Verification Checklist

After deployment, verify the following:

- [ ] Both Lambda functions show "Success" status in AWS Console
- [ ] CloudWatch logs show application startup without errors
- [ ] API endpoint responds to health check requests
- [ ] No ValidationError messages in logs
- [ ] No InvalidClientTokenId errors in logs
- [ ] SQS consumer is not running in rest-backend-dev logs
- [ ] Document uploads work correctly (if tested)
- [ ] CORS headers are present in API responses

## Troubleshooting

### 502 Bad Gateway

If you encounter a 502 error after deployment:

1. Check CloudWatch logs for the `rest-backend-dev` Lambda function
2. Look for ValidationError, ImportError, or other startup errors
3. Verify that `import src.load_secrets` is the first line in `main.py`
4. Ensure all required environment variables are set
5. Verify the Docker image was built and pushed successfully

### InvalidClientTokenId Errors

If you see InvalidClientTokenId errors:

1. Verify that `load_secrets.py` skips setting AWS credentials when `AWS_LAMBDA_FUNCTION_NAME` is set
2. Check that the Lambda function has an IAM role attached
3. Verify the IAM role has permissions for the required AWS services

### SQS Consumer Errors

If you see SQS consumer errors in rest-backend-dev logs:

1. Verify that the SQS consumer only starts when `AWS_LAMBDA_FUNCTION_NAME` is not set
2. Check that `job-handler-dev` Lambda function exists and is configured correctly
3. Verify SQS queue permissions for the job-handler-dev Lambda

## Architecture Notes

The dev environment uses a two-Lambda architecture:

- **rest-backend-dev**: Handles HTTP requests via Application Load Balancer. This Lambda should not run background processes or SQS consumers.

- **job-handler-dev**: Processes SQS events for asynchronous job processing (payment completion, shipment fulfillment). This Lambda is triggered by SQS events, not HTTP requests.

This separation ensures that HTTP request handling is not blocked by background processing and allows for independent scaling of each component.

## Future Deployment Considerations

When deploying future changes, ensure:

- `import src.load_secrets` remains the first import in `main.py`
- CORS configuration uses `allow_origin_regex` for DEV/LOCAL environments
- `cors_origins` is stored as `str` with `get_cors_origins()` helper method
- Document upload paths use `/tmp` when `AWS_LAMBDA_FUNCTION_NAME` is set
- `job_handler.py` exists and is properly configured
- All required environment variables are set on Lambda functions
- `psycopg2-binary` is used instead of `psycopg2` in requirements.txt
- Required dependencies (`pwdlib`, `captcha`, `httpx`) are included in requirements.txt

## Contact and Support

For issues or questions regarding dev environment deployment, consult the CloudWatch logs and this documentation. If problems persist, review the PR91_DEPLOYMENT_CHANGES.md file for detailed technical information about each fix.

---

**Last Updated:** February 2, 2026  
**Deployment Status:** Active and Operational
