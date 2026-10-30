"""
Settings for incidents, claims and shipment templates.

Override with environment variables (or .env) using the CLAIMS_ prefix, e.g.
CLAIMS_HOLD_PAYABLE_ON_SUBMIT=false, CLAIMS_OPS_NOTIFICATION_EMAIL=ops@example.com.
"""
from __future__ import annotations

from typing import Optional

from pydantic_settings import BaseSettings, SettingsConfigDict


class ClaimsSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="CLAIMS_",
        extra="ignore",
    )

    # --- Claims ---
    # Put the ship item's TransporterPayable ON_HOLD when a claim against the transporter is submitted
    hold_payable_on_submit: bool = True
    # Default currency of a claim when the request does not give one
    default_currency: str = "ETB"

    # --- Incidents ---
    # CS inbox that gets every incident / claim event (falls back to FINANCE ops_notification_email)
    ops_notification_email: Optional[str] = None
    max_attachments_per_incident: int = 20
    # Record a MANUAL milestone on the ship item timeline when an incident is reported
    record_incident_milestone: bool = True

    # --- Shipment templates ---
    max_templates_per_organization: int = 200
    max_containers_per_template_ship: int = 60
    # Container number used when the shipper does not give one at create-ship time
    # (they update it later with PATCH /container/{id}); "{tn}" = first 8 chars of the tracking number
    placeholder_container_number: str = "TBD-{tn}-{n:03d}"


claims_settings = ClaimsSettings()
