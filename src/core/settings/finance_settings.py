"""
Business numbers for settlement, payouts, fuel advances, insurance and quotes.

Override with environment variables (or .env) using the FINANCE_ prefix, e.g.
FINANCE_PAYOUT_SLA_HOURS=24, FINANCE_FUEL_ADVANCE_MAX_PCT=0.25, FINANCE_PAYOUT_PROVIDER=mock.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Optional, Tuple

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class FinanceSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="FINANCE_",
        extra="ignore",
    )

    currency: str = "ETB"

    # --- Commission (transporter side). None = use PricingSettings (PRICING_COMMISSION_RATE /
    # PRICING_VAT_RATE) so there is a single source of truth; defaults 3% + 15% VAT on commission.
    commission_rate: Optional[Decimal] = None
    commission_vat_rate: Optional[Decimal] = None

    # --- Shipper invoice ---
    freight_vat_rate: Decimal = Decimal("0")      # VAT charged to the shipper on freight lines
    default_credit_days: int = 0                  # used when a shipper has no ShipperCreditTerms row
    invoice_number_prefix: str = "INV"

    # --- Transporter payouts ---
    payout_sla_hours: int = 48                    # payable due_at = delivered_at + this
    payout_provider: str = "manual"               # default provider: manual | mock | telebirr | cbe_birr | bank_file
    payout_reference_prefix: str = "PO"
    auto_approve_payables: bool = False           # True: payables are created already APPROVED

    # --- Payout rails: provider per method ("" = payout_provider above). Examples:
    # FINANCE_PAYOUT_PROVIDER_TELEBIRR=telebirr, FINANCE_PAYOUT_PROVIDER_CBE_BIRR=cbe_birr,
    # FINANCE_PAYOUT_PROVIDER_BANK_TRANSFER=bank_file. Cash is always manual.
    payout_provider_bank_transfer: str = ""
    payout_provider_telebirr: str = ""
    payout_provider_cbe_birr: str = ""
    # CS destination override (instead of the transporter's verified account) needs a note this long
    payout_destination_override_min_note: int = 10

    # --- Telebirr B2C (Ethio Telecom). All credentials come from env / Secrets Manager.
    # Missing credentials -> simulated provider in LOCAL/DEV, hard error in PROD.
    telebirr_base_url: str = ""                   # TODO(spec): from the merchant integration document
    telebirr_app_id: str = ""                     # fabric app id / X-APP-Key
    telebirr_app_secret: SecretStr = SecretStr("")
    telebirr_merchant_app_id: str = ""
    telebirr_short_code: str = ""                 # merchant short code / organization id
    telebirr_private_key_pem: SecretStr = SecretStr("")   # our RSA private key (request signing)
    telebirr_public_key_pem: SecretStr = SecretStr("")    # Ethio Telecom public key (callback verify)
    telebirr_callback_url: str = ""               # <api>/api/v1/webhooks/payouts/telebirr
    telebirr_timeout_seconds: float = 20.0

    # --- CBE Birr (Commercial Bank of Ethiopia wallet) ---
    cbe_birr_base_url: str = ""                   # TODO(spec)
    cbe_birr_merchant_id: str = ""
    cbe_birr_api_key: SecretStr = SecretStr("")
    cbe_birr_hmac_secret: SecretStr = SecretStr("")      # request + callback HMAC key
    cbe_birr_callback_url: str = ""
    cbe_birr_timeout_seconds: float = 20.0

    # --- Simulated providers (LOCAL/DEV, when credentials are absent) ---
    # Callbacks for "<provider>_sim" are HMAC-SHA256 signed with this secret.
    payout_sim_callback_secret: SecretStr = SecretStr("dev-only-sim-secret")

    # --- Bank batch file (upload to the debit bank's corporate portal) ---
    bank_batch_format: str = "csv"                # csv | fixed_width
    bank_batch_debit_account: SecretStr = SecretStr("")  # our account; printed in the file header only
    bank_batch_debit_bank: str = "CBE"
    bank_batch_narration: str = "Freight payout"
    bank_batch_max_payouts: int = 500

    # --- Callbacks / reconciliation ---
    payout_callback_max_age_minutes: int = 10     # reject callbacks with an older timestamp (replay)
    payout_callback_max_bytes: int = 64 * 1024
    payout_reconcile_after_minutes: int = 15      # query providers for payouts processing longer than this
    payout_reconcile_recheck_minutes: int = 10    # min gap between two status queries of one payout
    payout_reconcile_submit_pending_after_minutes: int = 5  # re-submit remote payouts never handed over
    payout_reconcile_not_found_fail_minutes: int = 60       # provider "not found" this long -> failed
    payout_reconcile_batch_size: int = 200
    payout_stuck_alert_hours: int = 6             # alert ops once when a payout is processing this long
    report_timezone: str = "Africa/Addis_Ababa"

    # --- Fuel advances ---
    fuel_advance_max_pct: Decimal = Decimal("0.30")   # of gross freight per ship item

    # --- Quotes ---
    quote_validity_days: int = 3
    quote_terms_version: str = "2026-10"
    quote_reference_prefix: str = "QT"

    # --- Daily job ---
    # Delivered ship items without a payable are backfilled by payout_sla_check only when
    # they were updated on/after this timestamp. None disables the backfill, so old items
    # (settled off-platform) never get payables or shipper invoices.
    ledger_start_at: Optional[datetime] = None
    ops_notification_email: Optional[str] = None  # CS/finance inbox for SLA breach alerts


finance_settings = FinanceSettings()


def get_commission_rates() -> Tuple[Decimal, Decimal]:
    """(commission_rate, vat_rate_on_commission)."""
    rate = finance_settings.commission_rate
    vat = finance_settings.commission_vat_rate
    if rate is None or vat is None:
        try:
            from src.core.settings.pricing_settings import pricing_settings

            rate = pricing_settings.commission_rate if rate is None else rate
            vat = pricing_settings.vat_rate if vat is None else vat
        except Exception:  # pragma: no cover - pricing settings missing
            rate = Decimal("0.03") if rate is None else rate
            vat = Decimal("0.15") if vat is None else vat
    return Decimal(rate), Decimal(vat)
