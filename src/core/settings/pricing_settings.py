"""
Business numbers for pricing, commission, matching and backhaul.

All values can be overridden with environment variables (or .env) using the
PRICING_ prefix, e.g. PRICING_RETURNING_FEE=12000, PRICING_FUEL_SURCHARGE_PCT=5.
"""
from __future__ import annotations

from decimal import Decimal

from pydantic_settings import BaseSettings, SettingsConfigDict


class PricingSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_prefix="PRICING_",
        extra="ignore",
    )

    # --- Money rules (were hard-coded in ship.py / ship_item.py) ---
    currency: str = "ETB"
    commission_rate: Decimal = Decimal("0.03")      # 3% of computed_price, paid by transporter
    vat_rate: Decimal = Decimal("0.15")             # 15% VAT on the commission
    returning_fee: Decimal = Decimal("10000")       # added per ship item that carries a returning container
    fuel_surcharge_pct: Decimal = Decimal("0")      # % added on top of quote-based transport prices
    apply_fuel_surcharge_to_contracts: bool = False

    # --- Instant estimate ---
    history_days: int = 90                          # window for delivered ship items
    estimate_spread_pct: Decimal = Decimal("10")    # +/- range when there is only one data point
    confidence_high_min_points: int = 5
    confidence_medium_min_points: int = 2

    # --- Load planning (how containers are grouped on trucks) ---
    pair_twenty_feet: bool = True                   # two 20ft containers can share one truck
    max_pair_weight_kg: float = 40000.0             # don't pair 20ft containers heavier than this together

    # --- Automatic matching / push offers ---
    auto_offer_top_n: int = 3
    offer_ttl_minutes: int = 30
    offer_auto_cascade: bool = True                 # offer to next-ranked transporters on expiry / decline
    offer_max_rounds: int = 3
    offer_require_available_truck: bool = False     # True = skip transporters without a free GPS-tracked truck
    on_time_history_days: int = 365

    # Ranking weights (sum does not need to be 1)
    rank_weight_price: float = 0.40
    rank_weight_proximity: float = 0.25
    rank_weight_on_time: float = 0.25
    rank_weight_availability: float = 0.10

    # --- Backhaul ---
    backhaul_recent_days: int = 3                   # trucks delivered within this many days count as "free at destination"
    backhaul_max_results: int = 50


pricing_settings = PricingSettings()
