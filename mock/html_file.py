

from datetime import datetime


def build_telebirr_payment_html(payment_id, payment_info):
    
    return f"""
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
            
            <div class="amount">ETB {payment_info['totalAmount']}</div>
            <div class="subject">{payment_info['title']}</div>
            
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
                            Amount: ETB {payment_info['totalAmount']}<br>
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