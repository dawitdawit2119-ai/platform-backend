#!/usr/bin/env python3
"""
Comprehensive database seeding script for platform-backend
Creates test data for all tables to enable endpoint testing including POD upload
All user passwords are 8+ characters as required
"""

import asyncio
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
    Ship, ShipItem, ShipDocument, ShipItemDocument, ShipItemContainer,
    LocationLog, Payment, PaymentShip, Truck, Driver, Container, GPSDevice,
    PriceQuote, Document, Otp, Captcha, AuditLog
)
from src.domain.enums.organization import OrganizationTypeEnum
from src.domain.enums.user import UserTypeEnum, UserStatusEnum
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.truck import TruckStatusEnum, TruckTypeEnum, TruckAxleTypeEnum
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

def create_comprehensive_seed_data():
    """Create comprehensive test data for all tables"""
    
    # Organizations
    organizations = []
    
    # Backoffice organization
    backoffice_org = Organization(
        type=OrganizationTypeEnum.BACKOFFICE,
        name="WeTruck Backoffice",
        email="admin@wetruck.ai",
        phone="+251911000000"
    )
    organizations.append(backoffice_org)
    
    # Transporter organizations
    transporter_orgs = []
    for i in range(3):
        transporter = Organization(
            type=OrganizationTypeEnum.TRANSPORTER,
            name=f"Transporter {i+1} Logistics",
            email=f"transporter{i+1}@logistics.com",
            phone=f"+25191100000{i+1}"
        )
        transporter_orgs.append(transporter)
        organizations.append(transporter)
    
    # Shipper organizations
    shipper_orgs = []
    for i in range(3):
        shipper = Organization(
            type=OrganizationTypeEnum.SHIPPER,
            name=f"Shipper {i+1} Company",
            email=f"shipper{i+1}@company.com",
            phone=f"+25192200000{i+1}"
        )
        shipper_orgs.append(shipper)
        organizations.append(shipper)
    
    # Users with 8+ character passwords
    users = []
    
    # Backoffice users
    backoffice_user = User(
        user_type=UserTypeEnum.BACKOFFICE,
        username="admin",
        password=hash_password("admin123"),
        email="admin@wetruck.ai",
        phone="+251911000000",
        first_name="Admin",
        last_name="User",
        status=UserStatusEnum.ACTIVE,
        organization_id=backoffice_org.id
    )
    users.append(backoffice_user)
    
    backoffice_user2 = User(
        user_type=UserTypeEnum.BACKOFFICE,
        username="manager",
        password=hash_password("manager1"),
        email="manager@wetruck.ai",
        phone="+251911000001",
        first_name="Manager",
        last_name="User",
        status=UserStatusEnum.ACTIVE,
        organization_id=backoffice_org.id
    )
    users.append(backoffice_user2)
    
    # Transporter users
    transporter_users = []
    for i, org in enumerate(transporter_orgs):
        user = User(
            user_type=UserTypeEnum.TRANSPORTER,
            username=f"transporter{i+1}",
            password=hash_password(f"trans{i+1}123"),
            email=f"transporter{i+1}@logistics.com",
            phone=f"+25191100000{i+1}",
            first_name=f"Transporter",
            last_name=f"{i+1}",
            status=UserStatusEnum.ACTIVE,
            organization_id=org.id
        )
        transporter_users.append(user)
        users.append(user)
    
    # Shipper users
    shipper_users = []
    for i, org in enumerate(shipper_orgs):
        user = User(
            user_type=UserTypeEnum.SHIPPER,
            username=f"shipper{i+1}",
            password=hash_password(f"ship{i+1}123"),
            email=f"shipper{i+1}@company.com",
            phone=f"+25192200000{i+1}",
            first_name=f"Shipper",
            last_name=f"{i+1}",
            status=UserStatusEnum.ACTIVE,
            organization_id=org.id
        )
        shipper_users.append(user)
        users.append(user)
    
    # User profile objects
    backoffice_profiles = [BackOffice(user_id=backoffice_user.id), BackOffice(user_id=backoffice_user2.id)]
    transporter_profiles = [TransporterUser(user_id=user.id) for user in transporter_users]
    shipper_profiles = [ShipperUser(user_id=user.id) for user in shipper_users]
    
    # GPS Devices
    gps_devices = []
    for i in range(10):
        device = GPSDevice(
            external_device_id=f"GPS51-{i+1:03d}",
            imei_number=f"IMEI{1234567890123 + i}",
            device_name=f"GPS Device {i+1}",
            device_model="GPS51-Pro",
            expire_date=datetime.now() + timedelta(days=365),
            last_synced_at=datetime.now(),
            status=True
        )
        gps_devices.append(device)
    
    # Trucks
    trucks = []
    truck_types = [TruckTypeEnum.FLATBED, TruckTypeEnum.TRAILER]
    truck_statuses = [TruckStatusEnum.ACTIVE, TruckStatusEnum.INACTIVE, TruckStatusEnum.MAINTENANCE]
    
    for i in range(15):
        truck = Truck(
            status=random.choice(truck_statuses),
            truck_type=random.choice(truck_types),
            vin=f"1HGCM82633A{123456 + i}",
            plate_number=f"ET-{1000 + i}-{chr(65 + i % 26)}{chr(66 + i % 26)}",
            registration_date=date(2020 + (i % 4), 1, 1),
            gov_id=f"GOV{i+1:06d}",
            make=random.choice(["Toyota", "Isuzu", "Mitsubishi", "Hino"]),
            model=f"Model-{i+1}",
            year=2020 + (i % 4),
            color=random.choice(["White", "Blue", "Red", "Green"]),
            capacity_quintal=random.randint(50, 200),
            libre_key=f"LIBRE-{i+1:04d}",
            assigend=random.choice([True, False]),
            gps_device_id=gps_devices[i].id if i < len(gps_devices) else None
        )
        trucks.append(truck)
    
    # Drivers
    drivers = []
    driver_statuses = [DriverStatusEnum.ACTIVE, DriverStatusEnum.SUSPENDED]
    
    for i in range(20):
        driver = Driver(
            first_name=f"Driver{chr(65 + i % 26)}",
            last_name=f"Name{i+1}",
            phone_number=f"+25193300000{i:02d}",
            email=f"driver{i+1}@transport.com",
            driver_license_number=f"DL{2023000000 + i}",
            status=random.choice(driver_statuses),
            assigend=random.choice([True, False])
        )
        drivers.append(driver)
    
    # Containers
    containers = []
    container_sizes = [ContainerSizeEnum.TWENTY_FEET, ContainerSizeEnum.FORTY_FEET]
    container_types = [ContainerTypeEnum.DRY, ContainerTypeEnum.REEFER, ContainerTypeEnum.TANK]
    
    for i in range(25):
        container = Container(
            container_number=f"CONT-{1000000 + i}",
            container_size=random.choice(container_sizes),
            container_type=random.choice(container_types),
            gross_weight=Decimal(f"{random.randint(1000, 30000)}.{random.randint(0, 99)}"),
            gross_weight_unit=ContainerWeightUnitEnum.KG,
            tare_weight=Decimal(f"{random.randint(2000, 5000)}.{random.randint(0, 99)}"),
            container_details={
                "commodity": ["Electronics", "Textiles", "Machinery", "Food"][i % 4],
                "instruction": f"Handle with care - Container {i+1}",
                "seal_number": f"SEAL-{i+1:06d}", 
                "condition": "Good"
            },
            return_location_info={
                "country": "Ethiopia",
                "city": "Addis Ababa",
                "facility": f"Depot {chr(65 + i % 26)}",
                "address": f"Address {i+1}, Addis Ababa"
            },
            sequencing_priority=random.randint(1, 10),
            recommended_truck_type=random.choice(truck_types),
            recommended_axle_type=random.choice([TruckAxleTypeEnum.SINGLE, TruckAxleTypeEnum.DOUBLE]),
            is_returning=random.choice([True, False]),
            status=random.choice([ContainerStatusEnum.CREATED, ContainerStatusEnum.ALLOCATED, ContainerStatusEnum.IN_TRANSIT])
        )
        containers.append(container)
    
    # Price Quotes
    price_quotes = []
    locations = list(LocationEnum)
    
    for i in range(30):
        origin = random.choice(locations)
        destination = random.choice([loc for loc in locations if loc != origin])
        
        quote = PriceQuote(
            origin=origin,
            destination=destination,
            gross_weight_min=random.randint(1000, 10000),
            gross_weight_max=random.randint(10001, 30000),
            gross_weight_unit=ContainerWeightUnitEnum.KG,
            truck_type=random.choice(truck_types),
            container_size=random.choice(container_sizes),
            axle_type=random.choice([TruckAxleTypeEnum.SINGLE, TruckAxleTypeEnum.DOUBLE]),
            amount=Decimal(f"{random.randint(5000, 50000)}.{random.randint(0, 99)}"),
            currency="ETB",
            valid_from=datetime.now(),
            valid_to=datetime.now() + timedelta(days=90),
            status=random.choice([PriceQuoteStatusEnum.DRAFT, PriceQuoteStatusEnum.ACTIVE, PriceQuoteStatusEnum.INACTIVE])
        )
        price_quotes.append(quote)
    
    # Ships
    ships = []
    for i in range(10):
        ship = Ship(
            shipper_id=shipper_orgs[i % len(shipper_orgs)].id,
            origin=random.choice(locations),
            destination=random.choice([loc for loc in locations if loc != random.choice(locations)]),
            pickup_date=datetime.now() + timedelta(days=random.randint(1, 30)),
            delivery_date=datetime.now() + timedelta(days=random.randint(31, 60)),
            pickup_facility={"name": f"Facility {i+1}", "address": f"Address {i+1}", "contact": f"+2519000000{i}"},
            delivery_facility={"name": f"Delivery {i+1}", "address": f"Delivery Address {i+1}", "contact": f"+2519000001{i}"},
            shipment_details={"cargo_type": "General", "special_instructions": f"Handle with care {i+1}"},
            status=random.choice([ShipStatusEnum.CREATED, ShipStatusEnum.ACCEPTED_BY_SHIPPER, ShipStatusEnum.IN_TRANSIT])
        )
        ships.append(ship)
    
    # Ship Items
    ship_items = []
    for i, ship in enumerate(ships):
        for j in range(random.randint(1, 3)):
            item = ShipItem(
                ship_id=ship.id,
                truck_id=trucks[i * 3 + j].id if (i * 3 + j) < len(trucks) else None,
                driver_id=drivers[i * 3 + j].id if (i * 3 + j) < len(drivers) else None,
                transporter_id=transporter_orgs[i % len(transporter_orgs)].id,
                computed_price=Decimal(f"{random.randint(10000, 100000)}.{random.randint(0, 99)}"),
                returning_price=Decimal(f"{random.randint(5000, 50000)}.{random.randint(0, 99)}") if random.choice([True, False]) else None,
                currency="ETB",
                status=random.choice([ShipItemStatusEnum.CREATED, ShipItemStatusEnum.ACCEPTED_BY_SHIPPER, ShipItemStatusEnum.STARTED])
            )
            ship_items.append(item)
    
    # Ship Documents
    ship_documents = []
    for ship in ships:
        for doc_type in [ShipDocumentTypeEnum.BILL_OF_LADING, ShipDocumentTypeEnum.PACKING_LIST, ShipDocumentTypeEnum.OTHER]:
            doc = ShipDocument(
                ship_id=ship.id,
                document_type=doc_type,
                status=random.choice([DocumentStatusEnum.PENDING, DocumentStatusEnum.APPROVED, DocumentStatusEnum.IN_ACTIVE]),
                file_path=f"/documents/ship/{ship.id}/{doc_type.value.lower()}_{uuid4()}.pdf",
                file_ext="pdf",
                expired_at=datetime.now() + timedelta(days=365) if random.choice([True, False]) else None,
                rejection_reason=f"Reason {random.randint(1, 5)}" if random.choice([True, False]) else None
            )
            ship_documents.append(doc)
    
    # Ship Item Documents (including POD for testing)
    ship_item_documents = []
    for item in ship_items:
        for doc_type in [ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY, ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT, ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY_OF_DOCUMENT]:
            doc = ShipItemDocument(
                ship_item_id=item.id,
                ship_id=item.ship_id,
                document_type=doc_type,
                status=random.choice([DocumentStatusEnum.PENDING, DocumentStatusEnum.APPROVED]),
                file_path=f"/documents/ship_item/{item.id}/{doc_type.value.lower()}_{uuid4()}.pdf",
                file_ext="pdf",
                expired_at=datetime.now() + timedelta(days=365) if random.choice([True, False]) else None,
                rejection_reason=f"Reason {random.randint(1, 5)}" if random.choice([True, False]) else None
            )
            ship_item_documents.append(doc)
    
    # Container-ShipItem relationships - will be created after ships and containers are committed
    ship_item_containers = []
    
    # Payments
    payments = []
    for i, item in enumerate(ship_items[:10]):  # Create payments for first 10 ship items
        payment = Payment(
            payment_id=uuid4(),
            payment_type=PaymentTypeEnum.COMMISSION,
            total=item.computed_price,
            vat=item.computed_price * Decimal('0.15'),  # 15% VAT
            payment_method=PaymentMethodEnum.TELE_BIRR,
            transaction_receipt=f"TXN{datetime.now().strftime('%Y%m%d')}{i:06d}",
            paid=random.choice([True, False])
        )
        payments.append(payment)
        item.payment_id = payment.id
    
    # Payment Ships
    payment_ships = []
    for i, (payment, item) in enumerate(zip(payments, ship_items[:10])):
        payment_ship = PaymentShip(
            payment_id=payment.id,
            ship_id=item.ship_id,
            transporter_id=item.transporter_id
        )
        payment_ships.append(payment_ship)
    
    # Location Logs
    location_logs = []
    for i, truck in enumerate(trucks[:10]):  # Create logs for first 10 trucks
        for j in range(5):  # 5 location logs per truck
            log = LocationLog(
                truck_id=truck.id,
                device_id=gps_devices[i].external_device_id,
                latitude=Decimal(f"9.{random.randint(100000, 999999)}"),  # Addis Ababa area
                longitude=Decimal(f"38.{random.randint(100000, 999999)}"),
                speed=Decimal(f"{random.randint(0, 120)}.{random.randint(0, 9)}"),
                direction=random.randint(0, 360),
                is_moving=random.choice([True, False]),
                accuracy_radius=random.randint(5, 50),
                parking=random.choice([True, False]),
                park_duration=random.randint(0, 3600) if random.choice([True, False]) else None,
                total_distance=random.randint(0, 100000),
                gps_time=datetime.now() - timedelta(hours=j),
                server_arrived_time=datetime.now() - timedelta(hours=j, minutes=5),
                update_time=datetime.now() - timedelta(hours=j, minutes=2),
                valid_position_time=datetime.now() - timedelta(hours=j, minutes=1),
                raw_payload={"timestamp": (datetime.now() - timedelta(hours=j)).isoformat(), "device_id": gps_devices[i].external_device_id}
            )
            location_logs.append(log)
    
    # Documents for trucks and drivers
    documents = []
    for truck in trucks[:10]:
        doc = Document(
            document_type=DocumentTypeEnum.LIBRE,
            entity_type=DocumentEntityType.TRUCK,
            truck_id=truck.id,
            status=random.choice([DocumentStatusEnum.PENDING, DocumentStatusEnum.APPROVED]),
            file_path=f"/documents/truck/{truck.id}/libre_{uuid4()}.pdf",
            file_ext="pdf",
            expired_at=datetime.now() + timedelta(days=365) if random.choice([True, False]) else None,
            rejection_reason=f"Reason {random.randint(1, 5)}" if random.choice([True, False]) else None
        )
        documents.append(doc)
    
    for driver in drivers[:10]:
        doc = Document(
            document_type=DocumentTypeEnum.DRIVER_LICENSE,
            entity_type=DocumentEntityType.DRIVER,
            driver_id=driver.id,
            status=random.choice([DocumentStatusEnum.PENDING, DocumentStatusEnum.APPROVED]),
            file_path=f"/documents/driver/{driver.id}/license_{uuid4()}.pdf",
            file_ext="pdf",
            expired_at=datetime.now() + timedelta(days=365) if random.choice([True, False]) else None,
            rejection_reason=f"Reason {random.randint(1, 5)}" if random.choice([True, False]) else None
        )
        documents.append(doc)
    
    # OTP codes - will be created after users are committed
    otps = []
    
    # Captcha codes
    captchas = []
    for i in range(10):
        captcha = Captcha(
            solution=f"{random.randint(1000, 9999)}",
            expires_at=datetime.now() + timedelta(minutes=5)
        )
        captchas.append(captcha)
    
    # Audit Logs
    audit_logs = []
    for i in range(20):
        log = AuditLog(
            user_id=random.choice(users).id,
            table_name=random.choice(["ship", "truck", "driver", "container"]),
            record_id=random.randint(1, 100),
            action=random.choice(["CREATE", "UPDATE", "DELETE"]),
            old_data={"field": "old_value"} if random.choice([True, False]) else None,
            new_data={"field": "new_value"} if random.choice([True, False]) else None,
            changes={"field": {"old": "old_value", "new": "new_value"}} if random.choice([True, False]) else None,
            organization_id=random.choice(organizations).id
        )
        audit_logs.append(log)
    
    return {
        'organizations': organizations,
        'users': users,
        'backoffice_profiles': backoffice_profiles,
        'transporter_profiles': transporter_profiles,
        'shipper_profiles': shipper_profiles,
        'gps_devices': gps_devices,
        'trucks': trucks,
        'drivers': drivers,
        'containers': containers,
        'price_quotes': price_quotes,
        'ships': ships,
        'ship_items': ship_items,
        'ship_documents': ship_documents,
        'ship_item_documents': ship_item_documents,
        'ship_item_containers': ship_item_containers,
        'payments': payments,
        'payment_ships': payment_ships,
        'location_logs': location_logs,
        'documents': documents,
        'otps': otps,
        'captchas': captchas,
        'audit_logs': audit_logs
    }

def seed_database():
    """Seed the database with comprehensive test data"""
    print("Creating comprehensive seed data...")
    
    # Get database session with error handling
    try:
        db = next(get_db())
        print("Database connection established.")
    except Exception as e:
        print(f"❌ Failed to connect to database: {e}")
        print("Please check your database configuration in .env file")
        return
    
    try:
        # Clear existing data (in correct order to respect foreign keys)
        print("Clearing existing data...")
        db.query(AuditLog).delete()
        db.query(Captcha).delete()
        db.query(Otp).delete()
        db.query(Document).delete()
        db.query(LocationLog).delete()
        db.query(PaymentShip).delete()
        db.query(Payment).delete()
        db.query(ShipItemContainer).delete()
        db.query(ShipItemDocument).delete()
        db.query(ShipDocument).delete()
        db.query(ShipItem).delete()
        db.query(Ship).delete()
        db.query(Container).delete()
        db.query(PriceQuote).delete()
        db.query(Driver).delete()
        db.query(Truck).delete()
        db.query(GPSDevice).delete()
        db.query(ShipperUser).delete()
        db.query(TransporterUser).delete()
        db.query(BackOffice).delete()
        db.query(User).delete()
        db.query(Organization).delete()
        
        db.commit()
        print("Existing data cleared.")
        
        # Create new data
        print("Creating new seed data...")
        data = create_comprehensive_seed_data()
        
        # Add in correct order (parents first)
        db.add_all(data['organizations'])
        db.commit()
        
        # Refresh organizations to get their IDs
        for org in data['organizations']:
            db.refresh(org)
        
        # Update user organization IDs and add users
        for user in data['users']:
            if user.user_type == UserTypeEnum.BACKOFFICE:
                user.organization_id = data['organizations'][0].id
            elif user.user_type == UserTypeEnum.TRANSPORTER:
                idx = next(i for i, u in enumerate(data['users']) if u.username == user.username) - 2
                user.organization_id = data['organizations'][1 + idx].id
            elif user.user_type == UserTypeEnum.SHIPPER:
                idx = next(i for i, u in enumerate(data['users']) if u.username == user.username) - 5
                user.organization_id = data['organizations'][4 + idx].id
        
        db.add_all(data['users'])
        db.commit()
        
        # Refresh all entities to get their IDs
        for user in data['users']:
            db.refresh(user)
        
        # Create ShipItemContainer relationships now that we have IDs
        for i, item in enumerate(data['ship_items']):
            for j in range(random.randint(1, 2)):
                container_idx = (i * 2 + j) % len(data['containers'])
                relation = ShipItemContainer(
                    ship_item_id=item.id,
                    container_id=data['containers'][container_idx].id
                )
                data['ship_item_containers'].append(relation)
        
        # Create OTP codes now that users have IDs
        for i, user in enumerate(data['users'][:5]):
            otp = Otp(
                user_id=user.id,
                code=f"{random.randint(100000, 999999)}",
                expires_at=datetime.now() + timedelta(minutes=10)
            )
            data['otps'].append(otp)
        
        # Update profile user IDs
        for profile in data['backoffice_profiles']:
            profile.user_id = data['users'][0].id if profile == data['backoffice_profiles'][0] else data['users'][1].id
        
        for i, profile in enumerate(data['transporter_profiles']):
            profile.user_id = data['users'][2 + i].id
        
        for i, profile in enumerate(data['shipper_profiles']):
            profile.user_id = data['users'][5 + i].id
        
        # Update organization_id for all entities that use TenantMixin
        for device in data['gps_devices']:
            device.organization_id = data['organizations'][1 + (data['gps_devices'].index(device) % 3)].id
        
        for truck in data['trucks']:
            truck.organization_id = data['organizations'][1 + (data['trucks'].index(truck) % 3)].id
        
        for driver in data['drivers']:
            driver.organization_id = data['organizations'][1 + (data['drivers'].index(driver) % 3)].id
        
        for container in data['containers']:
            container.organization_id = data['organizations'][4 + (data['containers'].index(container) % 3)].id
        
        for quote in data['price_quotes']:
            quote.organization_id = data['organizations'][1 + (data['price_quotes'].index(quote) % 3)].id
        
        for ship in data['ships']:
            ship.organization_id = data['organizations'][4 + (data['ships'].index(ship) % 3)].id
            ship.shipper_id = data['organizations'][4 + (data['ships'].index(ship) % 3)].id
        
        for item in data['ship_items']:
            ship_idx = next(i for i, s in enumerate(data['ships']) if s.id == item.ship_id)
            item.organization_id = data['ships'][ship_idx].organization_id
            item.transporter_id = data['organizations'][1 + (data['ship_items'].index(item) % 3)].id
        
        for doc in data['ship_item_documents']:
            ship_item_idx = next(i for i, s in enumerate(data['ship_items']) if s.id == doc.ship_item_id)
            doc.organization_id = data['ship_items'][ship_item_idx].organization_id
        
        for payment in data['payments']:
            # Find the ship item that this payment belongs to
            ship_item = next(si for si in data['ship_items'] if si.payment_id == payment.id)
            payment.organization_id = ship_item.transporter_id
        
        for payment_ship in data['payment_ships']:
            payment_idx = next(i for i, p in enumerate(data['payments']) if p.id == payment_ship.payment_id)
            payment_ship.transporter_id = data['payments'][payment_idx].organization_id
        
        for doc in data['documents']:
            if doc.truck_id:
                truck_idx = next(i for i, t in enumerate(data['trucks']) if t.id == doc.truck_id)
                doc.organization_id = data['trucks'][truck_idx].organization_id
            elif doc.driver_id:
                driver_idx = next(i for i, d in enumerate(data['drivers']) if d.id == doc.driver_id)
                doc.organization_id = data['drivers'][driver_idx].organization_id
        
        # Add remaining data
        db.add_all(data['backoffice_profiles'])
        db.add_all(data['transporter_profiles'])
        db.add_all(data['shipper_profiles'])
        db.add_all(data['gps_devices'])
        db.add_all(data['trucks'])
        db.add_all(data['drivers'])
        db.add_all(data['containers'])
        db.add_all(data['price_quotes'])
        db.add_all(data['ships'])
        db.add_all(data['ship_items'])
        db.add_all(data['ship_documents'])
        db.add_all(data['ship_item_documents'])
        db.add_all(data['ship_item_containers'])
        db.add_all(data['payments'])
        db.add_all(data['payment_ships'])
        db.add_all(data['location_logs'])
        db.add_all(data['documents'])
        db.add_all(data['otps'])
        db.add_all(data['captchas'])
        db.add_all(data['audit_logs'])
        
        db.commit()
        
        print("✅ Database seeded successfully!")
        print("\n📊 Summary of created data:")
        print(f"   Organizations: {len(data['organizations'])}")
        print(f"   Users: {len(data['users'])}")
        print(f"   GPS Devices: {len(data['gps_devices'])}")
        print(f"   Trucks: {len(data['trucks'])}")
        print(f"   Drivers: {len(data['drivers'])}")
        print(f"   Containers: {len(data['containers'])}")
        print(f"   Price Quotes: {len(data['price_quotes'])}")
        print(f"   Ships: {len(data['ships'])}")
        print(f"   Ship Items: {len(data['ship_items'])}")
        print(f"   Ship Documents: {len(data['ship_documents'])}")
        print(f"   Ship Item Documents (PODs): {len(data['ship_item_documents'])}")
        print(f"   Payments: {len(data['payments'])}")
        print(f"   Location Logs: {len(data['location_logs'])}")
        print(f"   Documents: {len(data['documents'])}")
        
        print("\n🔑 Test User Credentials:")
        print("   Admin: admin / admin123")
        print("   Manager: manager / manager1")
        print("   Transporter 1: transporter1 / trans1123")
        print("   Transporter 2: transporter2 / trans2123")
        print("   Transporter 3: transporter3 / trans3123")
        print("   Shipper 1: shipper1 / ship1123")
        print("   Shipper 2: shipper2 / ship2123")
        print("   Shipper 3: shipper3 / ship3123")
        
        print("\n🎯 POD Upload Testing:")
        print(f"   Created {len([d for d in data['ship_item_documents'] if d.document_type == ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY])} POD documents")
        print("   You can test POD upload endpoints with ship_item IDs from the database")
        
    except Exception as e:
        print(f"❌ Error seeding database: {e}")
        db.rollback()
        raise
    finally:
        db.close()

if __name__ == "__main__":
    seed_database()
