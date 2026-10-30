"""
Business numbers for settlement, payouts, fuel advances, insurance and quotes.

Override with environment variables (or .env) using the FINANCE_ prefix, e.g.
FINANCE_PAYOUT_SLA_HOURS=24, FINANCE_FUEL_ADVANCE_MAX_PCT=0.25, FINANCE_PAYOUT_PROVIDER=mock.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Optional, Tuple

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
    payout_provider: str = "manual"               # manual | mock (telebirr/cbe/bank later)
    payout_reference_prefix: str = "PO"
    auto_approve_payables: bool = False           # True: payables are created already APPROVED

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
