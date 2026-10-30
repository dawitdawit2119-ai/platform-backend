"""Self-registration / KYC onboarding settings. Override with the ``ONBOARDING_`` prefix,
e.g. ``ONBOARDING_SIGNUP_MAX_PER_IP_PER_HOUR=5``."""
from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class OnboardingSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="ONBOARDING_",
        extra="ignore",
    )

    # Tokens
    email_verification_ttl_hours: int = 24
    invite_ttl_hours: int = 72
    token_pepper: str = ""                     # empty -> AUTH_RESET_CODE_PEPPER, then JWT_SECRET_KEY

    # Links in emails (frontend). Empty base url -> PUBLIC_BASE_URL (notification settings).
    frontend_base_url: str = ""
    verify_email_path: str = "/onboarding/verify-email?token={token}"
    accept_invite_path: str = "/onboarding/accept-invite?token={token}"
    login_path: str = "/sign-in"

    # Throttles
    signup_max_per_ip_per_hour: int = 10
    signup_max_per_email_per_hour: int = 3     # above this sign-up silently does nothing (same response)
    resend_max_per_ip_per_hour: int = 10
    resend_max_per_email_per_hour: int = 3
    verify_ip_max_failed_attempts: int = 20
    verify_ip_window_minutes: int = 15
    invite_max_per_org_per_day: int = 20
    invite_accept_ip_max_failed_attempts: int = 20
    invite_accept_ip_window_minutes: int = 15

    # Team
    max_team_members: int = 50                 # active users per organization, invitations included

    @property
    def effective_token_pepper(self) -> str:
        if self.token_pepper:
            return self.token_pepper
        from src.core.settings.auth_settings import auth_settings

        return auth_settings.effective_reset_code_pepper

    def _base(self) -> str:
        base = self.frontend_base_url
        if not base:
            from src.core.settings.notification_settings import notification_settings

            base = notification_settings.public_base_url
        return base.rstrip("/")

    def verify_email_url(self, token: str) -> str:
        return self._base() + self.verify_email_path.format(token=token)

    def accept_invite_url(self, token: str) -> str:
        return self._base() + self.accept_invite_path.format(token=token)

    def login_url(self) -> str:
        return self._base() + self.login_path


onboarding_settings = OnboardingSettings()
