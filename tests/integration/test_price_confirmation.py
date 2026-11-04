from src.core.db.session import SessionLocal
from src.domain.enums.container import ContainerStatusEnum
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.user import UserTypeEnum
from src.models.models import Container, Ship
from tests.api_helpers import (
    approve_ship_document,
    create_container,
    create_ship,
    login_as,
    unique,
    upload_ship_document,
)


def _ship_with_container(shipper):
    ship = create_ship(shipper)
    container = create_container(shipper, number=unique("CNT"))
    shipper.post(f"/ship/{ship['id']}/containers", 200, json={"container_ids": [container["id"]]})
    return ship, container


def _approve_required_documents(shipper, cs, ship_id):
    for doc_type in ("BILL_OF_LADING", "PACKING_LIST"):
        approve_ship_document(cs, upload_ship_document(shipper, ship_id, doc_type)["id"])


def test_price_request_requires_approved_documents(user_and_organization_setup):
    shipper = login_as(UserTypeEnum.SHIPPER)
    cs = login_as(UserTypeEnum.CUSTOMER_SUPPORT)
    ship, _ = _ship_with_container(shipper)

    res = shipper.post(f"/ship/ship/{ship['id']}/price-request", 400)
    assert res.json()["code"] == "MISSING_SHIP_DOCUMENTS"

    # Uploaded but not yet reviewed by CS still blocks
    bol = upload_ship_document(shipper, ship["id"], "BILL_OF_LADING")
    upload_ship_document(shipper, ship["id"], "PACKING_LIST")
    approve_ship_document(cs, bol["id"])
    assert shipper.post(f"/ship/ship/{ship['id']}/price-request", 400).json()["code"] == "MISSING_SHIP_DOCUMENTS"


def test_confirm_price_requires_price_request(user_and_organization_setup):
    shipper = login_as(UserTypeEnum.SHIPPER)
    cs = login_as(UserTypeEnum.CUSTOMER_SUPPORT)
    ship, _ = _ship_with_container(shipper)

    res = cs.post(f"/cs/ship/{ship['id']}/confirm-price", 400)
    assert res.json()["code"] == "INVALID_SHIP_STATUS"


def test_confirm_price_requires_every_container_priced(user_and_organization_setup):
    shipper = login_as(UserTypeEnum.SHIPPER)
    cs = login_as(UserTypeEnum.CUSTOMER_SUPPORT)
    ship, _ = _ship_with_container(shipper)
    _approve_required_documents(shipper, cs, ship["id"])
    shipper.post(f"/ship/ship/{ship['id']}/price-request", 200)

    res = cs.post(f"/cs/ship/{ship['id']}/confirm-price", 400)
    assert res.json()["code"] == "CONTAINERS_NOT_PRICED"


def test_confirm_ship_price_updates_status(user_and_organization_setup, sqs_messages):
    shipper = login_as(UserTypeEnum.SHIPPER)
    cs = login_as(UserTypeEnum.CUSTOMER_SUPPORT)
    ship, container = _ship_with_container(shipper)
    _approve_required_documents(shipper, cs, ship["id"])
    shipper.post(f"/ship/ship/{ship['id']}/price-request", 200)

    with SessionLocal() as db:
        assert db.get(Ship, ship["id"]).status == ShipStatusEnum.PRICE_REQUESTED
        assert db.get(Container, container["id"]).status == ContainerStatusEnum.PRICE_REQUESTED

    cs.post("/ship-item/", 201, json={
        "ship_id": ship["id"],
        "transporter_id": user_and_organization_setup["transporter1"].id,
        "container_ids": [container["id"]],
        "computed_price": 1500.0,
    })
    res = cs.post(f"/cs/ship/{ship['id']}/confirm-price", 200).json()

    assert res["status"] is True
    assert f"Ship {ship['id']} price confirmed" in res["success_message"]
    with SessionLocal() as db:
        assert db.get(Ship, ship["id"]).status == ShipStatusEnum.PRICED
        assert db.get(Container, container["id"]).status == ContainerStatusEnum.PRICED
    assert [m["job_type"] for m in sqs_messages][-1] == "send_price_confirmed_email"

    # Confirming twice is rejected
    assert cs.post(f"/cs/ship/{ship['id']}/confirm-price", 400).json()["code"] == "INVALID_SHIP_STATUS"
