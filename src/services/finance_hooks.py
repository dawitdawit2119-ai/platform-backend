"""
Finance hooks to call from existing flows (all flush only; the caller's transaction commits):

- on_ship_item_delivered(db_session, ship_item_id, delivered_at=None) -> TransporterPayable
    from mark_as_delivered (ship_item.py), same transaction as the DELIVERED update.
- record_quote_acceptance(db_session, ship_id, accepted_by_user_id, accepted_ship_item_ids,
                          ip_address=None, user_agent=None, expected_document_hash=None)
    from accept_ship (ship.py), first thing inside its unit_of_work.
- assert_within_credit_limit(db_session, shipper_id, additional_amount)   (optional)
    from accept_ship before accepting, to enforce ShipperCreditTerms.credit_limit.
- compute_commission(amount) -> (commission, vat)
    replacement for COMMISSION_RATE / VAT_RATE in ship.py (reads finance/pricing settings).
"""
from src.services.quote_service import record_quote_acceptance
from src.services.settlement_service import (
    assert_within_credit_limit,
    compute_commission,
    on_ship_item_delivered,
)

__all__ = [
    "on_ship_item_delivered",
    "record_quote_acceptance",
    "assert_within_credit_limit",
    "compute_commission",
]
