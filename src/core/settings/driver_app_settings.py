"""Driver mobile app settings. Every value can be set from the environment or .env with the
``DRIVER_APP_`` prefix, e.g. ``DRIVER_APP_ACCESS_TOKEN_EXPIRE_MINUTES=15``."""
from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict

from src.core.settings.settings import settings


class DriverAppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="DRIVER_APP_",
        extra="ignore",
    )

    # Login codes (SMS OTP)
    login_code_length: int = 6
    login_code_ttl_minutes: int = 5
    login_code_max_attempts: int = 5                 # wrong guesses per code before it is invalidated
    login_request_max_per_phone_per_hour: int = 5
    login_request_max_per_ip_per_hour: int = 30
    login_verify_ip_max_failed_attempts: int = 30
    login_verify_ip_window_minutes: int = 15
    login_verify_phone_max_failed_per_hour: int = 15  # across codes, caps guesses per phone
    code_pepper: str = ""                            # empty -> falls back to JWT_SECRET_KEY

    # Tokens
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 30              # drivers are on the road; avoid frequent re-login
    refresh_reuse_grace_seconds: int = 10

    # Phone GPS pings
    location_min_interval_seconds: int = 20          # pings closer together than this are dropped (429)
    location_max_age_hours: int = 24                 # older client timestamps are rejected
    location_max_future_minutes: int = 5

    # Uploads
    max_upload_mb: int = 15

    # Trips
    recent_trip_days: int = 14

    # Invite SMS
    app_download_url: Optional[str] = None           # link put in the "driver_app_invite" SMS
    invite_max_per_driver_per_day: int = 3

    @property
    def effective_code_pepper(self) -> str:
        return self.code_pepper or settings.jwt_secret_key


driver_app_settings = DriverAppSettings()
