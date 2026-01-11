import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from datetime import datetime, timedelta

from src.main import app
from src.models.models import ShipItem, Ship

from typing import Generator
from sqlalchemy.orm import Session
from src.core.db.session import get_db

from tests.register_users_fixture import UserOrgDataFactory
from tests.test_endpoint_caller import EndpointCaller

from src.domain.enums.user import UserTypeEnum
from src.domain.enums.location import LocationEnum
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.organization import OrganizationTypeEnum
from src.domain.enums.container import (
    ContainerSizeEnum,
    ContainerTypeEnum,
    ContainerWeightUnitEnum,
)

client = TestClient(app)

# -------------------------------------------------------------------
# Base fixtures
# -------------------------------------------------------------------

@pytest.fixture
def db() -> Generator[Session, None, None]:
    yield from get_db()

@pytest.fixture
def shipper_caller():
    return EndpointCaller(client)


@pytest.fixture
def cs_caller():
    return EndpointCaller(client)


@pytest.fixture
def authenticated_shipper(shipper_caller):
    creds = UserOrgDataFactory.get_user_credentials_by_type(UserTypeEnum.SHIPPER, 0)
    res = shipper_caller.post("/api/v1/auth/login", body=creds, use_auth=False, expected_status=200)
    auth = res["json"]
    shipper_caller.set_auth_tokens(auth["access_token"], auth["refresh_token"])
    return auth


@pytest.fixture
def authenticated_cs_user(cs_caller):
    creds = UserOrgDataFactory.get_user_credentials_by_type(UserTypeEnum.CUSTOMER_SUPPORT, 0)
    res = cs_caller.post("/api/v1/auth/login", body=creds, use_auth=False, expected_status=200)
    auth = res["json"]
    cs_caller.set_auth_tokens(auth["access_token"], auth["refresh_token"])
    return auth

# -------------------------------------------------------------------
# Organization & Ship
# -------------------------------------------------------------------

@pytest.fixture
def transporter_org(shipper_caller, authenticated_shipper):
    payload = {
        "type": OrganizationTypeEnum.TRANSPORTER.value,
        "name": "Transporter Org",
        "email": "transporter@test.com",
        "phone": "+251911111111",
    }
    res = shipper_caller.post("/api/v1/organization/", body=payload, expected_status=201)
    return res["json"]["result"]


@pytest.fixture
def test_ship(shipper_caller, authenticated_shipper, transporter_org):
    payload = {
        "origin": LocationEnum.ADDIS_ABABA.value,
        "destination": LocationEnum.DJIBOUTI_PORT.value,
        "pickup_date": (datetime.now() + timedelta(days=2)).isoformat(),
        "delivery_date": (datetime.now() + timedelta(days=5)).isoformat(),
        "status": ShipStatusEnum.CREATED.value,
        "pickup_facility": {
            "country": "Ethiopia",
            "region": "Addis Ababa",
            "name": "Pickup Facility",
            "address": "Street 1",
            "contact_name": "John",
            "contact_phone_number": "+251900000000",
            "contact_email": "pickup@test.com",
        },
        "delivery_facility": {
            "country": "Djibouti",
            "region": "Djibouti Port",
            "name": "Delivery Facility",
            "address": "Street 2",
            "contact_name": "Jane",
            "contact_phone_number": "+253700000000",
            "contact_email": "delivery@test.com",
        },
        "shipment_details": {
            "bill_of_lading_number": "BOL-001",
            "pickup_number": "PK-001",
            "delivery_number": "DL-001",
        },
        "transporter_id": transporter_org["id"],
    }
    res = shipper_caller.post("/api/v1/ship/", body=payload, expected_status=201)
    return res["json"]["result"]

# -------------------------------------------------------------------
# Container
# -------------------------------------------------------------------

@pytest.fixture
def test_container(shipper_caller, authenticated_shipper):
    payload = {
        "container_number": "CONT-001",
        "container_size": ContainerSizeEnum.TWENTY_FEET.value,
        "container_type": ContainerTypeEnum.DRY.value,
        "gross_weight": 12000,
        "gross_weight_unit": ContainerWeightUnitEnum.KG.value,
        "tare_weight": 2300,
        "is_returning": False,
    }
    res = shipper_caller.post("/api/v1/container/", body=payload, expected_status=201)
    return res["json"]["result"]


@pytest.fixture
def assigned_container(shipper_caller, authenticated_shipper, test_ship, test_container):
    payload = {"container_ids": [test_container["id"]]}
    shipper_caller.post(f"/api/v1/ship/{test_ship['id']}/containers", body=payload, expected_status=200)
    return test_container

# -------------------------------------------------------------------
# Ship Item (CS user only)
# -------------------------------------------------------------------

@pytest.fixture
def test_ship_item(cs_caller, authenticated_cs_user, test_ship, transporter_org, assigned_container):
    payload = {
        "ship_id": test_ship["id"],
        "transporter_id": transporter_org["id"],
        "container_ids": [assigned_container["id"]],
        "computed_price": 1500.0,
    }
    res = cs_caller.post("/api/v1/ship-item/", body=payload, expected_status=201)
    return res["json"]["result"]

# -------------------------------------------------------------------
# Confirm Ship Price (CS user only)
# -------------------------------------------------------------------

@pytest.fixture
def confirmed_ship_price(cs_caller, authenticated_cs_user, test_ship, test_ship_item):
    res = cs_caller.post(f"/api/v1/cs/ship/{test_ship['id']}/confirm-price", body={}, expected_status=200)
    return res["json"]

# -------------------------------------------------------------------
# Tests
# -------------------------------------------------------------------


def test_confirm_ship_price_updates_status(
    confirmed_ship_price,
    test_ship,
    db: Session,
):
    resp = confirmed_ship_price

    assert resp["status"] is True
    assert f"Ship {test_ship['id']} price confirmed" in resp["success_message"]

    ship = db.get(Ship, test_ship["id"])
    assert ship.status == ShipStatusEnum.PRICED

