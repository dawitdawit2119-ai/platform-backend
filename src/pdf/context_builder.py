from decimal import Decimal
from datetime import datetime

COMMISSION_RATE = Decimal("0.03")
VAT_RATE = Decimal("0.15")


def build_transporter_invoice_context(ship, transporter_id: int):
    items = []
    subtotal = Decimal("0.00")

    for item in ship.ship_items:
        if item.transporter_id != transporter_id:
            continue

        containers = [
            {
                "container_number": c.container_number,
                "type": c.container_type.value,
                "size": c.container_size.value,
                "weight": c.gross_weight,
            }
            for c in item.containers
        ]

        price = Decimal(item.computed_price)
        subtotal += price

        items.append({
            "ship_item_id": item.id,
            "containers": containers,
            "computed_price": price,
        })

    commission = subtotal * COMMISSION_RATE
    vat = commission * VAT_RATE

    return {
        "ship": ship,
        "items": items,
        "totals": {
            "subtotal": subtotal,
            "commission": commission,
            "vat": vat,
            "grand_total": commission + vat,
        },
        "generated_at": datetime.utcnow(),
    }
