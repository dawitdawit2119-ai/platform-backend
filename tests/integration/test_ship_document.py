from datetime import datetime, timedelta
import pytest
from fastapi.testclient import TestClient
from src.domain.enums.user import UserTypeEnum
from src.domain.enums.document import ShipDocumentTypeEnum
from src.domain.enums.location import LocationEnum
from src.domain.enums.ship import ShipStatusEnum
from src.main import app
from tests.register_users_fixture import UserOrgDataFactory
from tests.test_endpoint_caller import EndpointCaller


class TestShipDocument:
    """Test ship document endpoints."""

    @pytest.fixture
    def caller(self):
        """Create an EndpointCaller instance."""
        client = TestClient(app)
        return EndpointCaller(client)

    @pytest.fixture
    def authenticated_shipper(self, caller):
        """
        Login as a shipper and return authentication data.
        """
        response = caller.post(
            "/api/v1/auth/login",
            body=UserOrgDataFactory.get_user_credentials_by_type(user_type=UserTypeEnum.SHIPPER, index=0),
            use_auth=False,
            expected_status=200
        )
        auth_data = response["json"]
        caller.set_auth_tokens(auth_data["access_token"], auth_data["refresh_token"])
        return auth_data

    @pytest.fixture
    def test_ship(self, caller, authenticated_shipper):
        """
        Create a test ship and return its data.
        """
        pickup_date = datetime.now() + timedelta(days=7)
        delivery_date = datetime.now() + timedelta(days=14)
        
        ship_data = {
            "origin": LocationEnum.ADDIS_ABABA.value,
            "destination": LocationEnum.DJIBOUTI_PORT.value,
            "pickup_date": pickup_date.isoformat(),
            "delivery_date": delivery_date.isoformat(),
            "pickup_facility": {
                "country": "Ethiopia",
                "region": "Addis Ababa",
                "name": "Test Pickup Facility",
                "address": "123 Test Street",
                "contact_name": "John Doe",
                "contact_phone_number": "+251911234567",
                "contact_email": "pickup@test.com"
            },
            "delivery_facility": {
                "country": "Djibouti",
                "region": "Djibouti Port",
                "name": "Test Delivery Facility",
                "address": "456 Port Road",
                "contact_name": "Jane Doe",
                "contact_phone_number": "+25377889900",
                "contact_email": "delivery@test.com"
            },
            "shipment_details": {
                "bill_of_lading_number": "BOL-12345",
                "pickup_number": "PK-001",
                "delivery_number": "DL-001"
            },
            "status": ShipStatusEnum.CREATED.value
        }

        response = caller.post(
            "/api/v1/ship/",
            body=ship_data,
            expected_status=201
        )
        
        return response["json"]["result"]

    def test_create_ship_document_success(self, caller, authenticated_shipper, test_ship):
        """Test successful creation of a ship document."""
        ship_id = test_ship["id"]
        document_data = {
            "document_type": ShipDocumentTypeEnum.BILL_OF_LADING.value,
            "file_path": "/uploads/documents/bill_of_lading_123.pdf",
            "file_ext": "pdf",
            "expired_at": (datetime.now() + timedelta(days=365)).isoformat()
        }

        response = caller.post(
            f"/api/v1/ship/{ship_id}/documents/",
            body=document_data,
            expected_status=201
        )

        assert response["status_code"] == 201
        assert response["json"]["ship_id"] == ship_id
        assert response["json"]["document_type"] == ShipDocumentTypeEnum.BILL_OF_LADING.value
        assert response["json"]["file_path"] == document_data["file_path"]
        assert response["json"]["file_ext"] == document_data["file_ext"]
        assert "id" in response["json"]
        assert "created_at" in response["json"]

    def test_create_ship_document_duplicate_type(self, caller, authenticated_shipper, test_ship):
        """Test that creating duplicate document type fails."""
        ship_id = test_ship["id"]
        document_data = {
            "document_type": ShipDocumentTypeEnum.COMMERCIAL_INVOICE.value,
            "file_path": "/uploads/documents/invoice_1.pdf",
            "file_ext": "pdf"
        }

        # Create first document
        response1 = caller.post(
            f"/api/v1/ship/{ship_id}/documents/",
            body=document_data,
            expected_status=201
        )
        assert response1["status_code"] == 201

        # Try to create duplicate document type
        response2 = caller.post(
            f"/api/v1/ship/{ship_id}/documents/",
            body=document_data,
            expected_status=400
        )
        
        assert response2["status_code"] == 400
        assert "already exists" in response2["json"]["detail"].lower()

    def test_create_ship_document_invalid_ship(self, caller, authenticated_shipper):
        """Test creating document for non-existent ship."""
        document_data = {
            "document_type": ShipDocumentTypeEnum.PACKING_LIST.value,
            "file_path": "/uploads/documents/packing_list.pdf",
            "file_ext": "pdf"
        }

        response = caller.post(
            "/api/v1/ship/99999/documents/",
            body=document_data,
            expected_status=404
        )

        assert response["status_code"] == 404
        assert "not found" in response["json"]["detail"].lower()

    def test_list_ship_documents_success(self, caller, authenticated_shipper, test_ship):
        """Test listing ship documents."""
        ship_id = test_ship["id"]

        # Create multiple documents
        document_types = [
            ShipDocumentTypeEnum.BILL_OF_LADING.value,
            ShipDocumentTypeEnum.PACKING_LIST.value,
            ShipDocumentTypeEnum.DELIVERY_NOTE.value
        ]

        for doc_type in document_types:
            document_data = {
                "document_type": doc_type,
                "file_path": f"/uploads/documents/{doc_type.lower()}.pdf",
                "file_ext": "pdf"
            }
            caller.post(
                f"/api/v1/ship/{ship_id}/documents/",
                body=document_data,
                expected_status=201
            )

        # List documents
        response = caller.get(
            f"/api/v1/ship/{ship_id}/documents/",
            params={"page": 1, "per_page": 20},
            expected_status=200
        )

        assert response["status_code"] == 200
        assert "items" in response["json"]
        assert "total" in response["json"]
        assert "page" in response["json"]
        assert "per_page" in response["json"]
        assert len(response["json"]["items"]) == 3
        assert response["json"]["total"] == 3

    def test_list_ship_documents_with_filters(self, caller, authenticated_shipper, test_ship):
        """Test listing ship documents with filters."""
        ship_id = test_ship["id"]

        # Create documents of different types
        document_data_1 = {
            "document_type": ShipDocumentTypeEnum.BILL_OF_LADING.value,
            "file_path": "/uploads/documents/bol.pdf",
            "file_ext": "pdf"
        }
        document_data_2 = {
            "document_type": ShipDocumentTypeEnum.COMMERCIAL_INVOICE.value,
            "file_path": "/uploads/documents/invoice.pdf",
            "file_ext": "pdf"
        }

        caller.post(f"/api/v1/ship/{ship_id}/documents/", body=document_data_1, expected_status=201)
        caller.post(f"/api/v1/ship/{ship_id}/documents/", body=document_data_2, expected_status=201)

        # Filter by document type
        response = caller.get(
            f"/api/v1/ship/{ship_id}/documents/",
            params={"page": 1, "per_page": 20, "document_type": ShipDocumentTypeEnum.BILL_OF_LADING.value},
            expected_status=200
        )

        assert response["status_code"] == 200
        assert len(response["json"]["items"]) == 1
        assert response["json"]["items"][0]["document_type"] == ShipDocumentTypeEnum.BILL_OF_LADING.value

    def test_get_ship_document_success(self, caller, authenticated_shipper, test_ship):
        """Test getting a specific ship document."""
        ship_id = test_ship["id"]
        document_data = {
            "document_type": ShipDocumentTypeEnum.INSURANCE_CERTIFICATE.value,
            "file_path": "/uploads/documents/insurance.pdf",
            "file_ext": "pdf",
            "expired_at": (datetime.now() + timedelta(days=180)).isoformat()
        }

        # Create document
        create_response = caller.post(
            f"/api/v1/ship/{ship_id}/documents/",
            body=document_data,
            expected_status=201
        )
        document_id = create_response["json"]["id"]

        # Get document
        response = caller.get(
            f"/api/v1/ship/{ship_id}/documents/{document_id}",
            expected_status=200
        )

        assert response["status_code"] == 200
        assert response["json"]["id"] == document_id
        assert response["json"]["ship_id"] == ship_id
        assert response["json"]["document_type"] == ShipDocumentTypeEnum.INSURANCE_CERTIFICATE.value
        assert response["json"]["file_path"] == document_data["file_path"]

    def test_get_ship_document_not_found(self, caller, authenticated_shipper, test_ship):
        """Test getting non-existent document."""
        ship_id = test_ship["id"]

        response = caller.get(
            f"/api/v1/ship/{ship_id}/documents/99999",
            expected_status=404
        )

        assert response["status_code"] == 404
        assert "not found" in response["json"]["detail"].lower()

    def test_get_ship_document_wrong_ship(self, caller, authenticated_shipper, test_ship):
        """Test getting document with wrong ship_id."""
        ship_id = test_ship["id"]
        document_data = {
            "document_type": ShipDocumentTypeEnum.CUSTOMS_DECLARATION.value,
            "file_path": "/uploads/documents/customs.pdf",
            "file_ext": "pdf"
        }

        # Create document
        create_response = caller.post(
            f"/api/v1/ship/{ship_id}/documents/",
            body=document_data,
            expected_status=201
        )
        document_id = create_response["json"]["id"]

        # Try to get with wrong ship_id
        response = caller.get(
            f"/api/v1/ship/99999/documents/{document_id}",
            expected_status=404
        )

        assert response["status_code"] == 404

    def test_delete_ship_document_success(self, caller, authenticated_shipper, test_ship):
        """Test successful deletion of a ship document."""
        ship_id = test_ship["id"]
        document_data = {
            "document_type": ShipDocumentTypeEnum.LICENSE.value,
            "file_path": "/uploads/documents/license.pdf",
            "file_ext": "pdf"
        }

        # Create document
        create_response = caller.post(
            f"/api/v1/ship/{ship_id}/documents/",
            body=document_data,
            expected_status=201
        )
        document_id = create_response["json"]["id"]

        # Delete document
        response = caller.delete(
            f"/api/v1/ship/{ship_id}/documents/{document_id}",
            expected_status=204
        )

        assert response["status_code"] == 204

        # Verify document is deleted (should return 404)
        get_response = caller.get(
            f"/api/v1/ship/{ship_id}/documents/{document_id}",
            expected_status=404
        )
        assert get_response["status_code"] == 404

    def test_delete_ship_document_not_found(self, caller, authenticated_shipper, test_ship):
        """Test deleting non-existent document."""
        ship_id = test_ship["id"]

        response = caller.delete(
            f"/api/v1/ship/{ship_id}/documents/99999",
            expected_status=404
        )

        assert response["status_code"] == 404

    def test_ship_document_unauthenticated(self, caller, test_ship):
        """Test that unauthenticated requests are rejected."""
        ship_id = test_ship["id"]
        document_data = {
            "document_type": ShipDocumentTypeEnum.PERMIT.value,
            "file_path": "/uploads/documents/permit.pdf",
            "file_ext": "pdf"
        }

        # Try to create without authentication
        response = caller.post(
            f"/api/v1/ship/{ship_id}/documents/",
            body=document_data,
            use_auth=False,
            expected_status=401
        )

        assert response["status_code"] == 401

    def test_ship_document_all_fields(self, caller, authenticated_shipper, test_ship):
        """Test creating document with all optional fields."""
        ship_id = test_ship["id"]
        document_data = {
            "document_type": ShipDocumentTypeEnum.OTHER.value,
            "file_path": "/uploads/documents/other_document.pdf",
            "file_ext": "pdf",
            "expired_at": (datetime.now() + timedelta(days=90)).isoformat(),
            "rejection_reason": None
        }

        response = caller.post(
            f"/api/v1/ship/{ship_id}/documents/",
            body=document_data,
            expected_status=201
        )

        assert response["status_code"] == 201
        assert response["json"]["expired_at"] is not None
        assert "id" in response["json"]
        assert "status" in response["json"]
        assert "created_at" in response["json"]
        assert "updated_at" in response["json"]
