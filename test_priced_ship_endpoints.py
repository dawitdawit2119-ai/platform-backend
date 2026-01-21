#!/usr/bin/env python3
"""
Simple test script for the priced ship endpoints
"""

import requests
import json

BASE_URL = "http://127.0.0.1:8000"

def test_endpoints():
    """Test the priced ship endpoints"""
    
    # Test 1: Check if server is running
    try:
        response = requests.get(f"{BASE_URL}/docs", timeout=5)
        if response.status_code == 200:
            print("✅ Server is running")
        else:
            print(f"❌ Server returned status: {response.status_code}")
            return
    except requests.exceptions.RequestException as e:
        print(f"❌ Cannot connect to server: {e}")
        return
    
    # Test 2: Try to get captcha
    try:
        response = requests.get(f"{BASE_URL}/api/v1/auth/captcha")
        if response.status_code == 200:
            print("✅ Captcha endpoint accessible")
            captcha_data = response.json()
            print(f"   Captcha ID: {captcha_data.get('captcha_id', 'N/A')}")
        else:
            print(f"❌ Captcha endpoint failed: {response.status_code}")
    except Exception as e:
        print(f"❌ Captcha error: {e}")
    
    # Test 3: Try login with test user
    login_data = {
        "email": "shipper@wetruck.ai",
        "role": "shipper",
        "password":"shipper123",
        "captcha_id": "test-id-123",
        "captcha_solution": "ABCDEF"
    }
    
    try:
        response = requests.post(f"{BASE_URL}/api/v1/auth/login", json=login_data)
        print(f"🔐 Login attempt: {response.status_code}")
        if response.status_code == 200:
            token_data = response.json()
            access_token = token_data.get('access_token')
            print("✅ Login successful")
            
            # Test 4: Test priced ship endpoints with token
            headers = {"Authorization": f"Bearer {access_token}"}
            
            # Test list endpoint
            try:
                response = requests.get(f"{BASE_URL}/api/v1/ship-item/shipper", headers=headers)
                print(f"📋 GET /api/v1/ship-item/shipper: {response.status_code}")
                if response.status_code == 200:
                    data = response.json()
                    print(f"   Total items: {data.get('total', 0)}")
                    print(f"   Message: {data.get('message', 'N/A')}")
                    if data.get('items'):
                        print(f"   Transporter groups: {len(data['items'])}")
                        for item in data['items'][:1]:  # Show first item
                            print(f"   Sample: transporter_id={item.get('transporter_id')}, total_price={item.get('total_price')}")
                else:
                    print(f"   Error: {response.text}")
            except Exception as e:
                print(f"   Error: {e}")
            
            # Test single item endpoint (will likely fail without actual data)
            try:
                response = requests.get(f"{BASE_URL}/api/v1/ship-item/1/shipper", headers=headers)
                print(f"📄 GET /api/v1/ship-item/1/shipper: {response.status_code}")
                if response.status_code == 200:
                    print("   ✅ Single item endpoint works")
                else:
                    print(f"   Expected (no data): {response.text}")
            except Exception as e:
                print(f"   Error: {e}")
                
        else:
            print(f"❌ Login failed: {response.text}")
    except Exception as e:
        print(f"❌ Login error: {e}")

if __name__ == "__main__":
    test_endpoints()
