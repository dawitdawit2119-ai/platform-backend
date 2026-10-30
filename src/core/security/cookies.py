"""Auth cookie helpers. Behaviour is configured in src/core/settings/auth_settings.py."""
from typing import Optional

from fastapi import Response

from src.core.security.jwt import access_token_expire_seconds, refresh_token_expire_seconds
from src.core.settings.auth_settings import auth_settings

ACCESS_COOKIE = "access_token"
REFRESH_COOKIE = "refresh_token"
_LEGACY_REFRESH_PATH = "/"


def _common() -> dict:
    return {
        "httponly": True,
        "secure": auth_settings.effective_cookie_secure,
        "samesite": auth_settings.cookie_samesite,
        "domain": auth_settings.cookie_domain,
    }


def set_access_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=ACCESS_COOKIE,
        value=token,
        max_age=access_token_expire_seconds(),
        path="/",
        **_common(),
    )


def set_refresh_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE,
        value=token,
        max_age=refresh_token_expire_seconds(),
        path=auth_settings.refresh_cookie_path,
        **_common(),
    )
    _delete_legacy_refresh_cookie(response)


def set_auth_cookies(response: Response, access_token: str, refresh_token: Optional[str]) -> None:
    set_access_cookie(response, access_token)
    if refresh_token:
        set_refresh_cookie(response, refresh_token)


def _delete_legacy_refresh_cookie(response: Response) -> None:
    # Older builds set the refresh cookie on path "/"; a leftover copy would shadow the new one.
    if auth_settings.refresh_cookie_path != _LEGACY_REFRESH_PATH:
        response.delete_cookie(key=REFRESH_COOKIE, path=_LEGACY_REFRESH_PATH, **_common())


def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(key=ACCESS_COOKIE, path="/", **_common())
    response.delete_cookie(key=REFRESH_COOKIE, path=auth_settings.refresh_cookie_path, **_common())
    _delete_legacy_refresh_cookie(response)
