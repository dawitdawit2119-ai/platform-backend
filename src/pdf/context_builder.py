from decimal import Decimal
from datetime import datetime

# =========================
# Constants
# =========================

COMMISSION_RATE = Decimal("0.03")
VAT_RATE = Decimal("0.15")
RETURNING_FEE = Decimal("10000.00")  # display-only

# =========================
# Helpers
# =========================

def format_invoice_number(payment_id: int, pad: int = 6) -> str:
    """
    Formats invoice number using payment DB id.

    Examples:
        1        -> INV-000001
        578      -> INV-000578
        1234123  -> INV-1234123
    """
    return f"INV-{str(payment_id).zfill(pad)}"

# =========================
# Context Builder
# =========================

def build_transporter_invoice_context(ship, transporter_id: int):
    items = []
    subtotal = Decimal("0.00")
    invoice_number = None

    for item in ship.ship_items:
        if item.transporter_id != transporter_id:
            continue

        # Capture invoice number once
        if invoice_number is None and item.payment_id is not None:
            invoice_number = format_invoice_number(item.payment_id)

        has_returning_container = False
        containers = []

        for c in item.containers:
            if c.is_returning:
                has_returning_container = True

            containers.append({
                "container_number": c.container_number,
                "type": c.container_type.value,
                "size": c.container_size.value,
                "weight": c.gross_weight,
                "is_returning": c.is_returning,
            })

        price = Decimal(item.computed_price)
        subtotal += price

        items.append({
            "ship_item_id": item.id,
            "containers": containers,
            "computed_price": price,
            "has_returning_container": has_returning_container,
            "returning_fee": RETURNING_FEE if has_returning_container else None,
        })

    commission = subtotal * COMMISSION_RATE
    vat = commission * VAT_RATE

    return {
        "ship": ship,
        "invoice_number": invoice_number,
        "items": items,
        "totals": {
            "subtotal": subtotal,
            "commission": commission,
            "vat": vat,
            "grand_total": commission + vat,
        },
        "generated_at": datetime.utcnow(),
    }
