"""
Commission payments (transporter -> platform, confirmed by CS) and proof of payment
(shipper -> transporter freight, reviewed by the transporter).
"""
import pytest
from sqlalchemy import select

from src.core.db.session import SessionLocal
from src.domain.enums.payment import ConfirmationMethodEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.user import UserTypeEnum
from src.models.models import Payment, PaymentShip, ShipItem
from tests.api_helpers import login_as, pdf_file, priced_ship


@pytest.fixture
def accepted(user_and_organization_setup):
    """A ship accepted by shipper1, carried by transporter1, commission not yet paid."""
    shipper = login_as(UserTypeEnum.SHIPPER, 0)
    cs = login_as(UserTypeEnum.CUSTOMER_SUPPORT)
    data = priced_ship(shipper, cs, user_and_organization_setup["transporter1"].id, price=20000)
    ship_id, item_id = data["ship"]["id"], data["item"]["id"]
    shipper.post(f"/ship/ship/{ship_id}/accept-ship", 200, json={"ship_item_ids": [item_id]})
    with SessionLocal() as db:
        payment_id = db.scalars(select(PaymentShip.payment_id).where(PaymentShip.ship_id == ship_id)).one()
    return {
        "shipper": shipper, "cs": cs,
        "transporter": login_as(UserTypeEnum.TRANSPORTER, 0),
        "transporter2": login_as(UserTypeEnum.TRANSPORTER, 1),
        "ship_id": ship_id, "item_id": item_id, "payment_id": payment_id,
    }


def _submit_receipt(api, ship_id, payment_id, expected=200, **extra):
    data = {"payment_id": payment_id, "ship_id": ship_id, "reference_id": "FT26305XYZ12", "amount": "690",
            "bank": "CBE", "account_suffix": " 12345678 "}
    data.update(extra)
    return api.patch("/transporter/manual-confirmation-request", expected, data=data,
                     files={"reference_doc_file": pdf_file("receipt.pdf")})


def test_manual_commission_payment_flow(accepted, sqs_messages):
    t, cs = accepted["transporter"], accepted["cs"]
    ship_id, payment_id, item_id = accepted["ship_id"], accepted["payment_id"], accepted["item_id"]

    res = _submit_receipt(t, ship_id, payment_id).json()
    assert res["payment_id"] == payment_id
    assert res["verification"]  # a verification record was opened for CS
    with SessionLocal() as db:
        payment = db.get(Payment, payment_id)
        assert payment.confirmation_method == ConfirmationMethodEnum.MANUAL
        details = payment.manual_payment_details
        assert details["reference_id"] == "FT26305XYZ12"
        assert details["bank"] == "cbe"                 # normalised
        assert details["account_suffix"] == "12345678"  # trimmed
        assert details["reference_doc"]

    # Submitting twice is rejected while it waits for CS
    _submit_receipt(t, ship_id, payment_id, expected=409)

    # CS sees it in the payment list
    listed = cs.get("/cs/payments", 200).json()
    assert payment_id in [p["id"] for p in listed["items"]]

    confirmed = cs.patch(f"/cs/payments/confirm/{payment_id}", 200).json()
    assert confirmed["result"] == {"payment_id": payment_id, "paid": True, "ship_ids": [ship_id]}
    with SessionLocal() as db:
        assert db.get(Payment, payment_id).paid is True
        assert db.get(ShipItem, item_id).status == ShipItemStatusEnum.STARTED

    # Paid payments can't be resubmitted or confirmed again
    res = _submit_receipt(t, ship_id, payment_id, expected=400)
    assert res.json()["code"] == "NO_UNPAID_PAYMENT"
    cs.patch(f"/cs/payments/confirm/{payment_id}", 409)

    # The transporter can download its receipt; others cannot
    receipt = t.get(f"/payment/receipt/{payment_id}")
    assert receipt.status_code == 200, receipt.text
    assert receipt.headers["content-type"].startswith("application/pdf")
    assert accepted["transporter2"].get(f"/payment/receipt/{payment_id}").status_code in (403, 404)


def test_confirm_requires_manual_submission(accepted):
    cs = accepted["cs"]
    res = cs.patch(f"/cs/payments/confirm/{accepted['payment_id']}", 409)
    assert res.json()["code"] == "PAYMENT_NOT_MANUAL"

    # Marked manual but no details (e.g. data from an older client)
    with SessionLocal() as db:
        payment = db.get(Payment, accepted["payment_id"])
        payment.confirmation_method = ConfirmationMethodEnum.MANUAL
        payment.manual_payment_details = {}
        db.commit()
    res = cs.patch(f"/cs/payments/confirm/{accepted['payment_id']}", 409)
    assert res.json()["code"] == "PAYMENT_DETAILS_MISSING"

    cs.patch("/cs/payments/confirm/999999", 404)


def test_other_transporter_cannot_submit_receipt(accepted):
    res = _submit_receipt(accepted["transporter2"], accepted["ship_id"], accepted["payment_id"], expected=400)
    assert res.json()["code"] == "NO_UNPAID_PAYMENT"
    with SessionLocal() as db:
        assert db.get(Payment, accepted["payment_id"]).confirmation_method != ConfirmationMethodEnum.MANUAL


def test_proof_of_payment_review(accepted, sqs_messages):
    shipper, t, t2 = accepted["shipper"], accepted["transporter"], accepted["transporter2"]
    item_id = accepted["item_id"]

    summary = shipper.get(f"/ship-item/{item_id}/payment-summary", 200).json()
    assert summary["payment_status"] == "NOT_UPLOADED"

    doc = shipper.post(f"/ship-item/{item_id}/documents/shipper", 201,
                       files={"file": pdf_file("bank-slip.pdf")}).json()
    assert doc["status"].lower() == "pending"
    assert t.get(f"/ship-item/{item_id}/payment-summary", 200).json()["payment_status"] == "PENDING"

    # Only the carrying transporter reviews it; a reason is required to reject
    res = t2.patch(f"/ship-item/{item_id}/documents/{doc['id']}/status", json={"status": "approved"})
    assert res.status_code in (403, 404), res.text
    t.patch(f"/ship-item/{item_id}/documents/{doc['id']}/status", 422, json={"status": "rejected"})
    shipper.patch(f"/ship-item/{item_id}/documents/{doc['id']}/status", 403, json={"status": "approved"})

    rejected = t.patch(f"/ship-item/{item_id}/documents/{doc['id']}/status", 200,
                       json={"status": "REJECTED", "rejection_reason": "Amount does not match"}).json()
    assert rejected["result"]["status"].lower() == "rejected"
    assert shipper.get(f"/ship-item/{item_id}/payment-summary", 200).json()["payment_status"] == "REJECTED"

    second = shipper.post(f"/ship-item/{item_id}/documents/shipper", 201,
                          files={"file": pdf_file("bank-slip-2.pdf")}).json()
    t.patch(f"/ship-item/{item_id}/documents/{second['id']}/status", 200, json={"status": "approved"})
    assert shipper.get(f"/ship-item/{item_id}/payment-summary", 200).json()["payment_status"] == "VERIFIED"

    stats = t.get("/ship-item/documents/stats", 200).json()
    assert stats  # counts by status for the transporter's own items


def test_proof_of_payment_only_by_owning_shipper(accepted):
    shipper2 = login_as(UserTypeEnum.SHIPPER, 1)
    res = shipper2.post(f"/ship-item/{accepted['item_id']}/documents/shipper", files={"file": pdf_file()})
    assert res.status_code in (403, 404), res.text
    res = shipper2.get(f"/ship-item/{accepted['item_id']}/payment-summary")
    assert res.status_code in (403, 404), res.text
