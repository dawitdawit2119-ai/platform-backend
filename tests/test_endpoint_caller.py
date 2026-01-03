

"""
Test utilities for dynamically calling FastAPI endpoints with authentication.
"""

import asyncio
from typing import Any, Dict, Optional, Union, Callable
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession
import json


class EndpointCaller:
    """
    Utility class for dynamically calling FastAPI endpoints in tests.
    Supports different authentication methods and response handling.
    """

    def __init__(self, client: TestClient):
        """
        Initialize the test endpoint caller.

        Args:
            client: FastAPI TestClient instance
        """
        self.client = client
        self._auth_tokens = {}
        self._current_user_id = None



    def set_auth_tokens(self, access_token: str, refresh_token: str) -> None:
        """Set authentication tokens for subsequent requests."""
        self._auth_tokens = {
            "access_token": access_token,
            "refresh_token": refresh_token
        }

    def clear_auth_tokens(self) -> None:
        """Clear stored authentication tokens."""
        self._auth_tokens = {}
        self._current_user_id = None

    def set_current_user_id(self, user_id: int) -> None:
        """Set current user ID for context."""
        self._current_user_id = user_id

    def _prepare_headers(
        self,
        use_auth: bool = True,
        custom_headers: Optional[Dict[str, str]] = None
    ) -> Dict[str, str]:
        """
        Prepare headers for the request.

        Args:
            use_auth: Whether to include authentication headers
            custom_headers: Additional headers to include

        Returns:
            Dictionary of headers
        """
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        # Add authentication headers if required
        if use_auth and "access_token" in self._auth_tokens:
            headers["Authorization"] = f"Bearer {self._auth_tokens['access_token']}"

        # Add custom headers
        if custom_headers:
            headers.update(custom_headers)

        return headers

    def _prepare_cookies(
        self,
        use_cookies: bool = True,
        custom_cookies: Optional[Dict[str, str]] = None
    ) -> Dict[str, str]:
        """
        Prepare cookies for the request.

        Args:
            use_cookies: Whether to include authentication cookies
            custom_cookies: Additional cookies to include

        Returns:
            Dictionary of cookies
        """
        cookies = {}

        # Add authentication cookies if required
        if use_cookies:
            if "access_token" in self._auth_tokens:
                cookies["access_token"] = self._auth_tokens["access_token"]
            if "refresh_token" in self._auth_tokens:
                cookies["refresh_token"] = self._auth_tokens["refresh_token"]

        # Add custom cookies
        if custom_cookies:
            cookies.update(custom_cookies)

        return cookies

    def call_endpoint(
        self,
        method: str,
        path: str,
        body: Optional[Any] = None,
        params: Optional[Dict[str, Any]] = None,
        use_auth: bool = True,
        use_cookies: bool = False,
        headers: Optional[Dict[str, str]] = None,
        cookies: Optional[Dict[str, str]] = None,
        follow_redirects: bool = True,
        expected_status: Optional[int] = None,
        parse_json: bool = True
    ) -> Dict[str, Any]:
        
        # 1. Prepare request components
        prepared_headers = self._prepare_headers(use_auth, headers)
        prepared_cookies = self._prepare_cookies(use_cookies, cookies)
        
        # 2. Handle Cookie Persistence (Fixes DeprecationWarning)
        # We clear and update the client instance's cookies directly
        self.client.cookies.clear() 
        if prepared_cookies:
            self.client.cookies.update(prepared_cookies)

        # 3. Process Body
        json_body = None
        data_body = None
        if body is not None:
            if isinstance(body, (dict, list)):
                json_body = body
            elif isinstance(body, str):
                try:
                    json_body = json.loads(body)
                except json.JSONDecodeError:
                    data_body = body
            else:
                json_body = json.loads(json.dumps(body, default=str))

        # 4. Configure Request (Removed 'cookies' from kwargs)
        method = method.upper()
        kwargs = {
            "headers": prepared_headers,
            "follow_redirects": follow_redirects,
        }

        if params:
            kwargs["params"] = params
        if json_body is not None:
            kwargs["json"] = json_body
        elif data_body is not None:
            kwargs["data"] = data_body

        # 5. Execute Request
        client_methods = {
            "GET": self.client.get,
            "POST": self.client.post,
            "PUT": self.client.put,
            "DELETE": self.client.delete,
            "PATCH": self.client.patch,
            "HEAD": self.client.head,
            "OPTIONS": self.client.options,
        }

        if method not in client_methods:
            raise ValueError(f"Unsupported HTTP method: {method}")

        response = client_methods[method](path, **kwargs)

        # 6. Validate and Format Result
        if expected_status is not None:
            assert response.status_code == expected_status, \
                f"Expected {expected_status}, got {response.status_code}. Response: {response.text}"

        result = {
            "status_code": response.status_code,
            "headers": dict(response.headers),
            "cookies": dict(response.cookies),
            "text": response.text,
            "elapsed": response.elapsed,
        }

        if parse_json and "application/json" in response.headers.get("content-type", "").lower():
            try:
                result["json"] = response.json()
            except json.JSONDecodeError:
                result["json"] = None
                result["parse_error"] = True
        else:
            result["json"] = None

        return result
    

    # Convenience methods for common HTTP methods
    def get(
        self,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        **kwargs
    ) -> Dict[str, Any]:
        """Convenience method for GET requests."""
        return self.call_endpoint("GET", path, params=params, **kwargs)

    def post(
        self,
        path: str,
        body: Optional[Any] = None,
        **kwargs
    ) -> Dict[str, Any]:
        """Convenience method for POST requests."""
        return self.call_endpoint("POST", path, body=body, **kwargs)

    def put(
        self,
        path: str,
        body: Optional[Any] = None,
        **kwargs
    ) -> Dict[str, Any]:
        """Convenience method for PUT requests."""
        return self.call_endpoint("PUT", path, body=body, **kwargs)

    def delete(
        self,
        path: str,
        **kwargs
    ) -> Dict[str, Any]:
        """Convenience method for DELETE requests."""
        return self.call_endpoint("DELETE", path, **kwargs)

    def patch(
        self,
        path: str,
        body: Optional[Any] = None,
        **kwargs
    ) -> Dict[str, Any]:
        """Convenience method for PATCH requests."""
        return self.call_endpoint("PATCH", path, body=body, **kwargs)
