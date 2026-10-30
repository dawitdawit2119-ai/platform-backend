"""Authentication hardening settings. Every value can be set from the environment
or .env with the ``AUTH_`` prefix, e.g. ``AUTH_LOGIN_MAX_FAILED_ATTEMPTS=5``."""
from typing import Literal, Optional

from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core.settings.env import Environment
from src.core.settings.settings import settings


class AuthSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="AUTH_",
        extra="ignore",
    )

    # Login throttling
    login_max_failed_attempts: int = 5          # per account (email) before a lockout
    login_lockout_minutes: int = 15             # lockout length; also the window failures are counted in
    login_ip_max_failed_attempts: int = 30      # failed logins per IP inside the window below
    login_ip_window_minutes: int = 15

    # Captcha
    captcha_ttl_seconds: int = 120

    # Password reset codes
    reset_code_length: int = 6                  # digits; schema accepts 6-10
    reset_code_ttl_minutes: int = 15
    reset_code_max_attempts: int = 5            # wrong guesses per code before it is invalidated
    reset_request_max_per_email_per_hour: int = 5
    reset_request_max_per_ip_per_hour: int = 20
    reset_confirm_ip_max_failed_attempts: int = 20
    reset_confirm_ip_window_minutes: int = 15
    reset_code_pepper: str = ""                 # empty -> falls back to JWT_SECRET_KEY

    # Tokens
    refresh_token_expire_days: int = 7
    refresh_reuse_grace_seconds: int = 10       # concurrent refresh from two tabs is not treated as theft

    # Cookies
    cookie_secure: Optional[bool] = None        # None -> True everywhere except ENV=LOCAL
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"  # use "none" if the frontend is on another site
    cookie_domain: Optional[str] = None
    refresh_cookie_path: str = "/api/v1/auth"   # refresh cookie is only sent to /auth/* (refresh, logout)

    @property
    def effective_cookie_secure(self) -> bool:
        if self.cookie_samesite == "none":
            return True  # browsers reject SameSite=None without Secure
        if self.cookie_secure is not None:
            return self.cookie_secure
        return settings.env != Environment.LOCAL

    @property
    def effective_reset_code_pepper(self) -> str:
        return self.reset_code_pepper or settings.jwt_secret_key


auth_settings = AuthSettings()
