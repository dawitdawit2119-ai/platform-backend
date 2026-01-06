# Test Framework Documentation

This document provides a comprehensive overview of the testing setup for the platform, including configuration, utilities, fixtures, sample tests, execution instructions, best practices, and security guidelines.

## Configuration

Environment variables used during test execution are defined in `pytest.ini`.

```ini
[pytest]
env =
    ENV=LOCAL
    DB_HOST=localhost
    DB_NAME=platform_db_test
    DB_USERNAME=root
    DB_PORT=5432
    DB_PASSWORD=Alpha323
    ACCESS_TOKEN_EXPIRE_MINUTES=60
    JWT_ALGORITHM=HS256
    JWT_SECRET_KEY=local-secret-key
    S3_BUCKET_NAME=eyasu-local-test
    S3_REGION=eu-north-1
    AWS_ACCESS_KEY_ID=AKIAYM7PNZB65I54C2SR
    AWS_SECRET_ACCESS_KEY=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
    MAIL_FROM=dev-app@wetruck.ai
    MAIL_USERNAME=todd@wetruck.ai
    MAIL_PASSWORD=rcxxfyqihffdwmuf
    MAIL_PORT=465
    MAIL_SERVER=smtp.gmail.com
    OTP_VALIDITY_MINUTES=60
    COMPANY_NAME=WeTruck
    ENABLE_AUTO_MIGRATION=false
```

These settings ensure tests run in an isolated local environment with a dedicated test database and mock external service credentials.

## Test Utilities

### `EndpointCaller` Class (`test_endpoint_caller.py`)

A powerful utility class for testing FastAPI endpoints with full support for authentication (Bearer tokens and cookies), headers, query parameters, and response validation.

#### Key Features
- **Authentication Support**: Bearer token in `Authorization` header and/or cookies
- **Token Management**: Store, clear, and reuse access/refresh tokens
- **HTTP Methods**: GET, POST, PUT, PATCH, DELETE (via convenience methods)
- **Automatic Headers & Cookies**: Handles `Content-Type`, `Accept`, auth headers, and cookie persistence
- **Response Validation**: Optional `expected_status` assertion with detailed error messages
- **Flexible Body Handling**: Accepts dict, list, JSON string, or any serializable object
- **JSON Parsing**: Automatically parses JSON responses when applicable

#### Basic Usage Example

```python
caller = EndpointCaller(TestClient(app))

# Login (no auth needed)
login_resp = caller.post(
    "/api/v1/auth/login",
    body={"email": "admin@mail.com", "password": "pass123", "role": "admin"},
    use_auth=False
)

# Store tokens
caller.set_auth_tokens(
    login_resp["json"]["access_token"],
    login_resp["json"]["refresh_token"]
)

# Authenticated request
profile_resp = caller.get("/api/v1/auth/me", expected_status=200)
assert profile_resp["json"]["email"] == "admin@mail.com"
```

#### Convenience Methods
- `get()`, `post()`, `put()`, `patch()`, `delete()`

## Test Fixtures (`conftest.py`)

### `apply_migrations`
- **Scope**: Session (runs once per test session, `autouse=True`)
- **Purpose**: Applies Alembic migrations before tests start, then drops all tables and cleans up `alembic_version` afterward for full isolation.

### `admin_user`
- **Scope**: Function (fresh per test)
- **Purpose**: Calls `register_admin(db)` to create a consistent admin user in the test database. Returns the created `User` object.

## Sample Tests (`test_authentication.py`)

```python
class TestAuthentication:
    @pytest.fixture
    def caller(self):
        return EndpointCaller(TestClient(app))

    @pytest.fixture(scope="class")
    def auth_user(self):
        # Performs login once per class
        client = TestClient(app)
        response = client.post("/api/v1/auth/login", json={...})
        return response.json()

    def test_login_success(self, caller):
        response = caller.post("/api/v1/auth/login", body={...}, use_auth=False, expected_status=200)
        assert "access_token" in response["json"]

    def test_get_me_authenticated(self, caller, auth_user):
        caller.set_auth_tokens(auth_user["access_token"], auth_user["refresh_token"])
        response = caller.get("/api/v1/auth/me", expected_status=200)
        assert response["json"]["email"] == "admin@mail.com"

    def test_refresh_token(self, caller, auth_user):
        response = caller.post(
            "/api/v1/auth/refresh",
            cookies={"refresh_token": auth_user["refresh_token"]},
            expected_status=200
        )
        assert "access_token" in response["cookies"]
```

## Running Tests

```bash
# Run all tests
pytest

# Run specific file
pytest tests/test_authentication.py

# Run with verbosity
pytest -v

# RUN with detail test functions
pytest -v -rP

# Run with coverage
pytest --cov=src tests/

# Run specific test
pytest tests/test_authentication.py::TestAuthentication::test_login_success
```

## Best Practices

1. **Use `expected_status`** in every `caller` call for clear failure messages.
2. **Set `use_auth=False`** explicitly for public endpoints (e.g., login, password reset).
3. **Call `caller.clear_auth_tokens()`** when a test should not inherit prior authentication state.
4. **Leverage fixtures** like `admin_user` or class-scoped `auth_user` to avoid repeated setup.
5. **Use `@pytest.mark.parametrize`** for testing multiple input variations.
6. **Keep database clean** – the `apply_migrations` fixture ensures full reset after the session.

## Common Patterns

### Standard Authenticated Flow

```python
# Login
login = caller.post("/api/v1/auth/login", body=creds, use_auth=False)

# Store tokens
caller.set_auth_tokens(login["json"]["access_token"], login["json"]["refresh_token"])

# Make protected calls
caller.get("/protected-endpoint", expected_status=200)
```

### Cookie-Based Refresh

```python
caller.post(
    "/api/v1/auth/refresh",
    cookies={"refresh_token": refresh_token},
    expected_status=200
)
```


Ensure the test database (`platform_db_test`) is separate from any development or production database.