"""
End-to-end shipment lifecycle through the HTTP API:
create -> price request -> CS pricing -> shipper accepts -> commission paid -> truck/driver ->
picked up -> delivered -> ship completed. Plus tenant isolation, role checks and invalid transitions.
"""
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from src.core.db.session import SessionLocal
from src.domain.enums.pricing import LoadOfferPriceSourceEnum, LoadOfferStatusEnum
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.user import UserTypeEnum
from src.models.finance import QuoteAcceptance
from src.models.models import Payment, PaymentShip, Ship, ShipItem
from src.models.pricing import LoadOffer
from datetime import datetime, timezone
from tests.api_helpers import login_as, pdf_file, priced_ship, seed_truck_and_driver


def _ship_status(ship_id):
    with SessionLocal() as db:
        return db.get(Ship, ship_id).status


def _item_status(item_id):
    with SessionLocal() as db:
        return db.get(ShipItem, item_id).status


@pytest.fixture
def actors(user_and_organization_setup):
    return {
        "shipper": login_as(UserTypeEnum.SHIPPER, 0),
        "shipper2": login_as(UserTypeEnum.SHIPPER, 1),
        "cs": login_as(UserTypeEnum.CUSTOMER_SUPPORT),
        "transporter": login_as(UserTypeEnum.TRANSPORTER, 0),
        "transporter2": login_as(UserTypeEnum.TRANSPORTER, 1),
        "orgs": user_and_organization_setup,
    }


def _accept(actors, data):
    ship_id = data["ship"]["id"]
    actors["shipper"].post(f"/ship/ship/{ship_id}/accept-ship", 200, json={"ship_item_ids": [data["item"]["id"]]})
    with SessionLocal() as db:
        payment_ship = db.scalars(select(PaymentShip).where(PaymentShip.ship_id == ship_id)).one()
        return payment_ship.payment_id


def _pay_commission(actors, ship_id, payment_id):
    actors["transporter"].patch(
        "/transporter/manual-confirmation-request", 200,
        data={"payment_id": payment_id, "ship_id": ship_id, "reference_id": "FT26305ABCDE",
              "amount": "1725", "bank": "cbe"},
        files={"reference_doc_file": pdf_file("receipt.pdf")},
    )
    return actors["cs"].patch(f"/cs/payments/confirm/{payment_id}", 200).json()


def test_full_shipment_lifecycle(actors, sqs_messages):
    shipper, cs, transporter = actors["shipper"], actors["cs"], actors["transporter"]
    transporter_org = actors["orgs"]["transporter1"]

    data = priced_ship(shipper, cs, transporter_org.id, price=50000)
    ship_id, item_id = data["ship"]["id"], data["item"]["id"]
    assert _ship_status(ship_id) == ShipStatusEnum.PRICED

    # Shipper sees the priced quote and accepts it
    priced = shipper.get("/ship-item/shipper", 200).json()
    assert priced  # aggregated priced items are visible to the shipper
    payment_id = _accept(actors, data)

    assert _ship_status(ship_id) == ShipStatusEnum.ACCEPTED_BY_SHIPPER
    assert _item_status(item_id) == ShipItemStatusEnum.ACCEPTED_BY_SHIPPER
    with SessionLocal() as db:
        acceptance = db.scalars(select(QuoteAcceptance).where(QuoteAcceptance.ship_id == ship_id)).one()
        assert acceptance.accepted_ship_item_ids == [item_id]
        payment = db.get(Payment, payment_id)
        # 3% commission + 15% VAT on 50,000 ETB
        assert float(payment.total) == pytest.approx(1725.0)
        assert payment.paid is False
    assert {"send_ship_accepted_email", "send_commission_email"} <= {m["job_type"] for m in sqs_messages}

    # Transporter sees the commission it owes for this ship
    owed = transporter.get(f"/ship/transporter/{ship_id}/payment", 200).json()
    assert [p["id"] for p in owed] == [payment_id]

    # CS cannot confirm before the transporter submitted a receipt
    res = cs.patch(f"/cs/payments/confirm/{payment_id}", 409)
    assert res.json()["code"] == "PAYMENT_NOT_MANUAL"

    confirmed = _pay_commission(actors, ship_id, payment_id)
    assert confirmed["result"]["paid"] is True
    assert confirmed["result"]["ship_ids"] == [ship_id]
    assert _item_status(item_id) == ShipItemStatusEnum.STARTED
    assert _ship_status(ship_id) == ShipStatusEnum.ALLOCATED

    # Paying twice is rejected
    cs.patch(f"/cs/payments/confirm/{payment_id}", 409)

    # Fleet assignment
    truck_id, driver_id = seed_truck_and_driver(transporter_org.id)
    transporter.patch(f"/ship-item/{item_id}/assign_truck", 200, params={"truck_id": truck_id})
    assert _ship_status(ship_id) == ShipStatusEnum.ALLOCATED
    transporter.patch(f"/ship-item/{item_id}/assign_driver", 200, params={"driver_id": driver_id})
    assert _ship_status(ship_id) == ShipStatusEnum.READY_FOR_PICKUP

    # Delivering before pickup documents exist is rejected
    transporter.patch(f"/ship-item/{item_id}/mark-as-picked-up", 200)
    assert _item_status(item_id) == ShipItemStatusEnum.PICKED_UP
    assert _ship_status(ship_id) == ShipStatusEnum.IN_TRANSIT

    res = transporter.patch(f"/ship-item/{item_id}/mark-as-delivered", 400)
    assert "proof_of_delivery" in res.text

    for doc_type in ("proof_of_delivery", "proof_of_delivery_of_document"):
        transporter.post(f"/ship-item/{item_id}/documents/", 201, data={"document_type": doc_type},
                         files={"file": pdf_file(f"{doc_type}.pdf")})
    transporter.patch(f"/ship-item/{item_id}/mark-as-delivered", 200)

    assert _item_status(item_id) == ShipItemStatusEnum.DELIVERED
    assert _ship_status(ship_id) == ShipStatusEnum.COMPLETED
    # Truck and driver are free again
    truck_id2, driver_id2 = truck_id, driver_id
    with SessionLocal() as db:
        from src.models.models import Driver, Truck
        assert db.get(Truck, truck_id2).assigend is False
        assert db.get(Driver, driver_id2).assigend is False

    # Shipper still sees the completed ship's items
    items = shipper.get(f"/ship/{ship_id}/list-accepted-ship-items", 200).json()
    assert [i["id"] for i in items] == [item_id]


def test_accept_cancels_open_offers(actors):
    shipper, cs = actors["shipper"], actors["cs"]
    transporter_org = actors["orgs"]["transporter1"]
    data = priced_ship(shipper, cs, transporter_org.id)
    ship_id = data["ship"]["id"]

    # An automatic offer still open when the shipper accepts must be voided
    with SessionLocal() as db:
        offer = LoadOffer(
            ship_id=ship_id, transporter_id=transporter_org.id, group_key=str(uuid.uuid4()), round=1, rank=1,
            offered_price=40000, currency="ETB", price_source=LoadOfferPriceSourceEnum.QUOTE,
            status=LoadOfferStatusEnum.OFFERED, expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        db.add(offer)
        db.commit()
        offer_id = offer.id

    _accept(actors, data)
    with SessionLocal() as db:
        assert db.get(LoadOffer, offer_id).status == LoadOfferStatusEnum.CANCELLED


def test_tenant_isolation(actors):
    shipper, shipper2, cs = actors["shipper"], actors["shipper2"], actors["cs"]
    transporter, transporter2 = actors["transporter"], actors["transporter2"]
    data = priced_ship(shipper, cs, actors["orgs"]["transporter1"].id)
    ship_id, item_id = data["ship"]["id"], data["item"]["id"]

    # Another shipper cannot read, change, delete or accept the ship
    shipper2.get(f"/ship/{ship_id}", 404)
    shipper2.patch(f"/ship/{ship_id}", 404, json={"shipment_details": None})
    shipper2.delete(f"/ship/{ship_id}", 404)
    shipper2.post(f"/ship/ship/{ship_id}/accept-ship", 404, json={"ship_item_ids": [item_id]})
    listed = shipper2.get("/ship/", 200).json()
    assert ship_id not in [s["id"] for s in listed["items"]]

    payment_id = _accept(actors, data)
    _pay_commission(actors, ship_id, payment_id)

    # The ship is visible to its transporter only
    assert ship_id in [s["id"] for s in transporter.get("/ship/transporter/", 200).json()["items"]]
    assert ship_id not in [s["id"] for s in transporter2.get("/ship/transporter/", 200).json()["items"]]
    transporter2.get(f"/ship/transporter/{ship_id}", 404)
    assert transporter2.get(f"/ship/transporter/{ship_id}/payment", 200).json() == []

    # Another transporter cannot act on the item or claim the payment
    truck_id, _ = seed_truck_and_driver(actors["orgs"]["transporter2"].id)
    res = transporter2.patch(f"/ship-item/{item_id}/assign_truck", params={"truck_id": truck_id})
    assert res.status_code in (403, 404), res.text
    res = transporter2.patch(f"/ship-item/{item_id}/mark-as-picked-up")
    assert res.status_code in (403, 404), res.text

    # A transporter cannot assign another transporter's truck to its own item
    res = transporter.patch(f"/ship-item/{item_id}/assign_truck", params={"truck_id": truck_id})
    assert res.status_code in (400, 404), res.text


def test_wrong_roles_are_forbidden(actors):
    shipper, cs, transporter = actors["shipper"], actors["cs"], actors["transporter"]
    data = priced_ship(shipper, cs, actors["orgs"]["transporter1"].id)
    ship_id, item_id = data["ship"]["id"], data["item"]["id"]

    # Shippers cannot price or confirm payments
    shipper.post(f"/cs/ship/{ship_id}/confirm-price", 403)
    shipper.post("/ship-item/", 403, json={"ship_id": ship_id, "transporter_id": 1, "container_ids": [1],
                                           "computed_price": 1})
    shipper.patch("/cs/payments/confirm/1", 403)
    # Transporters cannot use CS endpoints or the shipper's accept
    transporter.get("/cs/ship/", 403)
    res = transporter.post(f"/ship/ship/{ship_id}/accept-ship", json={"ship_item_ids": [item_id]})
    assert res.status_code in (403, 404), res.text
    # CS cannot drive the transporter workflow
    cs.patch(f"/ship-item/{item_id}/mark-as-picked-up", 403)


def test_invalid_status_transitions(actors):
    shipper, cs, transporter = actors["shipper"], actors["cs"], actors["transporter"]
    data = priced_ship(shipper, cs, actors["orgs"]["transporter1"].id)
    ship_id, item_id = data["ship"]["id"], data["item"]["id"]

    # Price can't be requested again once priced
    assert shipper.post(f"/ship/ship/{ship_id}/price-request", 400).json()["code"] == "INVALID_SHIP_STATUS"
    # Accepting needs at least one item of this ship
    shipper.post(f"/ship/ship/{ship_id}/accept-ship", 422, json={"ship_item_ids": []})
    res = shipper.post(f"/ship/ship/{ship_id}/accept-ship", 400, json={"ship_item_ids": [999999]})
    assert res.json()["code"] == "INVALID_SHIP_ITEMS"

    payment_id = _accept(actors, data)
    # Accepting twice is rejected
    shipper.post(f"/ship/ship/{ship_id}/accept-ship", 400, json={"ship_item_ids": [item_id]})

    # Before the commission is paid the trip can't start
    res = transporter.patch(f"/ship-item/{item_id}/mark-as-picked-up", 400)
    assert res.json()["code"] == "SHIP_ITEM_RESTRICTED_STATUS"
    transporter.patch(f"/ship-item/{item_id}/mark-as-delivered", 400)

    _pay_commission(actors, ship_id, payment_id)
    # Picked up needs truck and driver
    res = transporter.patch(f"/ship-item/{item_id}/mark-as-picked-up", 400)
    assert res.json()["code"] == "SHIP_ITEM_TRUCK_DRIVER_REQUIRED"


def test_forty_foot_container_needs_flatbed(actors):
    from src.domain.enums.truck import TruckTypeEnum
    from tests.api_helpers import approve_ship_document, create_container, create_ship, unique, upload_ship_document

    shipper, cs, transporter = actors["shipper"], actors["cs"], actors["transporter"]
    transporter_org = actors["orgs"]["transporter1"]
    ship = create_ship(shipper)
    container = create_container(shipper, number=unique("CNT"), size="forty_feet")
    shipper.post(f"/ship/{ship['id']}/containers", 200, json={"container_ids": [container["id"]]})
    for doc_type in ("BILL_OF_LADING", "PACKING_LIST"):
        approve_ship_document(cs, upload_ship_document(shipper, ship["id"], doc_type)["id"])
    shipper.post(f"/ship/ship/{ship['id']}/price-request", 200)
    item = cs.post("/ship-item/", 201, json={"ship_id": ship["id"], "transporter_id": transporter_org.id,
                                              "container_ids": [container["id"]], "computed_price": 80000}).json()["result"]
    cs.post(f"/cs/ship/{ship['id']}/confirm-price", 200)
    data = {"ship": ship, "item": item}
    _pay_commission(actors, ship["id"], _accept(actors, data))

    trailer_id, _ = seed_truck_and_driver(transporter_org.id, TruckTypeEnum.TRAILER)
    res = transporter.patch(f"/ship-item/{item['id']}/assign_truck", 400, params={"truck_id": trailer_id})
    assert res.json()["code"] == "INVALID_TRUCK_TYPE_FOR_CONTAINER"
