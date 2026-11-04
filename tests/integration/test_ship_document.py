"""Ship documents: multipart upload by the shipper, tenant scoping, CS review."""
from src.domain.enums.user import UserTypeEnum
from tests.api_helpers import (
    Api,
    approve_ship_document,
    create_ship,
    login_as,
    pdf_file,
    upload_ship_document,
)


class TestShipDocument:

    def test_create_ship_document_success(self, user_and_organization_setup, fake_s3):
        shipper = login_as(UserTypeEnum.SHIPPER)
        ship = create_ship(shipper)

        doc = upload_ship_document(shipper, ship["id"], "BILL_OF_LADING")

        assert doc["ship_id"] == ship["id"]
        assert doc["document_type"] == "BILL_OF_LADING"
        assert doc["status"] == "pending"  # CS must review it
        assert doc["file_ext"] == ".pdf"
        assert doc["file_path"] in fake_s3.objects

    def test_reupload_same_type_replaces_while_created(self, user_and_organization_setup):
        shipper = login_as(UserTypeEnum.SHIPPER)
        cs = login_as(UserTypeEnum.CUSTOMER_SUPPORT)
        ship = create_ship(shipper)
        first = upload_ship_document(shipper, ship["id"], "PACKING_LIST")
        approve_ship_document(cs, first["id"])

        second = upload_ship_document(shipper, ship["id"], "PACKING_LIST")

        assert second["id"] == first["id"]
        assert second["status"] == "pending"  # a replaced file goes back to review
        listed = shipper.get(f"/ship/{ship['id']}/documents/", 200).json()
        assert listed["total"] == 1

    def test_create_ship_document_invalid_ship(self, user_and_organization_setup):
        shipper = login_as(UserTypeEnum.SHIPPER)
        upload_ship_document(shipper, 999999, "PACKING_LIST", expected=404)

    def test_create_ship_document_rejects_bad_extension(self, user_and_organization_setup):
        shipper = login_as(UserTypeEnum.SHIPPER)
        ship = create_ship(shipper)
        res = shipper.post(f"/ship/{ship['id']}/documents/", data={"document_type": "OTHER"},
                           files={"file": ("payload.exe", b"MZ", "application/octet-stream")})
        assert res.status_code in (400, 422), res.text

    def test_create_ship_document_invalid_type(self, user_and_organization_setup):
        shipper = login_as(UserTypeEnum.SHIPPER)
        ship = create_ship(shipper)
        shipper.post(f"/ship/{ship['id']}/documents/", 422, data={"document_type": "PERMIT"},
                     files={"file": pdf_file()})

    def test_list_ship_documents_with_filters(self, user_and_organization_setup):
        shipper = login_as(UserTypeEnum.SHIPPER)
        ship = create_ship(shipper)
        for doc_type in ("BILL_OF_LADING", "PACKING_LIST", "OTHER"):
            upload_ship_document(shipper, ship["id"], doc_type)

        everything = shipper.get(f"/ship/{ship['id']}/documents/", 200).json()
        assert everything["total"] == 3

        only_bol = shipper.get(f"/ship/{ship['id']}/documents/", 200,
                               params={"document_type": "BILL_OF_LADING"}).json()
        assert [d["document_type"] for d in only_bol["items"]] == ["BILL_OF_LADING"]

    def test_get_ship_document(self, user_and_organization_setup):
        shipper = login_as(UserTypeEnum.SHIPPER)
        ship = create_ship(shipper)
        doc = upload_ship_document(shipper, ship["id"], "OTHER")

        got = shipper.get(f"/ship/{ship['id']}/documents/{doc['id']}", 200).json()
        assert got["id"] == doc["id"]
        assert got["presigned_url"]

        shipper.get(f"/ship/{ship['id']}/documents/999999", 404)

    def test_get_ship_document_wrong_ship(self, user_and_organization_setup):
        shipper = login_as(UserTypeEnum.SHIPPER)
        ship_a = create_ship(shipper)
        ship_b = create_ship(shipper)
        doc = upload_ship_document(shipper, ship_a["id"], "OTHER")

        shipper.get(f"/ship/{ship_b['id']}/documents/{doc['id']}", 404)

    def test_delete_ship_document(self, user_and_organization_setup):
        shipper = login_as(UserTypeEnum.SHIPPER)
        ship = create_ship(shipper)
        doc = upload_ship_document(shipper, ship["id"], "OTHER")

        shipper.delete(f"/ship/{ship['id']}/documents/{doc['id']}", 204)
        shipper.get(f"/ship/{ship['id']}/documents/{doc['id']}", 404)
        shipper.delete(f"/ship/{ship['id']}/documents/999999", 404)

    def test_other_shipper_cannot_see_documents(self, user_and_organization_setup):
        shipper1 = login_as(UserTypeEnum.SHIPPER, 0)
        shipper2 = login_as(UserTypeEnum.SHIPPER, 1)
        ship = create_ship(shipper1)
        doc = upload_ship_document(shipper1, ship["id"], "OTHER")

        shipper2.get(f"/ship/{ship['id']}/documents/", 404)
        shipper2.get(f"/ship/{ship['id']}/documents/{doc['id']}", 404)
        upload_ship_document(shipper2, ship["id"], "OTHER", expected=404)

    def test_ship_document_unauthenticated(self, user_and_organization_setup):
        shipper = login_as(UserTypeEnum.SHIPPER)
        ship = create_ship(shipper)
        Api().get(f"/ship/{ship['id']}/documents/", 401)

    def test_cs_review_and_rejection_reason(self, user_and_organization_setup):
        shipper = login_as(UserTypeEnum.SHIPPER)
        cs = login_as(UserTypeEnum.CUSTOMER_SUPPORT)
        ship = create_ship(shipper)
        doc = upload_ship_document(shipper, ship["id"], "BILL_OF_LADING")

        # Only approve / in_active are review outcomes
        cs.patch(f"/cs/ship-documents/{doc['id']}", 422, json={"status": "pending"})
        rejected = cs.patch(f"/cs/ship-documents/{doc['id']}", 200,
                            json={"status": "in_active", "rejection_reason": "Unreadable scan"}).json()
        assert rejected["status"] == "in_active"
        assert rejected["rejection_reason"] == "Unreadable scan"

        # Shippers cannot review their own documents
        shipper.patch(f"/cs/ship-documents/{doc['id']}", 403, json={"status": "approved"})
