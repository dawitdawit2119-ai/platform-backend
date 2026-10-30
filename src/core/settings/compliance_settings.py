"""
Settings for customs, detention & demurrage and the compliance calendar.

Override with environment variables (or .env) using the COMPLIANCE_ prefix, e.g.
COMPLIANCE_DEMURRAGE_WARNING_DAYS='[5,3,1]', COMPLIANCE_REQUIRED_TRUCK_ITEMS='["insurance","annual_inspection"]'.
"""
from __future__ import annotations

from typing import List

from pydantic_settings import BaseSettings, SettingsConfigDict


class ComplianceSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="COMPLIANCE_",
        extra="ignore",
    )

    # Ethiopia and Djibouti are both UTC+3 with no DST; "days" are counted on this local calendar.
    local_utc_offset_hours: int = 3

    # --- Detention & demurrage ---
    default_free_time_currency: str = "USD"
    demurrage_warning_days: List[int] = [3, 1]       # warn when this many free days are left
    demurrage_warn_daily_when_accruing: bool = True  # then every day once charges accrue
    demurrage_default_projection_days: int = 7
    # Count the discharge / gate-out day itself as day 1 (shipping line convention)
    demurrage_count_start_day: bool = True

    # --- Compliance calendar ---
    compliance_reminder_days: List[int] = [30, 7, 1]   # plus a reminder on the day it expires
    compliance_calendar_default_window_days: int = 60
    # Items that must exist (and not be expired) for a truck / driver to be "compliant".
    # Empty = only block on items that exist and are expired.
    required_truck_items: List[str] = []
    required_driver_items: List[str] = []

    # --- Document vault ---
    vault_s3_chunk_bytes: int = 1024 * 1024
    vault_max_documents: int = 2000


compliance_settings = ComplianceSettings()
