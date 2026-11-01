"""
Settings for document verification (docs/document-verification.md).

Override with environment variables (or .env) using the VERIFICATION_ prefix, e.g.
VERIFICATION_BANK_LOOKUP_PROVIDER=http_proxy, VERIFICATION_BANK_LOOKUP_PROXY_URL=https://...

Per-doc-type rule settings (mode, spot-check rate, trust threshold, SLA) live in the
verification_setting table and are edited by CS; the DEFAULT_* values below apply to doc types
that have no row yet.
"""
from __future__ import annotations

from typing import Dict, Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class VerificationSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="VERIFICATION_",
        extra="ignore",
    )

    # --- External lookups (OFF by default; run only in the run_document_checks job) ---
    # none | http_proxy  (a small service inside Ethiopia: Telebirr receipt pages are only
    # reachable from Ethiopian networks)
    bank_lookup_provider: str = "none"
    bank_lookup_proxy_url: Optional[str] = None
    bank_lookup_api_key: Optional[str] = None          # optional, sent as X-API-Key
    # none | http
    carrier_lookup_provider: str = "none"
    carrier_lookup_url: Optional[str] = None
    carrier_lookup_api_key: Optional[str] = None       # sent as X-API-Key
    lookup_timeout_seconds: float = 10.0

    # Future AI/OCR extraction (only "none" is implemented)
    extraction_provider: str = "none"

    # --- Check thresholds ---
    expiry_warn_days: int = 30
    name_match_pass_ratio: float = 0.80
    name_match_warn_ratio: float = 0.60
    weight_tolerance_ratio: float = 0.05
    amount_tolerance_etb: float = 1.0

    # --- Rules (defaults when verification_setting has no row for the doc type) ---
    default_mode: str = "shadow"
    default_spot_check_rate: float = 0.10
    default_min_completed_shipments: int = 3
    default_sla_hours: int = 24
    sla_hours_by_doc_type: Dict[str, int] = Field(
        default_factory=lambda: {"bill_of_lading": 4, "packing_list": 4, "commission_receipt": 2}
    )
    # "no rejected document in the last N days" part of the trust rule
    trust_rejection_lookback_days: int = 90

    # --- Behaviour ---
    # Libre / driver ID / driving licence uploads go to CS review (pending) instead of being
    # approved on upload. Set false to restore the old auto-approval (no verification record).
    truck_driver_docs_require_review: bool = True
    # Send verification_failed_checks to the uploader when a hard check fails
    notify_failed_checks: bool = True
    # verification_backfill: rows per commit
    backfill_batch_size: int = 200


verification_settings = VerificationSettings()
