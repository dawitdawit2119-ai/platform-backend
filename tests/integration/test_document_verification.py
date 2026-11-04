"""
Document verification (docs/document-verification.md): records created on upload, the checks job,
the CS queue (claim / approve / reject / reverse) and the uploader's polling endpoint.
The run_document_checks job is called directly instead of going through SQS.
"""
import asyncio
import json

import pytest

from src.core.db.session import SessionLocal
from src.domain.enums.user import UserTypeEnum
from src.domain.enums.verification import VerificationStatusEnum
from src.jobs.run_document_checks import RunDocumentChecks
from src.models.models import ShipDocument
from src.models.verification import DocumentVerification
from tests.api_helpers import create_container, create_ship, login_as, pdf_file, upload_ship_document


def run_checks(verification_id: int, **payload) -> None:
    asyncio.run(RunDocumentChecks().run({"verification_id": verification_id, **payload}))


def _summary(api, subject_type, subject_id, expected=200):
    return api.get(f"/verifications/subject/{subject_type}/{subject_id}", expected).json()


def _checks(summary):
    return {c["code"]: c["status"] for c in summary["checks"]}


@pytest.fixture
def actors(user_and_organization_setup):
    return {
        "shipper": login_as(UserTypeEnum.SHIPPER, 0),
        "shipper2": login_as(UserTypeEnum.SHIPPER, 1),
        "cs": login_as(UserTypeEnum.CUSTOMER_SUPPORT),
        "transporter": login_as(UserTypeEnum.TRANSPORTER, 0),
        "orgs": user_and_organization_setup,
    }


def _bl_upload(actors, container_numbers, sqs_messages=None):
    """Ship with one ISO-valid container and a BoL whose declared fields list `container_numbers`."""
    shipper = actors["shipper"]
    ship = create_ship(shipper)
    container = create_container(shipper, number="CSQU3054383")
    shipper.post(f"/ship/{ship['id']}/containers", 200, json={"container_ids": [container["id"]]})
    declared = json.dumps({
        "bl_number": f"MEDU{ship['id']:06d}", "container_numbers": container_numbers,
        "consignee_name": actors["orgs"]["shipper1"].name,
    })
    doc = upload_ship_document(shipper, ship["id"], "BILL_OF_LADING", declared=declared)
    return ship, doc


def test_ship_document_upload_creates_verification(actors, sqs_messages):
    ship, doc = _bl_upload(actors, ["CSQU3054383"])

    verification = doc["verification"]
    assert verification["status"] == VerificationStatusEnum.PENDING_REVIEW.value
    # The checks job was queued for the new record
    jobs = [m for m in sqs_messages if m.get("job_type") == "run_document_checks"]
    assert jobs and jobs[-1]["payload"]["verification_id"] == verification["id"]

    run_checks(verification["id"])
    summary = _summary(actors["shipper"], "ship_document", doc["id"])
    assert summary["checks_complete"] is True
    checks = _checks(summary)
    assert checks["required_fields"] == "pass"
    assert checks["container_check_digit"] == "pass"
    assert checks["containers_match_ship"] == "pass"


def test_bad_container_check_digit_fails(actors):
    _, doc = _bl_upload(actors, ["CSQU3054384"])  # wrong check digit
    run_checks(doc["verification"]["id"])

    summary = _summary(actors["shipper"], "ship_document", doc["id"])
    checks = _checks(summary)
    assert checks["container_check_digit"] == "fail"
    assert "container_check_digit" in summary["failed_checks"]
    # Rules never reject on their own
    assert summary["status"] == VerificationStatusEnum.PENDING_REVIEW.value


def test_uploader_endpoint_is_owner_only(actors):
    _, doc = _bl_upload(actors, ["CSQU3054383"])

    _summary(actors["shipper"], "ship_document", doc["id"])
    res = actors["shipper2"].get(f"/verifications/subject/ship_document/{doc['id']}")
    assert res.status_code in (403, 404), res.text
    res = actors["transporter"].get(f"/verifications/subject/ship_document/{doc['id']}")
    assert res.status_code in (403, 404), res.text


def test_cs_queue_claim_approve_with_failing_checks(actors):
    cs = actors["cs"]
    _, doc = _bl_upload(actors, ["CSQU3054384"])
    vid = doc["verification"]["id"]
    run_checks(vid)

    queue = cs.get("/cs/verifications", 200, params={"subject_type": "ship_document", "per_page": 100}).json()
    assert vid in [i["id"] for i in queue["items"]]
    detail = cs.get(f"/cs/verifications/{vid}", 200).json()
    assert detail["subject_id"] == doc["id"]

    claimed = cs.post(f"/cs/verifications/{vid}/claim", 200).json()
    assert claimed["assigned_to_user_id"] is not None
    cs.post(f"/cs/verifications/{vid}/unclaim", 200)

    # Hard checks fail: approving needs an explicit override with a note
    res = cs.post(f"/cs/verifications/{vid}/approve", 409, json={})
    assert res.json()["code"] == "CHECKS_FAILING"
    res = cs.post(f"/cs/verifications/{vid}/approve", json={"override": True})
    assert res.status_code in (400, 409, 422), res.text  # note required with override

    approved = cs.post(f"/cs/verifications/{vid}/approve", 200,
                       json={"override": True, "note": "Checked the paper copy; typo in the declared number"}).json()
    assert approved["verification"]["status"] == VerificationStatusEnum.APPROVED.value
    with SessionLocal() as db:
        assert db.get(ShipDocument, doc["id"]).status.value == "approved"

    # A decided record can't be decided again
    res = cs.post(f"/cs/verifications/{vid}/reject", json={"reason_code": "unreadable"})
    assert res.status_code == 409, res.text


def test_cs_reject_updates_document(actors):
    cs, shipper = actors["cs"], actors["shipper"]
    _, doc = _bl_upload(actors, ["CSQU3054383"])
    vid = doc["verification"]["id"]
    run_checks(vid)

    cs.post(f"/cs/verifications/{vid}/reject", 422, json={"reason_code": "not_a_reason"})
    rejected = cs.post(f"/cs/verifications/{vid}/reject", 200,
                       json={"reason_code": "containers_mismatch", "note": "BL lists another box"}).json()
    assert rejected["verification"]["status"] == VerificationStatusEnum.REJECTED.value
    with SessionLocal() as db:
        assert db.get(ShipDocument, doc["id"]).status.value in ("in_active", "rejected")

    summary = _summary(shipper, "ship_document", doc["id"])
    assert summary["rejection_reason_code"] == "containers_mismatch"


def test_reupload_supersedes_previous_record(actors):
    shipper = actors["shipper"]
    ship, doc = _bl_upload(actors, ["CSQU3054383"])
    first_vid = doc["verification"]["id"]

    again = upload_ship_document(shipper, ship["id"], "BILL_OF_LADING",
                                 declared=json.dumps({"bl_number": "X1", "container_numbers": ["CSQU3054383"],
                                                      "consignee_name": "Global Logistics"}))
    assert again["verification"]["id"] != first_vid
    with SessionLocal() as db:
        assert db.get(DocumentVerification, first_vid).status == VerificationStatusEnum.SUPERSEDED
    # The job skips superseded records without failing
    run_checks(first_vid)


def test_reverse_only_for_auto_approved(actors):
    cs = actors["cs"]
    _, doc = _bl_upload(actors, ["CSQU3054383"])
    vid = doc["verification"]["id"]
    run_checks(vid)
    res = cs.post(f"/cs/verifications/{vid}/reverse", json={"reason_code": "other", "note": "spot check"})
    assert res.status_code == 409, res.text

    # Simulate an auto-approval (mode "auto"), then reverse it from the spot-check tab
    with SessionLocal() as db:
        v = db.get(DocumentVerification, vid)
        v.status = VerificationStatusEnum.AUTO_APPROVED
        db.commit()
    reversed_ = cs.post(f"/cs/verifications/{vid}/reverse", 200,
                        json={"reason_code": "suspected_fraud", "note": "Seal number does not exist"}).json()
    assert reversed_["verification"]["status"] == VerificationStatusEnum.REJECTED.value


def test_org_document_with_declared_fields(actors):
    transporter = actors["transporter"]
    declared = {"licence_number": "AA/14/9988", "tin": "0012345678",
                "registered_name": actors["orgs"]["transporter1"].name, "expiry_date": "2030-01-01"}
    res = transporter.post("/organization/documents", 201,
                           data={"document_type": "trade_licence", "declared_fields": json.dumps(declared)},
                           files={"file": pdf_file("licence.pdf")}).json()
    verification = res.get("verification") or (res.get("result") or {}).get("verification")
    assert verification, res
    run_checks(verification["id"])
    with SessionLocal() as db:
        document_id = db.get(DocumentVerification, verification["id"]).subject_id
    checks = _checks(_summary(transporter, "org_document", document_id))
    assert checks["required_fields"] == "pass"
    assert checks["tin_format"] == "pass"
    assert checks["expiry_valid"] == "pass"
    assert checks["name_matches_org"] == "pass"

    # Invalid declared JSON is a client error
    res = transporter.post("/organization/documents", data={"document_type": "other", "declared_fields": "{bad"},
                           files={"file": pdf_file()})
    assert res.status_code in (400, 422), res.text


def test_cs_reference_data_and_stats(actors):
    cs, shipper = actors["cs"], actors["shipper"]
    reasons = cs.get("/cs/verification-reasons", 200).json()
    assert "containers_mismatch" in [r["code"] for r in reasons]
    settings = cs.get("/cs/verification-settings", 200).json()["items"]
    assert all(s["mode"] in ("shadow", "auto", "off") for s in settings)
    assert cs.get("/cs/verifications/stats", 200).json()["status"] is True
    shipper.get("/cs/verifications", 403)
    shipper.get("/cs/verification-settings", 403)
