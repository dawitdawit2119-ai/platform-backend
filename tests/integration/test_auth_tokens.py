"""Refresh-token rotation, reuse detection, logout and login lockout."""
from sqlalchemy import text

from src.core.db.session import SessionLocal
from src.core.security.password import hash_password
from src.core.settings.auth_settings import auth_settings
from src.domain.enums.user import UserStatusEnum, UserTypeEnum
from src.models.models import User
from tests.api_helpers import Api, login_as, unique
from tests.register_users_fixture import TEST_PASSWORD


def _refresh(token, expected=None):
    return Api().post("/auth/refresh", expected, json={"refresh_token": token})


def test_refresh_rotates_token(user_and_organization_setup):
    shipper = login_as(UserTypeEnum.SHIPPER)
    first = shipper.login["refresh_token"]

    body = _refresh(first, 200).json()
    assert body["access_token"]
    second = body["refresh_token"]
    assert second and second != first
    # The new access token works
    Api(token=body["access_token"]).get("/auth/me", 200)
    # And the rotated token keeps working
    assert _refresh(second, 200).json()["refresh_token"]


def test_cookie_refresh_does_not_return_token_in_body(user_and_organization_setup):
    shipper = login_as(UserTypeEnum.SHIPPER)
    api = Api()
    api.client.cookies.set("refresh_token", shipper.login["refresh_token"])
    res = api.client.post("/api/v1/auth/refresh")
    assert res.status_code == 200, res.text
    assert not res.json().get("refresh_token")
    assert "refresh_token" in res.cookies


def test_refresh_reuse_revokes_family(user_and_organization_setup, monkeypatch):
    monkeypatch.setattr(auth_settings, "refresh_reuse_grace_seconds", 0)
    shipper = login_as(UserTypeEnum.SHIPPER)
    first = shipper.login["refresh_token"]
    second = _refresh(first, 200).json()["refresh_token"]

    # Replaying the already-rotated token looks like theft: 401 and the whole session is revoked
    _refresh(first, 401)
    _refresh(second, 401)


def test_concurrent_refresh_within_grace_is_allowed(user_and_organization_setup, monkeypatch):
    monkeypatch.setattr(auth_settings, "refresh_reuse_grace_seconds", 60)
    shipper = login_as(UserTypeEnum.SHIPPER)
    first = shipper.login["refresh_token"]
    second = _refresh(first, 200).json()["refresh_token"]

    # A second tab using the old token right away gets an access token, not a logout
    again = _refresh(first, 200).json()
    assert again["access_token"]
    _refresh(second, 200)


def test_invalid_refresh_tokens(user_and_organization_setup):
    _refresh("not-a-jwt", 401)
    Api().post("/auth/refresh", 401)
    # An access token is not a refresh token
    shipper = login_as(UserTypeEnum.SHIPPER)
    _refresh(shipper.login["access_token"], 401)


def test_logout_with_body_token(user_and_organization_setup):
    shipper = login_as(UserTypeEnum.SHIPPER)
    token = shipper.login["refresh_token"]

    Api().post("/auth/logout", 200, json={"refresh_token": token})
    _refresh(token, 401)


def test_logout_all_sessions(user_and_organization_setup):
    a = login_as(UserTypeEnum.SHIPPER, 1)
    b = login_as(UserTypeEnum.SHIPPER, 1)

    Api().post("/auth/logout", 200, params={"all": "true"}, json={"refresh_token": a.login["refresh_token"]})
    _refresh(a.login["refresh_token"], 401)
    _refresh(b.login["refresh_token"], 401)


def _new_user():
    email = f"{unique('lock')}@test.com"
    with SessionLocal() as db:
        db.add(User(username=email.split("@")[0], email=email, password=hash_password(TEST_PASSWORD),
                    first_name="Lock", last_name="Out", phone="+251900000001",
                    user_type=UserTypeEnum.CUSTOMER_SUPPORT, status=UserStatusEnum.ACTIVE))
        db.commit()
        db.execute(text("UPDATE \"user\" SET updated_at = now() - interval '1 minute' WHERE email = :e"), {"e": email})
        db.commit()
    return email


def _login(email, password, ip="10.9.8.7"):
    # Its own client IP so these failures don't count against other tests' IP limit
    from fastapi.testclient import TestClient
    from src.main import app
    client = TestClient(app, client=(ip, 50000))
    return client.post("/api/v1/auth/login", json={
        "email": email, "password": password, "role": "cs", "captcha_id": "x", "captcha_solution": "x",
    })


def test_lockout_after_repeated_failures(user_and_organization_setup):
    email = _new_user()
    for _ in range(auth_settings.login_max_failed_attempts):
        res = _login(email, "WrongPass999")
        assert res.status_code == 401, res.text
        assert res.json()["code"] == "INVALID_CREDENTIALS"

    # Locked: even the right password gets 429 with Retry-After
    res = _login(email, TEST_PASSWORD)
    assert res.status_code == 429, res.text
    retry_after = int(res.headers["Retry-After"])
    assert 0 < retry_after <= auth_settings.login_lockout_minutes * 60


def test_successful_login_clears_failures(user_and_organization_setup):
    email = _new_user()
    for _ in range(auth_settings.login_max_failed_attempts - 1):
        assert _login(email, "WrongPass999").status_code == 401
    assert _login(email, TEST_PASSWORD).status_code == 200
    # The counter restarted: one more failure does not lock
    assert _login(email, "WrongPass999").status_code == 401
    assert _login(email, TEST_PASSWORD).status_code == 200


def test_unknown_email_and_wrong_role_look_the_same(user_and_organization_setup):
    unknown = _login("nobody@test.com", "WrongPass999", ip="10.9.8.6")
    wrong_role = _login("test_shipper1@mail.com", TEST_PASSWORD, ip="10.9.8.6")  # shipper logging in as cs
    assert unknown.status_code == wrong_role.status_code == 401
    assert unknown.json()["code"] == wrong_role.json()["code"] == "INVALID_CREDENTIALS"
