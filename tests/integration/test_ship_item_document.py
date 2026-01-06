import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from datetime import datetime, timedelta

from src.main import app
from src.core.db.session import SessionLocal
from src.models.models import ShipItem
from tests.register_users_fixture import UserOrgDataFactory
from tests.test_endpoint_caller import EndpointCaller

from src.domain.enums.shipi_item import ShipItemDocumentTypeEnum
from src.domain.enums.user import UserTypeEnum
from src.domain.enums.location import LocationEnum
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.organization import OrganizationTypeEnum

client = TestClient(app)


@pytest.fixture
def caller():
    """Return a reusable EndpointCaller."""
    return EndpointCaller(client)


@pytest.fixture
def authenticated_shipper(caller):
    """Login as a shipper and set auth tokens."""
    creds = UserOrgDataFactory.get_user_credentials_by_type(UserTypeEnum.SHIPPER, 0)
    res = caller.post("/api/v1/auth/login", body=creds, use_auth=False, expected_status=200)
    auth = res["json"]
    caller.set_auth_tokens(auth["access_token"], auth["refresh_token"])
    print("\n[AUTH LOGIN RESPONSE]", auth)
    return auth


@pytest.fixture
def transporter_org(caller, authenticated_shipper):
    """Create a transporter organization via API."""
    payload = {
        "type": OrganizationTypeEnum.TRANSPORTER.value,
        "name": "Transporter Org",
        "email": "transporter@test.com",
        "phone": "+251911111111"
    }
    res = caller.post("/api/v1/organization/", body=payload, expected_status=201)
    print("\n[ORG CREATE RESPONSE]", res["json"])
    return res["json"]["result"]


@pytest.fixture
def test_ship(caller, authenticated_shipper, transporter_org):
    """Create a ship via API."""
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
            "contact_email": "pickup@test.com"
        },
        "delivery_facility": {
            "country": "Djibouti",
            "region": "Djibouti Port",
            "name": "Delivery Facility",
            "address": "Street 2",
            "contact_name": "Jane",
            "contact_phone_number": "+253700000000",
            "contact_email": "delivery@test.com"
        },
        "shipment_details": {
            "bill_of_lading_number": "BOL-001",
            "pickup_number": "PK-001",
            "delivery_number": "DL-001"
        },
        "transporter_id": transporter_org["id"]
    }

    res = caller.post("/api/v1/ship/", body=payload, expected_status=201)
    print("\n[SHIP CREATE RESPONSE]", res["json"])
    return res["json"]["result"]


@pytest.fixture
def test_ship_item(test_ship, transporter_org, authenticated_shipper):
    """Create a ShipItem directly in DB."""
    db = SessionLocal()
    try:
        item = ShipItem(
            ship_id=test_ship["id"],
            transporter_id=transporter_org["id"],
            organization_id=authenticated_shipper["organization_id"]
        )
        db.add(item)
        db.commit()
        db.refresh(item)
        print("\n[DB SHIP ITEM CREATED]", (item.id, item.ship_id, item.organization_id))
        print("[DB ALL SHIP ITEMS]", [(i.id, i.ship_id) for i in db.execute(select(ShipItem)).scalars()])
        return item
    finally:
        db.close()


def test_create_ship_item_document_success(caller, test_ship_item):
    """Test creating a ship item document via API."""
    ship_item_id = test_ship_item.id
    payload = {
        "document_type": ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY.value,
        "file_path": "/uploads/pod.pdf",
        "file_ext": "pdf",
        "expired_at": (datetime.now() + timedelta(days=365)).isoformat()
    }

    res = caller.post(f"/api/v1/ship-item/{ship_item_id}/documents/", body=payload, expected_status=201)
    print("\n[DOC CREATE RESPONSE]", res["json"])
    assert res["status_code"] == 201


def test_list_ship_item_documents(caller, test_ship_item):
    """Test listing all ship item documents via API."""
    ship_item_id = test_ship_item.id

    # Create multiple documents
    doc_types = [
        ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY.value,
        ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY.value,
        ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY.value
    ]

    for dt in doc_types:
        res = caller.post(
            f"/api/v1/ship-item/{ship_item_id}/documents/",
            body={
                "document_type": dt,
                "file_path": f"/uploads/{dt.lower()}.pdf",
                "file_ext": "pdf"
            },
            expected_status=201
        )
        print("[DOC CREATED FOR LIST TEST]", res["json"])

    # Call the list endpoint
    res = caller.get(f"/api/v1/ship-item/{ship_item_id}/documents/", expected_status=200)
    print("\n[LIST DOCS RESPONSE]", res["json"])

    assert res["status_code"] == 200
    # Ensure all created documents are returned
    assert len(res["json"]) == 3



def test_get_ship_item_document(caller, test_ship_item):
    """Test fetching a specific ship item document metadata via API."""
    ship_item_id = test_ship_item.id

    # First, create a document
    doc_res = caller.post(
        f"/api/v1/ship-item/{ship_item_id}/documents/",
        body={
            "document_type": ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY.value,
            "file_path": "/uploads/other.pdf",
            "file_ext": "pdf"
        },
        expected_status=201
    )
    doc_id = doc_res["json"]["id"]
    print("[DOC CREATED FOR GET TEST]", doc_res["json"])

    # Fetch the document
    res = caller.get(
        f"/api/v1/ship-item/{ship_item_id}/documents/{doc_id}",
        expected_status=200
    )
    print("\n[GET DOC RESPONSE]", res["json"])

    assert res["status_code"] == 200
    assert res["json"]["id"] == doc_id
    assert res["json"]["ship_item_id"] == ship_item_id
    assert res["json"]["document_type"] == ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY.value


def test_update_ship_item_document(caller, test_ship_item):
    """Test updating a ship item document via API."""
    ship_item_id = test_ship_item.id

    # Create a document first
    doc_res = caller.post(
        f"/api/v1/ship-item/{ship_item_id}/documents/",
        body={
            "document_type": ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY.value,
            "file_path": "/uploads/packing.pdf",
            "file_ext": "pdf"
        },
        expected_status=201
    )
    doc_id = doc_res["json"]["id"]
    print("[DOC CREATED FOR UPDATE TEST]", doc_res["json"])

    # Update the document's file_path
    updated_res = caller.patch(
        f"/api/v1/ship-item/{ship_item_id}/documents/{doc_id}",
        body={
            "file_path": "/uploads/packing_updated.pdf"
        },
        expected_status=200
    )
    print("[DOC UPDATED RESPONSE]", updated_res["json"])

    # Assertions
    assert updated_res["status_code"] == 200
    assert updated_res["json"]["id"] == doc_id
    assert updated_res["json"]["file_path"] == "/uploads/packing_updated.pdf"


def test_delete_ship_item_document(caller, test_ship_item):
    """Test soft-deleting a ship item document via API."""
    ship_item_id = test_ship_item.id

    # Create a document first
    doc_res = caller.post(
        f"/api/v1/ship-item/{ship_item_id}/documents/",
        body={
            "document_type": ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY.value,
            "file_path": "/uploads/license.pdf",
            "file_ext": "pdf"
        },
        expected_status=201
    )
    doc_id = doc_res["json"]["id"]
    print("[DOC CREATED FOR DELETE TEST]", doc_res["json"])

    # Soft delete the document
    delete_res = caller.delete(
        f"/api/v1/ship-item/{ship_item_id}/documents/{doc_id}",
        expected_status=204
    )
    print(f"[DOC DELETED] document_id={doc_id}, response_status={delete_res['status_code']}")

    # Try to fetch the deleted document → should return 404
    get_res = caller.get(
        f"/api/v1/ship-item/{ship_item_id}/documents/{doc_id}",
        expected_status=404
    )
    print(f"[GET DELETED DOC] document_id={doc_id}, response_status={get_res['status_code']}")


