"""
Numbers for the read-only dashboard / KPI endpoints (src/api/endpoints/dashboards.py).

Override with environment variables (or .env) using the DASHBOARD_ prefix, e.g.
DASHBOARD_CACHE_TTL_SECONDS=30, DASHBOARD_PRICE_REQUEST_STALE_HOURS=12.
"""
from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class DashboardSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="DASHBOARD_",
        extra="ignore",
    )

    # Day bucketing for time series (PostgreSQL time zone name; Ethiopia has no DST, UTC+3)
    timezone: str = "Africa/Addis_Ababa"
    utc_offset_hours: int = 3

    default_range_days: int = 30
    max_range_days: int = 366

    # In-process TTL cache keyed by (endpoint, org, params). 0 disables it.
    cache_ttl_seconds: int = 60
    cache_max_entries: int = 512

    # "Waiting on CS": a ship in price_requested longer than this is stale
    price_request_stale_hours: int = 24

    # Payout SLA (delivered -> paid). None = FINANCE_PAYOUT_SLA_HOURS (default 48)
    payout_sla_hours: int | None = None

    # GPS offline threshold for trucks on active trips. None = TRACKING_GPS_OFFLINE_MINUTES (default 60)
    gps_offline_minutes: int | None = None

    # Compliance items expiring within this many days (transporter dashboard)
    compliance_expiry_days: int = 30

    # Demurrage: open free-time clocks are evaluated in Python with the demurrage service;
    # never more than this many rows per request.
    demurrage_max_rows: int = 5000
    # Projection horizon. None = COMPLIANCE_DEMURRAGE_DEFAULT_PROJECTION_DAYS (default 7)
    demurrage_projection_days: int | None = None

    top_n: int = 10
    in_transit_list_limit: int = 50


dashboard_settings = DashboardSettings()
