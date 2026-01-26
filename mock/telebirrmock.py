# main.py
from fastapi import FastAPI, HTTPException, Header, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel
from typing import Optional
import uuid
import time
import base64
import json
from datetime import datetime
import hashlib

app = FastAPI(title="Telebirr Mock API")

# Mock database for storing payment states
mock_payments = {}

# Mock authorization token
MOCK_AUTH_TOKEN = "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6Ik1vY2sgVXNlciIsImlhdCI6MTUxNjIzOTAyMn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"

# Request Models
class CreateOrderRequest(BaseModel):
    deviceid: str
    outTradeNo: str
    subject: str
    totalAmount: float
    notifyUrl: Optional[str] = None
    returnUrl: Optional[str] = None
    timeoutExpress: Optional[str] = "15m"
    body: Optional[str] = None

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
@app.post("/api/v1/telebirr/createOrder")
# async def create_order(request: CreateOrderRequest, authorization: Optional[str] = Header(None)):

async def create_order(request: CreateOrderRequest):
    # Check authorization header
    # if not authorization or authorization != MOCK_AUTH_TOKEN:
    #     raise HTTPException(
    #         status_code=401,
    #         detail={"code": 401, "msg": "Unauthorized: Invalid or missing token"}
    #     )
    
    # Generate mock payment data
    timestamp = int(time.time())
    nonce_str = generate_nonce(32)
    prepay_id = generate_prepay_id()
    
    # Store payment info
    mock_payments[prepay_id] = {
        "status": "pending",
        "outTradeNo": request.outTradeNo,
        "totalAmount": request.totalAmount,
        "subject": request.subject,
        "deviceid": request.deviceid,
        "created_at": timestamp,
        "callback_url": request.notifyUrl
    }
    
    # Generate payment URL with mock parameters
    payment_url = (
        f"https://developerportal.ethiotelebirr.et:38443/payment/web/h5/paygate?"
        f"appid=1450678780160005&merch_code=817540&nonce_str={nonce_str}&"
        f"prepay_id={prepay_id}&timestamp={timestamp}&sign_type=SHA256WithRSA&"
        f"sign={generate_mock_signature()}&version=1.0&trade_type=Checkout"
    )
    
    return {
        "code": 200,
        "msg": "ok",
        "data": {
            "paymentUrl": f"http://localhost:8000/mock-payment/{prepay_id}",
            "originalPaymentUrl": payment_url,
            "prepayId": prepay_id,
            "outTradeNo": request.outTradeNo
        }
    }

# Mock payment page with QR code and Pay button
@app.get("/mock-payment/{payment_id}")
async def mock_payment_page(payment_id: str):
    payment_info = mock_payments.get(payment_id)
    
    if not payment_info:
        raise HTTPException(status_code=404, detail="Payment not found")
    
    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>Telebirr Mock Payment</title>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>
            body {{
                font-family: Arial, sans-serif;
                max-width: 500px;
                margin: 40px auto;
                padding: 20px;
                text-align: center;
                background-color: #f5f5f5;
            }}
            .payment-card {{
                background: white;
                border-radius: 10px;
                padding: 30px;
                box-shadow: 0 2px 10px rgba(0,0,0,0.1);
            }}
            h1 {{
                color: #2c3e50;
                margin-bottom: 20px;
            }}
            .amount {{
                font-size: 36px;
                color: #27ae60;
                font-weight: bold;
                margin: 20px 0;
            }}
            .subject {{
                color: #7f8c8d;
                margin-bottom: 30px;
                font-size: 18px;
            }}
            .qr-code {{
                margin: 30px auto;
                padding: 20px;
                background: white;
                display: inline-block;
                border: 2px solid #eee;
                border-radius: 5px;
            }}
            .pay-button {{
                background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                color: white;
                border: none;
                padding: 15px 40px;
                font-size: 18px;
                border-radius: 50px;
                cursor: pointer;
                transition: transform 0.2s, box-shadow 0.2s;
                margin: 20px 0;
            }}
            .pay-button:hover {{
                transform: translateY(-2px);
                box-shadow: 0 5px 15px rgba(0,0,0,0.2);
            }}
            .payment-details {{
                text-align: left;
                background: #f8f9fa;
                padding: 15px;
                border-radius: 5px;
                margin: 20px 0;
                font-size: 14px;
            }}
            .status {{
                margin-top: 20px;
                padding: 10px;
                border-radius: 5px;
                display: none;
            }}
            .success {{
                background: #d4edda;
                color: #155724;
            }}
            .footer {{
                margin-top: 30px;
                color: #95a5a6;
                font-size: 12px;
            }}
        </style>
    </head>
    <body>
        <div class="payment-card">
            <h1>Telebirr Mock Payment</h1>
            
            <div class="amount">ETB {payment_info['totalAmount']:.2f}</div>
            <div class="subject">{payment_info['subject']}</div>
            
            <div class="payment-details">
                <strong>Payment Details:</strong><br>
                Order ID: {payment_info['outTradeNo']}<br>
                Payment ID: {payment_id}<br>
                Device ID: {payment_info['deviceid']}<br>
                Created: {datetime.fromtimestamp(payment_info['created_at']).strftime('%Y-%m-%d %H:%M:%S')}
            </div>
            
            <div class="qr-code">
                <div style="width: 200px; height: 200px; background: #eee; display: flex; align-items: center; justify-content: center;">
                    <div style="text-align: center;">
                        <div style="font-size: 60px;">💰</div>
                        <div>Mock QR Code</div>
                        <div style="font-size: 10px; margin-top: 10px;">Scan with Telebirr App</div>
                    </div>
                </div>
            </div>
            
            <button class="pay-button" onclick="processPayment()">
                Pay Now with Telebirr
            </button>
            
            <div id="paymentStatus" class="status"></div>
            
            <div class="footer">
                This is a mock payment interface for testing purposes only.<br>
                No real money will be transferred.
            </div>
        </div>
        
        <script>
            async function processPayment() {{
                const button = document.querySelector('.pay-button');
                const statusDiv = document.getElementById('paymentStatus');
                
                button.disabled = true;
                button.innerHTML = 'Processing...';
                
                try {{
                    // Simulate API call to backend
                    const response = await fetch('/api/v1/telebirr/processPayment/{payment_id}', {{
                        method: 'POST',
                        headers: {{
                            'Content-Type': 'application/json'
                        }}
                    }});
                    
                    const data = await response.json();
                    
                    if (data.code === 200) {{
                        statusDiv.className = 'status success';
                        statusDiv.innerHTML = `
                            <strong>✅ Payment Successful!</strong><br>
                            Transaction ID: {payment_id}<br>
                            Amount: ETB {payment_info['totalAmount']:.2f}<br>
                            Time: ${{new Date().toLocaleString()}}
                        `;
                        statusDiv.style.display = 'block';
                        
                        button.innerHTML = 'Payment Completed';
                        button.style.background = '#27ae60';
                        
                        // Simulate callback to merchant
                        simulateCallback('{payment_id}');
                        
                    }} else {{
                        statusDiv.className = 'status error';
                        statusDiv.innerHTML = 'Payment failed. Please try again.';
                        statusDiv.style.display = 'block';
                        button.innerHTML = 'Try Again';
                        button.disabled = false;
                    }}
                    
                }} catch (error) {{
                    console.error('Payment error:', error);
                    button.innerHTML = 'Error - Try Again';
                    button.disabled = false;
                }}
            }}
            
            function simulateCallback(paymentId) {{
                // Simulate callback to merchant's notifyUrl
                console.log('[MOCK] Simulating callback for payment:', paymentId);
                console.log('[MOCK] Payment status: SUCCESS');
                console.log('[MOCK] Printing to backend: PAYMENT_COMPLETED');
                
                // You can add an actual callback here if needed
                // fetch('{payment_info.get('callback_url', '')}', {{
                //     method: 'POST',
                //     body: JSON.stringify({{
                //         paymentId: paymentId,
                //         status: 'SUCCESS',
                //         outTradeNo: '{payment_info['outTradeNo']}',
                //         totalAmount: {payment_info['totalAmount']}
                //     }})
                // }});
            }}
        </script>
    </body>
    </html>
    """
    
    return HTMLResponse(content=html_content)

# Endpoint to process payment (called by the mock payment page)
@app.post("/api/v1/telebirr/processPayment/{payment_id}")
async def process_payment(payment_id: str):
    if payment_id not in mock_payments:
        raise HTTPException(status_code=404, detail="Payment not found")
    
    # Update payment status
    mock_payments[payment_id]["status"] = "completed"
    mock_payments[payment_id]["completed_at"] = int(time.time())
    
    # Print to console (simulating backend print)
    print(f"\n{'='*60}")
    print("💰 PAYMENT COMPLETED - BACKEND NOTIFICATION")
    print(f"{'='*60}")
    print(f"Payment ID: {payment_id}")
    print(f"Order ID: {mock_payments[payment_id]['outTradeNo']}")
    print(f"Amount: ETB {mock_payments[payment_id]['totalAmount']:.2f}")
    print(f"Subject: {mock_payments[payment_id]['subject']}")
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
@app.get("/api/v1/telebirr/checkPayment/{payment_id}")
async def check_payment(payment_id: str):
    if payment_id not in mock_payments:
        raise HTTPException(status_code=404, detail="Payment not found")
    
    return {
        "code": 200,
        "msg": "ok",
        "data": mock_payments[payment_id]
    }

# Health check
@app.get("/")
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

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)