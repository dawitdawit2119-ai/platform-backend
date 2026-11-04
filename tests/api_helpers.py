"""
Helpers for end-to-end API tests: one logged-in client per actor plus builders for
the common shipment setup steps. Everything goes through the HTTP API unless noted.
"""
import io
import itertools
from datetime import date, datetime, timedelta
from typing import Any, Dict, Optional

from fastapi.testclient import TestClient

from src.core.db.session import SessionLocal
from src.domain.enums.document import DocumentEntityType, DocumentStatusEnum, DocumentTypeEnum
from src.domain.enums.location import LocationEnum
from src.domain.enums.truck import TruckTypeEnum
from src.main import app
from src.models.models import Document, Driver, Truck
from tests.register_users_fixture import RAW_USER_DATA, TEST_PASSWORD

API = "/api/v1"
_counter = itertools.count(1)


def unique(prefix: str) -> str:
    """Unique value per call (tests share one database)."""
    return f"{prefix}{next(_counter):04d}"


class Api:
    """TestClient bound to one user's bearer token."""

    def __init__(self, token: Optional[str] = None, login: Optional[Dict[str, Any]] = None):
        self.client = TestClient(app)
        self.token = token
        self.login = login or {}

    def _headers(self, headers: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        result = {"Accept": "application/json"}
        if self.token:
            result["Authorization"] = f"Bearer {self.token}"
        result.update(headers or {})
        return result

    def request(self, method: str, path: str, expected: Optional[int] = None, headers=None, **kwargs):
        # Each actor authenticates with its bearer token only
        self.client.cookies.clear()
        response = self.client.request(method, f"{API}{path}", headers=self._headers(headers), **kwargs)
        if expected is not None:
            assert response.status_code == expected, (
                f"{method} {path}: expected {expected}, got {response.status_code}: {response.text}"
            )
        return response

    def get(self, path, expected=None, **kw):
        return self.request("GET", path, expected, **kw)

    def post(self, path, expected=None, **kw):
        return self.request("POST", path, expected, **kw)

    def patch(self, path, expected=None, **kw):
        return self.request("PATCH", path, expected, **kw)

    def delete(self, path, expected=None, **kw):
        return self.request("DELETE", path, expected, **kw)


def login_as(user_type, index: int = 0) -> Api:
    user = [u for u in RAW_USER_DATA if u["user_type"] == user_type][index]
    api = Api()
    body = {
        "email": user["email"],
        "password": TEST_PASSWORD,
        "role": user["user_type"].value,
        "captcha_id": "test",
        "captcha_solution": "test",
    }
    data = api.post("/auth/login", 200, json=body).json()
    api.token = data["access_token"]
    api.login = data
    return api


def pdf_file(name: str = "doc.pdf", content: bytes = b"%PDF-1.4 test document"):
    return (name, io.BytesIO(content), "application/pdf")


# --------------------------------------------------------------------------- shipment builders

def create_ship(shipper: Api) -> Dict[str, Any]:
    payload = {
        "origin": LocationEnum.DJIBOUTI_PORT.value,
        "destination": LocationEnum.ADDIS_ABABA.value,
        "pickup_date": (datetime.now() + timedelta(days=2)).isoformat(),
        "delivery_date": (datetime.now() + timedelta(days=6)).isoformat(),
        "pickup_facility": {
            "country": "Djibouti", "region": "Djibouti", "name": "Port", "address": "Quay 1",
            "contact_name": "Ali", "contact_phone_number": "+25377000000", "contact_email": "port@test.com",
        },
        "delivery_facility": {
            "country": "Ethiopia", "region": "Addis Ababa", "name": "Warehouse", "address": "Bole",
            "contact_name": "Abebe", "contact_phone_number": "+251911000000", "contact_email": "wh@test.com",
        },
        "shipment_details": {
            "bill_of_lading_number": unique("BOL"), "pickup_number": unique("PK"), "delivery_number": unique("DL"),
        },
        "status": "created",
    }
    return shipper.post("/ship/", 201, json=payload).json()["result"]


def create_container(shipper: Api, *, number: str = "MSCU1234565", size: str = "twenty_feet",
                     is_returning: bool = False) -> Dict[str, Any]:
    payload = {
        "container_number": number,
        "container_size": size,
        "container_type": "dry",
        "gross_weight": 12000,
        "gross_weight_unit": "kg",
        "tare_weight": 2300,
        "is_returning": is_returning,
    }
    return shipper.post("/container/", 201, json=payload).json()["result"]


def upload_ship_document(shipper: Api, ship_id: int, document_type: str, declared: Optional[str] = None,
                         expected: int = 201) -> Dict[str, Any]:
    data = {"document_type": document_type}
    if declared is not None:
        data["declared_fields"] = declared
    response = shipper.post(f"/ship/{ship_id}/documents/", expected, data=data,
                            files={"file": pdf_file(f"{document_type}.pdf")})
    return response.json()


def approve_ship_document(cs: Api, document_id: int) -> Dict[str, Any]:
    return cs.patch(f"/cs/ship-documents/{document_id}", 200, json={"status": "approved"}).json()


def priced_ship(shipper: Api, cs: Api, transporter_org_id: int, *, price: float = 50000.0) -> Dict[str, Any]:
    """Ship with one container, approved BoL + packing list, price requested, one CS ship item, price confirmed."""
    ship = create_ship(shipper)
    container = create_container(shipper, number=unique("CNT"))
    shipper.post(f"/ship/{ship['id']}/containers", 200, json={"container_ids": [container["id"]]})
    for doc_type in ("BILL_OF_LADING", "PACKING_LIST"):
        doc = upload_ship_document(shipper, ship["id"], doc_type)
        approve_ship_document(cs, doc["id"])
    shipper.post(f"/ship/ship/{ship['id']}/price-request", 200)
    item = cs.post("/ship-item/", 201, json={
        "ship_id": ship["id"],
        "transporter_id": transporter_org_id,
        "container_ids": [container["id"]],
        "computed_price": price,
    }).json()["result"]
    cs.post(f"/cs/ship/{ship['id']}/confirm-price", 200)
    return {"ship": ship, "container": container, "item": item}


def seed_truck_and_driver(organization_id: int, truck_type: TruckTypeEnum = TruckTypeEnum.FLATBED):
    """Truck with an approved Libre and a driver with approved ID + licence (fleet setup, written directly)."""
    tag = unique("")
    with SessionLocal() as db:
        truck = Truck(
            organization_id=organization_id, truck_type=truck_type, vin=f"VIN{tag}".ljust(17, "0")[:17],
            plate_number=f"ET-{tag}", registration_date=date(2020, 1, 1), capacity_quintal=400,
        )
        driver = Driver(
            organization_id=organization_id, first_name="Test", last_name=f"Driver{tag}",
            phone_number=f"+2519{tag.zfill(8)}", email=f"driver{tag}@test.com",
            driver_license_number=f"DL-{tag}",
        )
        db.add_all([truck, driver])
        db.flush()
        docs = [(DocumentTypeEnum.LIBRE, truck.id, None),
                (DocumentTypeEnum.DRIVER_ID, None, driver.id),
                (DocumentTypeEnum.DRIVER_LICENSE, None, driver.id)]
        for doc_type, truck_id, driver_id in docs:
            db.add(Document(
                organization_id=organization_id, document_type=doc_type,
                entity_type=DocumentEntityType.TRUCK if truck_id else DocumentEntityType.DRIVER,
                status=DocumentStatusEnum.APPROVED, file_path=f"test/{doc_type.value}.pdf", file_ext="pdf",
                truck_id=truck_id, driver_id=driver_id,
            ))
        db.commit()
        return truck.id, driver.id
