from decimal import Decimal
from datetime import datetime
from typing import Optional

from src.models.models import Payment
from src.repositories.payment_repository import PaymentRepository
from src.repositories.dependencies import get_instance


def format_receipt_number(payment_id: int, pad: int = 6) -> str:
    """
    Formats receipt number using payment DB id.

    Examples:
        1        -> RCP-000001
        578      -> RCP-000578
        1234123  -> RCP-1234123
    """
    return f"RCP-{str(payment_id).zfill(pad)}"


def build_payment_receipt_context(payment: Payment) -> dict:
    """
    Build context data for payment receipt PDF generation.
    """
    # Get ship items associated with this payment
    ship_items = payment.ship_items if hasattr(payment, 'ship_items') else []
    
    # Build items list for receipt
    items = []
    subtotal = Decimal("0.00")
    
    for ship_item in ship_items:
        # Get containers for this ship item
        containers = []
        if hasattr(ship_item, 'containers'):
            containers = [
                {
                    "container_number": c.container_number,
                    "type": c.container_type.value if hasattr(c, 'container_type') else 'N/A',
                    "size": c.container_size.value if hasattr(c, 'container_size') else 'N/A',
                    "weight": c.gross_weight if hasattr(c, 'gross_weight') else 0,
                }
                for c in ship_item.containers
            ]
        
        # Use computed_price if available, otherwise use a default
        price = Decimal(str(getattr(ship_item, 'computed_price', 0)))
        subtotal += price
        
        items.append({
            "ship_item_id": ship_item.id,
            "containers": containers,
            "computed_price": price,
            "origin": getattr(ship_item, 'origin', 'N/A'),
            "destination": getattr(ship_item, 'destination', 'N/A'),
        })
    
    # Calculate totals
    vat = payment.vat if payment.vat else Decimal("0.00")
    total = payment.total if payment.total else subtotal + vat
    
    return {
        "payment": payment,
        "receipt_number": format_receipt_number(payment.id),
        "transaction_receipt": payment.transaction_receipt or "N/A",
        "payment_method": payment.payment_method.value if hasattr(payment, 'payment_method') else 'N/A',
        "payment_type": payment.payment_type.value if hasattr(payment, 'payment_type') else 'N/A',
        "items": items,
        "totals": {
            "subtotal": subtotal,
            "vat": vat,
            "total": total,
        },
        "generated_at": datetime.utcnow(),
        "payment_date": payment.updated_at if payment.updated_at else datetime.utcnow(),
    }
