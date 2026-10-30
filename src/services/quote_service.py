"""
Cargo insurance at booking, quote document (PDF) and auditable quote acceptance.

The quote "document hash" is the SHA-256 of a canonical JSON snapshot of the quote
(ship, items grouped by transporter, prices, returning fees, insurance, payment terms, terms
version). The same hash is printed on the quote PDF, so an acceptance record can be matched to
the exact PDF the shipper saw, while the PDF itself (timestamps, styling) may be re-rendered.
"""
from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.core.exceptions import CustomHTTPException
from src.core.settings.finance_settings import finance_settings
from src.domain.enums.finance import ShipInsuranceStatusEnum
from src.domain.enums.ship import ShipStatusEnum
from src.models.finance import InsuranceProduct, QuoteAcceptance, ShipInsurance
from src.models.models import Ship, ShipItem
from src.services.settlement_service import (
    ZERO,
    _as_aware,
    _lock,
    add_insurance_line,
    get_credit_terms,
    q2,
    utcnow,
)

# Insurance can be chosen / changed only before the shipper accepts
INSURANCE_EDITABLE_SHIP_STATUSES = (
    ShipStatusEnum.CREATED,
    ShipStatusEnum.PRICE_REQUESTED,
    ShipStatusEnum.PRICED,
)
OPEN_INSURANCE_STATUSES = (ShipInsuranceStatusEnum.QUOTED, ShipInsuranceStatusEnum.ACTIVE)


def _not_found(msg: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(status.HTTP_404_NOT_FOUND, msg, code=code)


def _bad(msg: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(status.HTTP_400_BAD_REQUEST, msg, code=code)


def get_shipper_ship(db: Session, ship_id: int, shipper_id: int, lock: bool = False) -> Ship:
    """Fetch a ship owned by the shipper; same 404 for missing and foreign ships."""
    ship = _lock(db, Ship, ship_id) if lock else db.get(Ship, ship_id)
    if ship is None or ship.deleted or ship.shipper_id != shipper_id:
        raise _not_found("Ship not found", "SHIP_NOT_FOUND")
    return ship


# ---------------------------------------------------------------------------
# Insurance
# ---------------------------------------------------------------------------
def compute_premium(product: InsuranceProduct, declared_value: Decimal) -> Decimal:
    declared_value = q2(declared_value)
    if declared_value <= 0:
        raise _bad("Declared value must be positive", "INVALID_DECLARED_VALUE")
    if product.max_declared_value is not None and declared_value > q2(product.max_declared_value):
        raise _bad(
            f"Declared value exceeds the product maximum {q2(product.max_declared_value)}",
            "DECLARED_VALUE_TOO_HIGH",
        )
    premium = q2(declared_value * Decimal(str(product.rate_percent)) / Decimal("100"))
    return max(premium, q2(product.min_premium))


def get_active_product(db: Session, product_id: int) -> InsuranceProduct:
    product = db.get(InsuranceProduct, product_id)
    if product is None or product.deleted or not product.active:
        raise _not_found(f"Insurance product {product_id} not found", "INSURANCE_PRODUCT_NOT_FOUND")
    return product


def get_open_ship_insurance(db: Session, ship_id: int, lock: bool = False) -> Optional[ShipInsurance]:
    stmt = select(ShipInsurance).where(
        ShipInsurance.ship_id == ship_id,
        ShipInsurance.deleted.is_(False),
        ShipInsurance.status.in_(OPEN_INSURANCE_STATUSES),
    ).order_by(ShipInsurance.id.desc())
    if lock:
        stmt = stmt.with_for_update()
    return db.scalars(stmt).first()


def opt_in_insurance(
    db: Session, ship_id: int, shipper_id: int, product_id: int, declared_value: Decimal, user_id: Optional[int]
) -> ShipInsurance:
    ship = get_shipper_ship(db, ship_id, shipper_id, lock=True)  # serialises opt-in/cancel/accept
    if ship.status not in INSURANCE_EDITABLE_SHIP_STATUSES:
        raise _bad("Insurance can only be chosen before the quote is accepted", "INSURANCE_LOCKED")
    product = get_active_product(db, product_id)
    premium = compute_premium(product, declared_value)

    current = get_open_ship_insurance(db, ship.id, lock=True)
    if current is not None:
        current.status = ShipInsuranceStatusEnum.CANCELLED
        current.cancelled_at = utcnow()

    ins = ShipInsurance(
        organization_id=shipper_id,
        ship_id=ship.id,
        product_id=product.id,
        declared_value=q2(declared_value),
        rate_percent=product.rate_percent,
        premium=premium,
        currency=product.currency,
        status=ShipInsuranceStatusEnum.QUOTED,
        created_by_user_id=user_id,
    )
    db.add(ins)
    db.flush()
    return ins


def cancel_insurance(db: Session, ship_id: int, shipper_id: int) -> ShipInsurance:
    ship = get_shipper_ship(db, ship_id, shipper_id, lock=True)
    if ship.status not in INSURANCE_EDITABLE_SHIP_STATUSES:
        raise _bad("Insurance can only be cancelled before the quote is accepted", "INSURANCE_LOCKED")
    current = get_open_ship_insurance(db, ship.id, lock=True)
    if current is None:
        raise _not_found("No insurance selected for this ship", "INSURANCE_NOT_FOUND")
    current.status = ShipInsuranceStatusEnum.CANCELLED
    current.cancelled_at = utcnow()
    db.flush()
    return current


def activate_ship_insurance(db: Session, ship: Ship) -> Optional[ShipInsurance]:
    """QUOTED -> ACTIVE and bill the premium. Called on quote acceptance. Idempotent."""
    ins = get_open_ship_insurance(db, ship.id, lock=True)
    if ins is None:
        return None
    if ins.status == ShipInsuranceStatusEnum.QUOTED:
        ins.status = ShipInsuranceStatusEnum.ACTIVE
        ins.activated_at = utcnow()
        db.flush()
    add_insurance_line(db, ins, ship)
    return ins


# ---------------------------------------------------------------------------
# Quote snapshot / hash
# ---------------------------------------------------------------------------
def _ship_items(db: Session, ship_id: int) -> List[ShipItem]:
    return list(
        db.scalars(
            select(ShipItem).where(ShipItem.ship_id == ship_id, ShipItem.deleted.is_(False)).order_by(ShipItem.id)
        ).all()
    )


def _s(value: Decimal) -> str:
    return f"{q2(value):.2f}"


def build_quote_snapshot(db: Session, ship: Ship, items: Optional[Iterable[ShipItem]] = None) -> Dict[str, Any]:
    """Canonical, JSON-serialisable quote content (what gets hashed and rendered)."""
    items = list(items) if items is not None else _ship_items(db, ship.id)
    freight_vat_rate = Decimal(str(finance_settings.freight_vat_rate))

    groups: "OrderedDict[int, Dict[str, Any]]" = OrderedDict()
    freight_total = returning_total = ZERO
    for item in items:
        freight = q2(item.computed_price)
        returning = q2(item.returning_price or 0)
        freight_total += freight
        returning_total += returning
        g = groups.setdefault(
            item.transporter_id,
            {
                "transporter_id": item.transporter_id,
                "transporter_name": item.transporter.name if item.transporter else None,
                "items": [],
                "subtotal": ZERO,
            },
        )
        g["items"].append(
            {
                "ship_item_id": item.id,
                "containers": sorted(
                    [
                        {
                            "container_number": c.container_number,
                            "size": c.container_size.value if c.container_size else None,
                            "type": c.container_type.value if c.container_type else None,
                            "is_returning": bool(c.is_returning),
                        }
                        for c in item.containers
                    ],
                    key=lambda c: c["container_number"],
                ),
                "freight": _s(freight),
                "returning_fee": _s(returning),
                "subtotal": _s(freight + returning),
            }
        )
        g["subtotal"] += freight + returning
    group_list = []
    for g in groups.values():
        g["subtotal"] = _s(g["subtotal"])
        group_list.append(g)

    ins = get_open_ship_insurance(db, ship.id)
    insurance = None
    premium = ZERO
    if ins is not None:
        premium = q2(ins.premium)
        insurance = {
            "ship_insurance_id": ins.id,
            "product_id": ins.product_id,
            "product_name": ins.product.name if ins.product else None,
            "insurer_name": ins.product.insurer_name if ins.product else None,
            "declared_value": _s(ins.declared_value),
            "rate_percent": str(ins.rate_percent),
            "premium": _s(premium),
        }

    vat = q2((freight_total + returning_total) * freight_vat_rate)
    terms = get_credit_terms(db, ship.shipper_id)
    return {
        "quote_reference": f"{finance_settings.quote_reference_prefix}-{ship.tracking_number}",
        "ship_id": ship.id,
        "tracking_number": ship.tracking_number,
        "shipper_id": ship.shipper_id,
        "currency": finance_settings.currency,
        "origin": ship.origin.value,
        "destination": ship.destination.value,
        "pickup_date": _as_aware(ship.pickup_date).date().isoformat(),
        "delivery_date": _as_aware(ship.delivery_date).date().isoformat(),
        "groups": group_list,
        "insurance": insurance,
        "payment_terms": {"credit_days": terms.credit_days, "billing_cycle": terms.billing_cycle.value},
        "freight_vat_rate": str(freight_vat_rate),
        "terms_version": finance_settings.quote_terms_version,
        "totals": {
            "freight": _s(freight_total),
            "returning_fees": _s(returning_total),
            "insurance": _s(premium),
            "vat": _s(vat),
            "total": _s(freight_total + returning_total + premium + vat),
        },
    }


def hash_snapshot(snapshot: Dict[str, Any]) -> str:
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def quote_valid_until(ship: Ship) -> datetime:
    return _as_aware(ship.updated_at or utcnow()) + timedelta(days=finance_settings.quote_validity_days)


def get_shipper_quote(db: Session, ship_id: int, shipper_id: int) -> Dict[str, Any]:
    ship = get_shipper_ship(db, ship_id, shipper_id)
    if ship.status != ShipStatusEnum.PRICED:
        raise _bad(f"Ship {ship_id} is {ship.status.value}; a quote needs a priced ship", "SHIP_NOT_PRICED")
    snapshot = build_quote_snapshot(db, ship)
    return {
        "ship": ship,
        "snapshot": snapshot,
        "document_hash": hash_snapshot(snapshot),
        "valid_until": quote_valid_until(ship),
    }


# ---------------------------------------------------------------------------
# Acceptance record (called from accept_ship)
# ---------------------------------------------------------------------------
def record_quote_acceptance(
    db_session: Session,
    ship_id: int,
    accepted_by_user_id: int,
    accepted_ship_item_ids: Iterable[int],
    ip_address: Optional[str] = None,
    user_agent: Optional[str] = None,
    expected_document_hash: Optional[str] = None,
) -> QuoteAcceptance:
    """
    Record an auditable click-accept of the ship's quote and activate the chosen insurance
    (premium billed to the shipper invoice). Call inside accept_ship's unit_of_work, BEFORE
    non-selected ship items are deleted, so the hash matches the quote PDF the shipper saw.
    Only flushes. Raises 409 QUOTE_CHANGED if expected_document_hash is given and differs.
    """
    db = db_session
    ship = _lock(db, Ship, ship_id)
    if ship is None:
        raise _not_found("Ship not found", "SHIP_NOT_FOUND")

    items = _ship_items(db, ship.id)
    snapshot = build_quote_snapshot(db, ship, items)
    document_hash = hash_snapshot(snapshot)
    if expected_document_hash and expected_document_hash.lower() != document_hash:
        raise CustomHTTPException(
            status.HTTP_409_CONFLICT,
            "The quote changed since it was downloaded; please review the new quote",
            code="QUOTE_CHANGED",
        )

    selected = set(int(i) for i in accepted_ship_item_ids)
    accepted_items = [i for i in items if i.id in selected]
    accepted_freight = sum((q2(i.computed_price) + q2(i.returning_price or 0) for i in accepted_items), ZERO)
    accepted_total = accepted_freight + q2(accepted_freight * Decimal(str(finance_settings.freight_vat_rate)))
    if snapshot["insurance"]:
        accepted_total += Decimal(snapshot["insurance"]["premium"])

    record = QuoteAcceptance(
        organization_id=ship.shipper_id,
        ship_id=ship.id,
        quote_reference=snapshot["quote_reference"],
        accepted_by_user_id=accepted_by_user_id,
        accepted_at=utcnow(),
        ip_address=(ip_address or None) and ip_address[:64],
        user_agent=(user_agent or None) and user_agent[:512],
        document_hash=document_hash,
        terms_version=snapshot["terms_version"],
        accepted_ship_item_ids=sorted(selected),
        quoted_total=Decimal(snapshot["totals"]["total"]),
        accepted_total=q2(accepted_total),
        quote_snapshot=snapshot,
    )
    db.add(record)
    db.flush()

    activate_ship_insurance(db, ship)
    return record
