"""
Importable helpers for the configurable money rules.

Use these instead of hard-coded constants:
    from src.services.pricing_rules import apply_returning_fee, compute_commission

    computed_price, returning_price = apply_returning_fee(base_price, has_returning_container)
    commission, vat, total = compute_commission(computed_price)
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable, Optional, Tuple

from src.core.settings.pricing_settings import pricing_settings

TWO_PLACES = Decimal("0.01")


def money(value) -> Decimal:
    return Decimal(str(value)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def get_commission_rate() -> Decimal:
    return Decimal(pricing_settings.commission_rate)


def get_vat_rate() -> Decimal:
    return Decimal(pricing_settings.vat_rate)


def get_returning_fee() -> Decimal:
    return Decimal(pricing_settings.returning_fee)


def get_fuel_surcharge_pct() -> Decimal:
    return Decimal(pricing_settings.fuel_surcharge_pct)


def apply_fuel_surcharge(base_price) -> Decimal:
    """Base transport price plus the configured fuel surcharge."""
    pct = get_fuel_surcharge_pct()
    return money(Decimal(str(base_price)) * (Decimal("1") + pct / Decimal("100")))


def apply_returning_fee(base_price, has_returning_container: bool) -> Tuple[Decimal, Optional[Decimal]]:
    """
    Same rule as ship_item.create_ship_item:
    returns (computed_price, returning_price); returning_price is None when no container returns.
    """
    base = money(base_price)
    if not has_returning_container:
        return base, None
    fee = money(get_returning_fee())
    return base + fee, fee


def compute_commission(computed_price) -> Tuple[Decimal, Decimal, Decimal]:
    """(commission, vat, total) for one ship item price, same as generate_commission_payments_for_ship."""
    commission = Decimal(str(computed_price)) * get_commission_rate()
    vat = commission * get_vat_rate()
    return commission, vat, commission + vat


def compute_commission_for_items(prices: Iterable) -> Tuple[Decimal, Decimal, Decimal]:
    commission = sum((Decimal(str(p)) * get_commission_rate() for p in prices), Decimal("0"))
    vat = commission * get_vat_rate()
    return commission, vat, commission + vat
