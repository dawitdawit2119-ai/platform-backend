#!/usr/bin/env python3
"""
Comprehensive test script to create shipment with ship items and return containers
for testing document upload functionality
"""

import sys
import os
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from src.core.db.session import get_db
from src.models.models import Organization, User, Ship, ShipItem, Container, ShipItemContainer, Truck, Driver
from src.domain.enums.organization import OrganizationTypeEnum
from src.domain.enums.user import UserTypeEnum, UserStatusEnum
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.container import ContainerSizeEnum, ContainerStatusEnum, ContainerTypeEnum, ContainerWeightUnitEnum
from src.domain.enums.truck import TruckTypeEnum, TruckStatusEnum
from src.domain.enums.driver import DriverStatusEnum
from src.domain.enums.location import LocationEnum
from src.core.security.auth import get_password_hash
from decimal import Decimal

def create_test_data():
    """Create comprehensive test data for document upload testing"""
    db = next(get_db())
    
    try:
        print("🚀 Creating comprehensive test data...")
        
        # 1. Create Shipper Organization
        shipper_org = Organization(
            name="Test Shipper Org",
            organization_type=OrganizationTypeEnum.SHIPPER
        )
        db.add(shipper_org)
        db.flush()
        print(f"✅ Created Shipper Organization: {shipper_org.id}")
        
        # 2. Create Transporter Organization
        transporter_org = Organization(
            name="Test Transporter Org",
            organization_type=OrganizationTypeEnum.TRANSPORTER
        )
        db.add(transporter_org)
        db.flush()
        print(f"✅ Created Transporter Organization: {transporter_org.id}")
        
        # 3. Create Shipper User
        shipper_user = User(
            email="shipper@test.com",
            password=get_password_hash("password123"),
            username="shipper_test",
            full_name="Test Shipper",
            phone="+1234567890",
            user_type=UserTypeEnum.SHIPPER,
            organization_id=shipper_org.id,
            status=UserStatusEnum.ACTIVE
        )
        db.add(shipper_user)
        db.flush()
        print(f"✅ Created Shipper User: {shipper_user.id}")
        
        # 4. Create Transporter User
        transporter_user = User(
            email="transporter@test.com",
            password=get_password_hash("password123"),
            username="transporter_test",
            full_name="Test Transporter",
            phone="+1234567891",
            user_type=UserTypeEnum.TRANSPORTER,
            organization_id=transporter_org.id,
            status=UserStatusEnum.ACTIVE
        )
        db.add(transporter_user)
        db.flush()
        print(f"✅ Created Transporter User: {transporter_user.id}")
        
        # 5. Create Ship with READY_FOR_PICKUP status (allows document upload)
        ship = Ship(
            shipper_id=shipper_org.id,
            origin=LocationEnum.ADDIS_ABABA,
            destination=LocationEnum.DJIBOUTI,
            pickup_date="2024-01-15T10:00:00Z",
            delivery_date="2024-01-20T10:00:00Z",
            pickup_facility={"name": "Addis Facility", "address": "Addis Ababa"},
            delivery_facility={"name": "Djibouti Facility", "address": "Djibouti"},
            shipment_details={"description": "Test shipment", "weight": "1000kg"},
            status=ShipStatusEnum.READY_FOR_PICKUP
        )
        db.add(ship)
        db.flush()
        print(f"✅ Created Ship: {ship.id} with status {ship.status.value}")
        
        # 6. Create Containers (mix of returning and non-returning)
        containers = []
        
        # Returning 20ft container
        container1 = Container(
            container_number="RET123456",
            container_size=ContainerSizeEnum.TWENTY_FEET,
            container_type=ContainerTypeEnum.DRY,
            gross_weight=Decimal("2000.0"),
            gross_weight_unit=ContainerWeightUnitEnum.KG,
            is_returning=True,  # This is key for testing
            status=ContainerStatusEnum.READY_FOR_PICKUP,
            organization_id=transporter_org.id
        )
        db.add(container1)
        containers.append(container1)
        
        # Non-returning 40ft container
        container2 = Container(
            container_number="NRET789012",
            container_size=ContainerSizeEnum.FORTY_FEET,
            container_type=ContainerTypeEnum.DRY,
            gross_weight=Decimal("4000.0"),
            gross_weight_unit=ContainerWeightUnitEnum.KG,
            is_returning=False,
            status=ContainerStatusEnum.READY_FOR_PICKUP,
            organization_id=transporter_org.id
        )
        db.add(container2)
        containers.append(container2)
        
        # Another returning 20ft container
        container3 = Container(
            container_number="RET345678",
            container_size=ContainerSizeEnum.TWENTY_FEET,
            container_type=ContainerTypeEnum.DRY,
            gross_weight=Decimal("2000.0"),
            gross_weight_unit=ContainerWeightUnitEnum.KG,
            is_returning=True,
            status=ContainerStatusEnum.READY_FOR_PICKUP,
            organization_id=transporter_org.id
        )
        db.add(container3)
        containers.append(container3)
        
        db.flush()
        print(f"✅ Created {len(containers)} containers")
        
        # 7. Create Ship Items for Transporter
        ship_items = []
        
        for i in range(3):
            ship_item = ShipItem(
                ship_id=ship.id,
                transporter_id=transporter_org.id,
                weight=Decimal("1000.0"),
                volume=Decimal("10.0"),
                computed_price=Decimal("5000.0"),
                currency="ETB",
                status=ShipItemStatusEnum.ACCEPTED_BY_TRANSPORTER
            )
            db.add(ship_item)
            ship_items.append(ship_item)
        
        db.flush()
        print(f"✅ Created {len(ship_items)} ship items")
        
        # 8. Associate containers with ship items
        # Ship item 1 gets returning container
        ship_item_container1 = ShipItemContainer(
            ship_item_id=ship_items[0].id,
            container_id=container1.id
        )
        db.add(ship_item_container1)
        
        # Ship item 2 gets non-returning container
        ship_item_container2 = ShipItemContainer(
            ship_item_id=ship_items[1].id,
            container_id=container2.id
        )
        db.add(ship_item_container2)
        
        # Ship item 3 gets returning container
        ship_item_container3 = ShipItemContainer(
            ship_item_id=ship_items[2].id,
            container_id=container3.id
        )
        db.add(ship_item_container3)
        
        # 9. Create Truck and Driver for transporter
        truck = Truck(
            vin="1HGCM82633A123456",
            plate_number="TRK12345",
            truck_type=TruckTypeEnum.FLATBED,
            status=TruckStatusEnum.ACTIVE,
            registration_date="2023-01-01",
            capacity_quintal=200,
            organization_id=transporter_org.id,
            assigend=False
        )
        db.add(truck)
        db.flush()
        print(f"✅ Created Truck: {truck.plate_number}")
        
        driver = Driver(
            first_name="Test",
            last_name="Driver",
            phone_number="+1234567892",
            email="driver@test.com",
            driver_license_number="DRV123456",
            status=DriverStatusEnum.ACTIVE,
            organization_id=transporter_org.id,
            assigend=False
        )
        db.add(driver)
        db.flush()
        print(f"✅ Created Driver: {driver.first_name} {driver.last_name}")
        
        # 10. Assign truck and driver to first ship item
        ship_items[0].truck_id = truck.id
        ship_items[0].driver_id = driver.id
        
        db.commit()
        
        print("\n🎉 Test data creation completed!")
        print("\n📋 SUMMARY:")
        print(f"Shipper Org: {shipper_org.id}")
        print(f"Transporter Org: {transporter_org.id}")
        print(f"Shipper User: shipper@test.com (password: password123)")
        print(f"Transporter User: transporter@test.com (password: password123)")
        print(f"Ship: {ship.id} (Status: {ship.status.value})")
        print(f"Ship Items:")
        for i, item in enumerate(ship_items, 1):
            print(f"  - Ship Item {item.id}: Status={item.status.value}, Truck={item.truck_id}, Driver={item.driver_id}")
        print(f"Containers:")
        for container in containers:
            print(f"  - Container {container.id}: {container.container_number}, Returning={container.is_returning}, Size={container.container_size.value}")
        
        print(f"\n🔗 ENDPOINTS TO TEST:")
        print(f"1. Login as transporter: POST /api/v1/auth/login")
        print(f"2. Upload document: POST /api/v1/ship-item/{ship_items[0].id}/documents/")
        print(f"3. List documents: GET /api/v1/ship-item/{ship_items[0].id}/documents/")
        
        print(f"\n📄 DOCUMENT TYPES TO TEST:")
        from src.domain.enums.ship_item import ShipItemDocumentTypeEnum
        for doc_type in ShipItemDocumentTypeEnum:
            print(f"  - {doc_type.name}: {doc_type.value}")
            
        return {
            "shipper_org_id": shipper_org.id,
            "transporter_org_id": transporter_org.id,
            "ship_id": ship.id,
            "ship_items": [item.id for item in ship_items],
            "containers": [container.id for container in containers],
            "truck_id": truck.id,
            "driver_id": driver.id
        }
        
    except Exception as e:
        db.rollback()
        print(f"❌ Error creating test data: {e}")
        raise
    finally:
        db.close()

def test_login_and_get_token():
    """Test login and get JWT token"""
    import requests
    import json
    
    login_data = {
        "email": "transporter@test.com",
        "password": "password123"
    }
    
    try:
        response = requests.post("http://localhost:8001/api/v1/auth/login", json=login_data)
        if response.status_code == 200:
            token_data = response.json()
            print(f"✅ Login successful! Token: {token_data.get('access_token', 'N/A')[:50]}...")
            return token_data.get('access_token')
        else:
            print(f"❌ Login failed: {response.status_code} - {response.text}")
            return None
    except Exception as e:
        print(f"❌ Login error: {e}")
        return None

def test_document_upload(ship_item_id, token):
    """Test document upload endpoint"""
    import requests
    from pathlib import Path
    
    # Create a test file
    test_file_path = "test_document.txt"
    with open(test_file_path, "w") as f:
        f.write("This is a test document for upload")
    
    headers = {
        "Authorization": f"Bearer {token}"
    }
    
    # Test with different document types
    from src.domain.enums.ship_item import ShipItemDocumentTypeEnum
    
    for doc_type in [ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT, ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY_OF_DOCUMENT]:
        try:
            with open(test_file_path, "rb") as f:
                files = {"file": ("test_document.txt", f, "text/plain")}
                data = {
                    "document_type": doc_type.value,
                }
                
                response = requests.post(
                    f"http://localhost:8001/api/v1/ship-item/{ship_item_id}/documents/",
                    headers=headers,
                    files=files,
                    data=data
                )
                
                print(f"📄 Upload {doc_type.value}: {response.status_code}")
                if response.status_code == 201:
                    print(f"✅ Document uploaded successfully!")
                    print(f"Response: {response.json()}")
                else:
                    print(f"❌ Upload failed: {response.text}")
                    
        except Exception as e:
            print(f"❌ Upload error for {doc_type.value}: {e}")
    
    # Clean up test file
    if Path(test_file_path).exists():
        Path(test_file_path).unlink()

if __name__ == "__main__":
    print("🔧 Setting up test environment...")
    
    # Create test data
    test_data = create_test_data()
    
    print("\n🔑 Testing authentication...")
    token = test_login_and_get_token()
    
    if token and test_data:
        print("\n📤 Testing document upload...")
        ship_item_id = test_data["ship_items"][0]  # Test with first ship item
        test_document_upload(ship_item_id, token)
    
    print("\n✨ Test setup complete!")
