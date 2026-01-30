#!/usr/bin/env python3
"""
Simple database seeding script for platform-backend
Creates essential test data for endpoint testing including POD upload
All user passwords are 8+ characters as required
"""

import sys
import os
from datetime import datetime, date, timedelta
from decimal import Decimal
from uuid import uuid4
import random
import json

# Add the src directory to Python path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from sqlalchemy.orm import Session
from src.core.db.session import get_db
from src.models.models import (
    Organization, User, BackOffice, TransporterUser, ShipperUser,
    Ship, ShipItem, ShipDocument, ShipItemDocument,
    Payment, PaymentShip, Truck, Driver, Container,
    Document, Otp, Captcha, AuditLog
)
from src.domain.enums.organization import OrganizationTypeEnum
from src.domain.enums.user import UserTypeEnum, UserStatusEnum
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.truck import TruckStatusEnum, TruckTypeEnum
from src.domain.enums.driver import DriverStatusEnum
from src.domain.enums.container import ContainerSizeEnum, ContainerTypeEnum, ContainerWeightUnitEnum, ContainerStatusEnum
from src.domain.enums.price_quote import PriceQuoteStatusEnum
from src.domain.enums.location import LocationEnum
from src.domain.enums.payment import PaymentTypeEnum, PaymentMethodEnum
from src.domain.enums.document import DocumentEntityType, DocumentStatusEnum, DocumentTypeEnum, ShipDocumentTypeEnum
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum
import hashlib
import secrets

def hash_password(password: str) -> str:
    """Hash password using SHA256 with salt"""
    salt = secrets.token_hex(16)
    pwd_hash = hashlib.sha256((password + salt).encode()).hexdigest()
    return f"{salt}${pwd_hash}"

def seed_simple_data():
    """Create essential test data for endpoint testing"""
    
    print("Creating essential seed data...")
    
    # Get database session
    try:
        db = next(get_db())
        print("Database connection established.")
    except Exception as e:
        print(f"❌ Failed to connect to database: {e}")
        return
    
    try:
        # Clear existing data
        print("Clearing existing data...")
        db.query(AuditLog).delete()
        db.query(Captcha).delete()
        db.query(Otp).delete()
        db.query(Document).delete()
        db.query(PaymentShip).delete()
        db.query(Payment).delete()
        db.query(ShipItemDocument).delete()
        db.query(ShipDocument).delete()
        db.query(ShipItem).delete()
        db.query(Ship).delete()
        db.query(Container).delete()
        db.query(Driver).delete()
        db.query(Truck).delete()
        db.query(ShipperUser).delete()
        db.query(TransporterUser).delete()
        db.query(BackOffice).delete()
        db.query(User).delete()
        db.query(Organization).delete()
        db.commit()
        print("Existing data cleared.")
        
        # Organizations
        print("Creating organizations...")
        backoffice_org = Organization(
            type=OrganizationTypeEnum.BACKOFFICE,
            name="WeTruck Backoffice",
            email="admin@wetruck.ai",
            phone="+251911000000"
        )
        db.add(backoffice_org)
        db.commit()
        db.refresh(backoffice_org)
        
        transporter_org = Organization(
            type=OrganizationTypeEnum.TRANSPORTER,
            name="Test Transporter",
            email="transporter@test.com",
            phone="+251911000001"
        )
        db.add(transporter_org)
        db.commit()
        db.refresh(transporter_org)
        
        shipper_org = Organization(
            type=OrganizationTypeEnum.SHIPPER,
            name="Test Shipper",
            email="shipper@test.com",
            phone="+251922000001"
        )
        db.add(shipper_org)
        db.commit()
        db.refresh(shipper_org)
        
        # Users with 8+ character passwords
        print("Creating users...")
        admin_user = User(
            user_type=UserTypeEnum.BACKOFFICE,
            username="admin",
            password=hash_password("admin12345"),
            email="admin@wetruck.ai",
            phone="+251911000000",
            first_name="Admin",
            last_name="User",
            status=UserStatusEnum.ACTIVE,
            organization_id=backoffice_org.id
        )
        db.add(admin_user)
        db.commit()
        db.refresh(admin_user)
        
        transporter_user = User(
            user_type=UserTypeEnum.TRANSPORTER,
            username="transporter1",
            password=hash_password("transport123"),
            email="transporter1@test.com",
            phone="+251911000001",
            first_name="Transporter",
            last_name="One",
            status=UserStatusEnum.ACTIVE,
            organization_id=transporter_org.id
        )
        db.add(transporter_user)
        db.commit()
        db.refresh(transporter_user)
        
        shipper_user = User(
            user_type=UserTypeEnum.SHIPPER,
            username="shipper1",
            password=hash_password("shipper12345"),
            email="shipper1@test.com",
            phone="+251922000001",
            first_name="Shipper",
            last_name="One",
            status=UserStatusEnum.ACTIVE,
            organization_id=shipper_org.id
        )
        db.add(shipper_user)
        db.commit()
        db.refresh(shipper_user)
        
        # User profiles
        db.add(BackOffice(user_id=admin_user.id))
        db.add(TransporterUser(user_id=transporter_user.id))
        db.add(ShipperUser(user_id=shipper_user.id))
        db.commit()
        
        # Trucks
        print("Creating trucks...")
        truck1 = Truck(
            organization_id=transporter_org.id,
            status=TruckStatusEnum.ACTIVE,
            truck_type=TruckTypeEnum.FLATBED,
            vin="1HGCM82633A123456",
            plate_number="ET-1001-AA",
            registration_date=date(2022, 1, 1),
            make="Toyota",
            model="Model-1",
            year=2022,
            color="White",
            capacity_quintal=100,
            libre_key="LIBRE-0001"
        )
        db.add(truck1)
        db.commit()
        db.refresh(truck1)
        
        truck2 = Truck(
            organization_id=transporter_org.id,
            status=TruckStatusEnum.ACTIVE,
            truck_type=TruckTypeEnum.TRAILER,
            vin="1HGCM82633A123457",
            plate_number="ET-1002-BB",
            registration_date=date(2022, 1, 1),
            make="Isuzu",
            model="Model-2",
            year=2022,
            color="Blue",
            capacity_quintal=150,
            libre_key="LIBRE-0002"
        )
        db.add(truck2)
        db.commit()
        db.refresh(truck2)
        
        # Drivers
        print("Creating drivers...")
        driver1 = Driver(
            organization_id=transporter_org.id,
            first_name="Driver",
            last_name="One",
            phone_number="+251933000001",
            email="driver1@test.com",
            driver_license_number="DL2023000001",
            status=DriverStatusEnum.ACTIVE
        )
        db.add(driver1)
        db.commit()
        db.refresh(driver1)
        
        driver2 = Driver(
            organization_id=transporter_org.id,
            first_name="Driver",
            last_name="Two",
            phone_number="+251933000002",
            email="driver2@test.com",
            driver_license_number="DL2023000002",
            status=DriverStatusEnum.ACTIVE
        )
        db.add(driver2)
        db.commit()
        db.refresh(driver2)
        
        # Containers
        print("Creating containers...")
        container1 = Container(
            organization_id=shipper_org.id,
            container_number="CONT-1000001",
            container_size=ContainerSizeEnum.TWENTY_FEET,
            container_type=ContainerTypeEnum.DRY,
            gross_weight=Decimal("15000.50"),
            gross_weight_unit=ContainerWeightUnitEnum.KG,
            tare_weight=Decimal("2200.00"),
            container_details={"seal_number": "SEAL-000001", "condition": "Good"},
            return_location_info={"facility": "Depot A", "address": "Addis Ababa"},
            recommended_truck_type=TruckTypeEnum.FLATBED,
            is_returning=False,
            status=ContainerStatusEnum.CREATED
        )
        db.add(container1)
        db.commit()
        db.refresh(container1)
        
        container2 = Container(
            organization_id=shipper_org.id,
            container_number="CONT-1000002",
            container_size=ContainerSizeEnum.FORTY_FEET,
            container_type=ContainerTypeEnum.REEFER,
            gross_weight=Decimal("25000.75"),
            gross_weight_unit=ContainerWeightUnitEnum.KG,
            tare_weight=Decimal("3800.00"),
            container_details={"seal_number": "SEAL-000002", "condition": "Good"},
            return_location_info={"facility": "Depot B", "address": "Addis Ababa"},
            recommended_truck_type=TruckTypeEnum.TRAILER,
            is_returning=False,
            status=ContainerStatusEnum.CREATED
        )
        db.add(container2)
        db.commit()
        db.refresh(container2)
        
        # Ships
        print("Creating ships...")
        ship1 = Ship(
            organization_id=shipper_org.id,
            shipper_id=shipper_org.id,
            origin=LocationEnum.ADDIS_ABABA,
            destination=LocationEnum.DJIBOUTI,
            pickup_date=datetime.now() + timedelta(days=5),
            delivery_date=datetime.now() + timedelta(days=10),
            pickup_facility={"name": "Facility 1", "address": "Address 1", "contact": "+25190000001"},
            delivery_facility={"name": "Delivery 1", "address": "Delivery Address 1", "contact": "+25190000002"},
            shipment_details={"cargo_type": "General", "special_instructions": "Handle with care"},
            status=ShipStatusEnum.CREATED
        )
        db.add(ship1)
        db.commit()
        db.refresh(ship1)
        
        # Ship Items
        print("Creating ship items...")
        ship_item1 = ShipItem(
            organization_id=shipper_org.id,
            ship_id=ship1.id,
            truck_id=truck1.id,
            driver_id=driver1.id,
            transporter_id=transporter_org.id,
            computed_price=Decimal("50000.00"),
            returning_price=Decimal("25000.00"),
            currency="ETB",
            status=ShipItemStatusEnum.CREATED
        )
        db.add(ship_item1)
        db.commit()
        db.refresh(ship_item1)
        
        ship_item2 = ShipItem(
            organization_id=shipper_org.id,
            ship_id=ship1.id,
            truck_id=truck2.id,
            driver_id=driver2.id,
            transporter_id=transporter_org.id,
            computed_price=Decimal("75000.00"),
            returning_price=Decimal("35000.00"),
            currency="ETB",
            status=ShipItemStatusEnum.CREATED
        )
        db.add(ship_item2)
        db.commit()
        db.refresh(ship_item2)
        
        # Ship Documents
        print("Creating ship documents...")
        ship_doc1 = ShipDocument(
            ship_id=ship1.id,
            document_type=ShipDocumentTypeEnum.BILL_OF_LADING,
            status=DocumentStatusEnum.APPROVED,
            file_path=f"/documents/ship/{ship1.id}/bill_of_lading_{uuid4()}.pdf",
            file_ext="pdf"
        )
        db.add(ship_doc1)
        
        ship_doc2 = ShipDocument(
            ship_id=ship1.id,
            document_type=ShipDocumentTypeEnum.PACKING_LIST,
            status=DocumentStatusEnum.PENDING,
            file_path=f"/documents/ship/{ship1.id}/packing_list_{uuid4()}.pdf",
            file_ext="pdf"
        )
        db.add(ship_doc2)
        
        # Ship Item Documents (including POD for testing)
        print("Creating ship item documents (PODs)...")
        pod_doc1 = ShipItemDocument(
            organization_id=shipper_org.id,
            ship_item_id=ship_item1.id,
            ship_id=ship1.id,
            document_type=ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY,
            status=DocumentStatusEnum.PENDING,
            file_path=f"/documents/ship_item/{ship_item1.id}/pod_{uuid4()}.pdf",
            file_ext="pdf"
        )
        db.add(pod_doc1)
        
        pod_doc2 = ShipItemDocument(
            organization_id=shipper_org.id,
            ship_item_id=ship_item2.id,
            ship_id=ship1.id,
            document_type=ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY,
            status=DocumentStatusEnum.PENDING,
            file_path=f"/documents/ship_item/{ship_item2.id}/pod_{uuid4()}.pdf",
            file_ext="pdf"
        )
        db.add(pod_doc2)
        
        photo_doc1 = ShipItemDocument(
            organization_id=shipper_org.id,
            ship_item_id=ship_item1.id,
            ship_id=ship1.id,
            document_type=ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT,
            status=DocumentStatusEnum.APPROVED,
            file_path=f"/documents/ship_item/{ship_item1.id}/photo_{uuid4()}.jpg",
            file_ext="jpg"
        )
        db.add(photo_doc1)
        
        # Payments
        print("Creating payments...")
        payment1 = Payment(
            organization_id=transporter_org.id,
            payment_id=uuid4(),
            payment_type=PaymentTypeEnum.COMMISSION,
            total=ship_item1.computed_price,
            vat=ship_item1.computed_price * Decimal('0.15'),
            payment_method=PaymentMethodEnum.TELE_BIRR,
            transaction_receipt=f"TXN{datetime.now().strftime('%Y%m%d')}000001",
            paid=False
        )
        db.add(payment1)
        db.commit()
        db.refresh(payment1)
        
        ship_item1.payment_id = payment1.id
        db.commit()
        
        payment2 = Payment(
            organization_id=transporter_org.id,
            payment_id=uuid4(),
            payment_type=PaymentTypeEnum.COMMISSION,
            total=ship_item2.computed_price,
            vat=ship_item2.computed_price * Decimal('0.15'),
            payment_method=PaymentMethodEnum.TELE_BIRR,
            transaction_receipt=f"TXN{datetime.now().strftime('%Y%m%d')}000002",
            paid=False
        )
        db.add(payment2)
        db.commit()
        db.refresh(payment2)
        
        ship_item2.payment_id = payment2.id
        db.commit()
        
        # Payment Ships
        payment_ship1 = PaymentShip(
            payment_id=payment1.id,
            ship_id=ship1.id,
            transporter_id=transporter_org.id
        )
        db.add(payment_ship1)
        
        payment_ship2 = PaymentShip(
            payment_id=payment2.id,
            ship_id=ship1.id,
            transporter_id=transporter_org.id
        )
        db.add(payment_ship2)
        
        # Documents for trucks and drivers
        print("Creating truck and driver documents...")
        truck_doc = Document(
            organization_id=transporter_org.id,
            document_type=DocumentTypeEnum.LIBRE,
            entity_type=DocumentEntityType.TRUCK,
            truck_id=truck1.id,
            status=DocumentStatusEnum.APPROVED,
            file_path=f"/documents/truck/{truck1.id}/libre_{uuid4()}.pdf",
            file_ext="pdf"
        )
        db.add(truck_doc)
        
        driver_doc = Document(
            organization_id=transporter_org.id,
            document_type=DocumentTypeEnum.DRIVER_LICENSE,
            entity_type=DocumentEntityType.DRIVER,
            driver_id=driver1.id,
            status=DocumentStatusEnum.APPROVED,
            file_path=f"/documents/driver/{driver1.id}/license_{uuid4()}.pdf",
            file_ext="pdf"
        )
        db.add(driver_doc)
        
        # OTP codes
        print("Creating OTP codes...")
        for user in [admin_user, transporter_user, shipper_user]:
            otp = Otp(
                user_id=user.id,
                code=f"{random.randint(100000, 999999)}",
                expires_at=datetime.now() + timedelta(minutes=10)
            )
            db.add(otp)
        
        # Captcha codes
        print("Creating captcha codes...")
        for i in range(5):
            captcha = Captcha(
                solution=f"{random.randint(1000, 9999)}",
                expires_at=datetime.now() + timedelta(minutes=5)
            )
            db.add(captcha)
        
        db.commit()
        
        print("✅ Database seeded successfully!")
        print("\n📊 Summary of created data:")
        print("   Organizations: 3 (Backoffice, Transporter, Shipper)")
        print("   Users: 3 (admin, transporter1, shipper1)")
        print("   Trucks: 2")
        print("   Drivers: 2")
        print("   Containers: 2")
        print("   Ships: 1")
        print("   Ship Items: 2")
        print("   Ship Documents: 2")
        print("   Ship Item Documents (PODs): 3")
        print("   Payments: 2")
        print("   Truck/Driver Documents: 2")
        print("   OTP codes: 3")
        print("   Captcha codes: 5")
        
        print("\n🔑 Test User Credentials:")
        print("   Admin: admin / admin12345")
        print("   Transporter: transporter1 / transport123")
        print("   Shipper: shipper1 / shipper12345")
        
        print("\n🎯 POD Upload Testing:")
        print("   Created 2 POD documents for ship_item IDs:")
        print(f"   - Ship Item 1 ID: {ship_item1.id}")
        print(f"   - Ship Item 2 ID: {ship_item2.id}")
        print("   You can test POD upload endpoints with these ship_item IDs")
        
        print(f"\n📋 Sample Ship Item for testing:")
        print(f"   Ship ID: {ship1.id}")
        print(f"   Ship Item 1: {ship_item1.id} (Truck: {truck1.plate_number}, Driver: {driver1.first_name} {driver1.last_name})")
        print(f"   Ship Item 2: {ship_item2.id} (Truck: {truck2.plate_number}, Driver: {driver2.first_name} {driver2.last_name})")
        
    except Exception as e:
        print(f"❌ Error seeding database: {e}")
        db.rollback()
        raise
    finally:
        db.close()

if __name__ == "__main__":
    seed_simple_data()
