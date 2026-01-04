from datetime import datetime
import pytest
from fastapi.testclient import TestClient
from src.domain.enums.user import UserTypeEnum
from src.main import app
# from tests.register_users_fixture import get_user_credentials_by_type
from tests.register_users_fixture import UserOrgDataFactory
from tests.test_endpoint_caller import EndpointCaller


class TestAuthentication:
    """Test authentication endpoints."""
    
    @pytest.fixture
    def caller(self):
        """Create a EndpointCaller instance."""
        client = TestClient(app)
        return EndpointCaller(client)
    
    @pytest.fixture(scope="class")
    def auth_user(self):
        """
        Performs login once for this class and returns the user data.
        Only accessible by tests inside TestAuthentication.
        """
        # We use a one-off client just for the login setup
        client = TestClient(app)
        response = client.post(
            "/api/v1/auth/login",
            json={
                "email": "test_admin@mail.com",
                "password": "pass123",
                "role": "admin"
            }
        )
        
        if response.status_code != 200:
            pytest.fail(f"Setup login failed: {response.text}")
            
        return response.json()
    
    def test_login_success(self, caller):
        """Test successful login."""
        response = caller.post(
            "/api/v1/auth/login",
            body=UserOrgDataFactory.get_user_credentials_by_type(user_type=UserTypeEnum.ADMIN),
            use_auth=False,
            expected_status=200
        )
        
        assert response["status_code"] == 200
        assert "access_token" in response["json"]
        assert "refresh_token" in response["json"]

        """Test successful login."""
        response = caller.post(
            "/api/v1/auth/login",
            body=UserOrgDataFactory.get_user_credentials_by_type(user_type=UserTypeEnum.SHIPPER),
            use_auth=False,
            expected_status=200
        )
        
        assert response["status_code"] == 200
        assert "access_token" in response["json"]
        assert "refresh_token" in response["json"]

    
    def test_login_invalid_credentials(self, caller):
        """Test login with invalid credentials."""
        response = caller.post(
            "/api/v1/auth/login",
            body={
                "email": "wrong@example.com",
                "password": "wrong",
                "role": "user"
            },
            use_auth=False,
            expected_status=401
        )
        
        assert response["status_code"] == 401
    
    def test_get_me_authenticated(self, caller, auth_user):
        """Test getting current user info when authenticated."""
        # Login first
        caller.set_auth_tokens(auth_user["access_token"], auth_user["refresh_token"])
        
        response = caller.get(
            "/api/v1/auth/me",
            expected_status=200
        )

        assert "id" in response["json"]
        assert response["json"]["email"] == "test_admin@mail.com"
        assert response["status_code"] == 200
    
    def test_get_me_unauthenticated(self, caller):
        """Test getting current user info without authentication."""
        response = caller.get(
            "/api/v1/auth/me",
            use_auth=False,
            expected_status=401
        )
        
        assert response["status_code"] == 401
    
    def test_password_reset_request(self, caller):
        """Test password reset request."""
        response = caller.post(
            "/api/v1/auth/password-reset/request",
            body={"email": "test_admin@mail.com"},
            expected_status=200
        )
        
        assert response["status_code"] == 200
        assert "message" in response["json"]
    
    def test_refresh_token(self, caller, auth_user):
        """Test token refresh endpoint."""
        # Set refresh token in cookies
        response = caller.post(
            "/api/v1/auth/refresh",
            cookies={"refresh_token": auth_user["refresh_token"]},
            expected_status=200
        )
        
        assert response["status_code"] == 200
        assert "access_token" in response["cookies"]
