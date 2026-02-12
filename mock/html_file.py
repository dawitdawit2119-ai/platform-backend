

from datetime import datetime


def build_telebirr_payment_html(payment_id, payment_info):
    
    return f"""
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>Telebirr Payment Gateway</title>
        <style>
            :root {{
                --primary-color: #8BC34A; /* Telebirr Green */
                --secondary-color: #00A651;
                --text-color: #333333;
                --bg-color: #f4f6f8;
                --card-bg: #ffffff;
                --border-color: #e0e0e0;
            }}

            * {{
                box-sizing: border-box;
                margin: 0;
                padding: 0;
            }}

            body {{
                font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
                background-color: var(--bg-color);
                color: var(--text-color);
                display: flex;
                flex-direction: column;
                min-height: 100vh;
                align-items: center;
                justify-content: center;
            }}

            .header {{
                width: 100%;
                background-color: var(--card-bg);
                padding: 15px 0;
                box-shadow: 0 2px 4px rgba(0,0,0,0.05);
                display: flex;
                justify-content: center;
                align-items: center;
                margin-bottom: 20px;
                position: fixed;
                top: 0;
                z-index: 100;
            }}

            .logo-placeholder {{
                font-size: 24px;
                font-weight: bold;
                color: var(--secondary-color);
                letter-spacing: 1px;
            }}

            .container {{
                background-color: var(--card-bg);
                border-radius: 12px;
                box-shadow: 0 8px 24px rgba(0,0,0,0.08);

                width: 100%;
                max-width: 450px;
                padding: 40px;
                margin-top: 80px; /* Space for fixed header */
                text-align: center;
            }}

            h1 {{
                font-size: 22px;
                margin-bottom: 30px;
                color: #555;
                font-weight: 600;
            }}

            .merchant-info {{
                margin-bottom: 25px;
                padding-bottom: 25px;
                border-bottom: 1px solid var(--border-color);
            }}

            .merchant-name {{
                font-size: 16px;
                color: #777;
                margin-bottom: 8px;
            }}

            .amount-container {{
                margin-bottom: 10px;
            }}
            
            .currency {{
                font-size: 18px;
                vertical-align: top;
                margin-right: 4px;
                color: var(--text-color);
            }}

            .amount {{
                font-size: 42px;
                font-weight: 700;
                color: var(--text-color);
            }}

            .details-grid {{
                display: grid;
                grid-template-columns: 1fr 1fr;
                gap: 15px;
                text-align: left;
                margin-bottom: 30px;
                font-size: 14px;
            }}

            .label {{
                color: #888;
            }}

            .value {{
                font-weight: 500;
                text-align: right;
            }}

            .pay-btn {{
                background: linear-gradient(135deg, var(--primary-color), var(--secondary-color));
                color: white;
                border: none;
                border-radius: 8px;
                padding: 16px;
                font-size: 18px;
                font-weight: 600;
                width: 100%;
                cursor: pointer;
                transition: transform 0.2s, box-shadow 0.2s;
                margin-top: 10px;
                box-shadow: 0 4px 6px rgba(0, 166, 81, 0.2);
            }}

            .pay-btn:hover {{
                transform: translateY(-2px);
                box-shadow: 0 6px 12px rgba(0, 166, 81, 0.3);
            }}

            .pay-btn:active {{
                transform: translateY(0);
            }}
            
            .pay-btn:disabled {{
                background: #ccc;
                cursor: not-allowed;
                box-shadow: none;
                transform: none;
            }}

            .status-message {{
                margin-top: 20px;
                padding: 15px;
                border-radius: 8px;
                font-size: 14px;
                display: none;
            }}

            .status-success {{
                background-color: #e8f5e9;
                color: #2e7d32;
                border: 1px solid #c8e6c9;
            }}

            .status-error {{
                background-color: #ffebee;
                color: #c62828;
                border: 1px solid #ffcdd2;
            }}

            .footer-text {{
                margin-top: 30px;
                font-size: 12px;
                color: #aaa;
                line-height: 1.5;
            }}
            
            .spinner {{
                display: inline-block;
                width: 20px;
                height: 20px;
                border: 3px solid rgba(255,255,255,0.3);
                border-radius: 50%;
                border-top-color: #fff;
                animation: spin 1s ease-in-out infinite;
                margin-right: 10px;
                vertical-align: middle;
            }}

            @keyframes spin {{
                to {{ transform: rotate(360deg); }}
            }}
        </style>
    </head>
    <body>

        <header class="header">
            <div class="logo-placeholder">
                <img src="https://superapp.ethiomobilemoney.et:38443/static/img/right-banner.dc36378d.png" alt="Telebirr Logo" style="height: 40px; object-fit: contain;">
            </div>
        </header>

        <div class="container">
            <h1>Payment Confirmation</h1>

            <div class="merchant-info">
                <div class="merchant-name">{payment_info['title']}</div>
                <div class="amount-container">
                    <span class="currency">ETB</span>
                    <span class="amount">{payment_info['totalAmount']}</span>
                </div>
            </div>

            <div class="details-grid">
                <div class="label">Order ID</div>
                <div class="value">{payment_info['outTradeNo']}</div>
                
                <div class="label">Payment to</div>
                <div class="value">Platform Merchant</div>
                
                <div class="label">Date</div>
                <div class="value">{datetime.now().strftime('%b %d, %Y')}</div>
            </div>

            <button id="payButton" class="pay-btn" onclick="processPayment()">
                Confirm Payment
            </button>

            <div id="statusMessage" class="status-message"></div>

            <div class="footer-text">
                Secured by Telebirr Payment Gateway.<br>
                This is a secure mock payment environment for testing purposes.
            </div>
        </div>

        <script>
            async function processPayment() {{
                const button = document.getElementById('payButton');
                const statusDiv = document.getElementById('statusMessage');
                const originalText = button.innerHTML;
                
                // Disable button and show spinner
                button.disabled = true;
                button.innerHTML = '<span class="spinner"></span>Processing...';
                statusDiv.style.display = 'none';
                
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
                        // Success State
                        statusDiv.className = 'status-message status-success';
                        statusDiv.innerHTML = `
                            <strong>Payment Successful!</strong><br>
                            Transaction ID: {payment_id}
                        `;
                        statusDiv.style.display = 'block';
                        
                        button.innerHTML = 'Payment Complete';
                        button.style.background = '#2e7d32'; // Darker green
                        
                        // Callback simulation log
                        console.log('[Mock] Payment confirmed for {payment_id}');
                        
                    }} else {{
                        // Error State
                        throw new Error(data.msg || 'Payment failed');
                    }}
                    
                }} catch (error) {{
                    console.error('Payment Error:', error);
                    
                    statusDiv.className = 'status-message status-error';
                    statusDiv.innerHTML = `Payment Failed: ${{error.message}}. Please try again.`;
                    statusDiv.style.display = 'block';
                    
                    // Reset button
                    button.disabled = false;
                    button.innerHTML = originalText;
                }}
            }}
        </script>
    </body>
    </html>
    """