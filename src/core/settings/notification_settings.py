"""
Settings for SMS / Telegram / email notifications, the Telegram bot and tracking links.

All values come from the environment (or .env). Nothing here is required: with no
configuration every provider falls back to a console/mock provider that only logs.
"""
from __future__ import annotations

from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class NotificationSettings(BaseSettings):
    # ---- SMS -------------------------------------------------------------
    # "console" (log only), "afromessage" (HTTP gateway). Empty = auto:
    # console in LOCAL or when no token is configured, otherwise afromessage.
    sms_provider: str = ""
    afromessage_base_url: str = "https://api.afromessage.com/api/send"
    afromessage_token: str = ""
    afromessage_identifier_id: str = ""   # AfroMessage "from" (identifier id)
    afromessage_sender_name: str = ""     # AfroMessage "sender" (approved sender name)
    afromessage_http_method: str = "POST"  # "POST" (JSON body) or "GET" (query string)
    sms_timeout_seconds: float = 10.0

    # ---- Telegram --------------------------------------------------------
    # "telegram" or "mock". Empty = auto: mock when no bot token.
    telegram_provider: str = ""
    telegram_bot_token: str = ""
    telegram_bot_username: str = ""          # without "@", used for t.me deep links
    telegram_api_base_url: str = "https://api.telegram.org"
    telegram_webhook_path_secret: str = ""   # /webhooks/telegram/{secret}
    telegram_webhook_header_secret: str = ""  # X-Telegram-Bot-Api-Secret-Token
    telegram_link_code_ttl_minutes: int = 15
    telegram_timeout_seconds: float = 10.0

    # ---- Email -----------------------------------------------------------
    # "smtp" (existing src.email.sender) or "console". Empty = auto: console in LOCAL.
    notification_email_provider: str = ""

    # ---- Behaviour -------------------------------------------------------
    notification_default_language: str = "en"   # "am" or "en"
    notification_dedupe_window_hours: int = 24
    notification_max_attempts: int = 5
    notification_quiet_hours_timezone: str = "Africa/Addis_Ababa"

    # ---- Tracking links --------------------------------------------------
    public_base_url: str = "http://localhost:3000"  # frontend that serves /track/{tracking_number}
    tracking_share_max_per_ship_per_day: int = 5
    tracking_share_max_phones: int = 5

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # ---- helpers ---------------------------------------------------------
    @staticmethod
    def _is_local() -> bool:
        try:
            from src.core.settings.env import Environment
            from src.core.settings.settings import settings

            return settings.env == Environment.LOCAL
        except Exception:  # pragma: no cover - settings not loadable (tests)
            return True

    def effective_sms_provider(self) -> str:
        if self.sms_provider:
            return self.sms_provider.lower()
        if self._is_local() or not self.afromessage_token:
            return "console"
        return "afromessage"

    def effective_telegram_provider(self) -> str:
        if self.telegram_provider:
            return self.telegram_provider.lower()
        return "telegram" if self.telegram_bot_token else "mock"

    def effective_email_provider(self) -> str:
        if self.notification_email_provider:
            return self.notification_email_provider.lower()
        return "console" if self._is_local() else "smtp"

    def telegram_deep_link(self, code: str) -> Optional[str]:
        if not self.telegram_bot_username:
            return None
        return f"https://t.me/{self.telegram_bot_username.lstrip('@')}?start={code}"

    def tracking_url(self, tracking_number: str) -> str:
        return f"{self.public_base_url.rstrip('/')}/track/{tracking_number}"


notification_settings = NotificationSettings()
