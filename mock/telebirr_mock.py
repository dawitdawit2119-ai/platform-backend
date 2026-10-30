# main.py
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Header, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel
from typing import Optional
import uuid
import time
import base64
import json
from datetime import datetime
import hashlib

from mock.html_file import build_telebirr_payment_html
from src.aws_sqs_client.dependencies import get_sqs_client
from src.aws_sqs_client.sqs_client import SQSClient
from src.core.settings.settings import settings

router = APIRouter()

# Mock database for storing payment states
mock_payments = {}

# Mock authorization token
MOCK_AUTH_TOKEN = "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6Ik1vY2sgVXNlciIsImlhdCI6MTUxNjIzOTAyMn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"

# Request Models
class CreateOrderRequest(BaseModel):
    title: str
    amount: str
    shipment_id: str

class PaymentCallback(BaseModel):
    paymentId: str
    status: str

# Helper functions
def generate_nonce(length: int = 32) -> str:
    import random
    import string
    return ''.join(random.choice(string.ascii_letters + string.digits) for _ in range(length))

def generate_prepay_id() -> str:
    return f"prepay_{uuid.uuid4().hex[:20]}"

def generate_mock_signature() -> str:
    # Generate a mock base64 signature
    mock_data = f"mock_signature_{uuid.uuid4().hex}"
    return base64.b64encode(mock_data.encode()).decode()

# Step 2: POST /api/v1/telebirr/createOrder endpoint
@router.post("/createOrder/")
async def create_order(request: CreateOrderRequest):
    
    # Generate mock payment data
    timestamp = int(time.time())
    prepay_id = request.shipment_id
    
    # Store payment info
    mock_payments[prepay_id] = {
        "status": "pending",
        "totalAmount": request.amount,
        "title": request.title,
        "deviceid": "request.deviceid",
        "created_at": timestamp,
        "callback_url": "request.notifyUrl",
        "outTradeNo":"outTradeNo"
    }
    
    # Generate payment URL with mock parameters
    payment_url = (
        f"https://developerportal.ethiotelebirr.et:38443/payment/web/h5/paygate?"
        f"appid=1450678780160005&merch_code=817540&nonce_str={generate_nonce()}&"
        f"prepay_id={prepay_id}&timestamp={timestamp}&sign_type=SHA256WithRSA&"
        f"sign={generate_mock_signature()}&version=1.0&trade_type=Checkout"
    )
    
    return {
        "code": 200,
        "msg": "ok",
        "data": {
            "paymentUrl": f"{settings.base_url}/api/v1/telebirr/mock-payment/{prepay_id}",
            "originalPaymentUrl": payment_url,
            "prepayId": prepay_id,
            "outTradeNo": "request.outTradeNo"
        }
    }

# Mock payment page with QR code and Pay button
@router.get("/mock-payment/{payment_id}")
async def mock_payment_page(payment_id: str):
    payment_info = mock_payments.get(payment_id)
    if not payment_info:
        raise HTTPException(status_code=404, detail="Payment not found")
    return HTMLResponse(content=build_telebirr_payment_html(payment_info=payment_info, payment_id=payment_id))

# Endpoint to process payment (called by the mock payment page)
@router.post("/processPayment/{payment_id}")
async def process_payment(payment_id: str, sqs_client: SQSClient = Depends(get_sqs_client)):
    if payment_id not in mock_payments:
        raise HTTPException(status_code=404, detail="Payment not found")
    
    ### PUBLISH TO SQS
    # job_data = { "payment_id": payment_id}
    # message = {
    #     "data": job_data,
    #     "published_at": datetime.utcnow().isoformat(),
    #     "source": "fastapi"
    # }
    
    # # Optional: Add message attributes for filtering
    # message_attributes = {
    #     "JobType": {
    #         "StringValue": job_data.get("type", "default"),
    #         "DataType": "String"
    #     }
    # }
    
    # Publish a dict: SQSClient.publish_message json-encodes it. (Pre-encoding it here made the
    # body a JSON string inside JSON, which the job-handler Lambda could not parse.)
    # The dispatch_shipment job marks the payment paid, starts the ship items and sends the
    # payment emails. It is idempotent, so redeliveries are safe.
    body = {"job_type": "dispatch_shipment", "payload": {"shipment_id": str(payment_id)}}

    result = await sqs_client.publish_message(
        message_body=body
    )
    
    print(f"PUBLISH RESULT = {result}")

    ###
    # Update payment status
    mock_payments[payment_id]["status"] = "completed"
    mock_payments[payment_id]["completed_at"] = int(time.time())
    
    # Print to console (simulating backend print)
    print(f"\n{'='*60}")
    print("💰 PAYMENT COMPLETED - BACKEND NOTIFICATION")
    print(f"{'='*60}")
    print(f"Payment ID: {payment_id}")
    print(f"Order ID: {mock_payments[payment_id]['outTradeNo']}")
    print(f"Amount: ETB {mock_payments[payment_id]['totalAmount']}")
    print(f"Subject: {mock_payments[payment_id]['title']}")
    print(f"Device ID: {mock_payments[payment_id]['deviceid']}")
    print(f"Status: PAID")
    print(f"Timestamp: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"{'='*60}\n")
    
    # If callback URL exists, simulate callback
    callback_url = mock_payments[payment_id].get("callback_url")
    if callback_url:
        print(f"[MOCK] Would send callback to: {callback_url}")
    


    return {
        "code": 200,
        "msg": "Payment processed successfully",
        "data": {
            "paymentId": payment_id,
            "status": "completed",
            "transactionId": f"txn_{uuid.uuid4().hex[:16]}"
        }
    }

# Check payment status
@router.get("/checkPayment/{payment_id}")
async def check_payment(payment_id: str):
    if payment_id not in mock_payments:
        raise HTTPException(status_code=404, detail="Payment not found")
    
    return {
        "code": 200,
        "msg": "ok",
        "data": mock_payments[payment_id]
    }

# Health check
@router.get("/")
async def health_check():
    return {
        "status": "running",
        "service": "Telebirr Mock API",
        "endpoints": {
            "create_order": "POST /api/v1/telebirr/createOrder",
            "mock_payment_page": "GET /mock-payment/{payment_id}",
            "process_payment": "POST /api/v1/telebirr/processPayment/{payment_id}",
            "check_payment": "GET /api/v1/telebirr/checkPayment/{payment_id}"
        }
    }

# if __name__ == "__main__":
#     import uvicorn
#     uvicorn.run(app, host="0.0.0.0", port=8000)