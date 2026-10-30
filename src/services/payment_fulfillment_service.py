from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from src.core.app_logging import logger
from src.core.db.session import SessionLocal
from src.core.db.unit_of_work import unit_of_work
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.ship_status import sync_ship_status
from src.models.models import Payment, ShipItem
from src.repositories.payment_repository import PaymentRepository
from src.repositories.ship_item_repository import ShipItemRepository
from src.repositories.ship_repository import ShipRepository


class PaymentFulfillmentService:
    """
    Starts ship items once their commission payment is paid.

    The caller passes repositories bound to its own session (request session or a
    job-owned session) and controls the transaction (see `unit_of_work`).
    """

    def __init__(
        self,
        payment_repo: PaymentRepository,
        ship_item_repo: ShipItemRepository,
        ship_repo: ShipRepository,
    ):
        self.payment_repo = payment_repo
        self.ship_item_repo = ship_item_repo
        self.ship_repo = ship_repo

    def start_ship_items(self, payment: Payment) -> List[ShipItem]:
        """
        Idempotent: only items still in ACCEPTED_BY_SHIPPER move to STARTED.
        Then the status of every affected ship is re-derived (-> ALLOCATED / READY_FOR_PICKUP).
        Returns the items that were started by this call.
        """
        started: List[ShipItem] = []
        ship_ids = set()
        for ship_item in payment.ship_items:
            if getattr(ship_item, "deleted", False):
                continue
            ship_ids.add(ship_item.ship_id)
            if ship_item.status != ShipItemStatusEnum.ACCEPTED_BY_SHIPPER:
                continue
            started.append(
                self.ship_item_repo.update(
                    id=ship_item.id,
                    obj_in={"status": ShipItemStatusEnum.STARTED},
                )
            )

        for ship_id in ship_ids:
            sync_ship_status(ship_id, self.ship_repo, self.ship_item_repo)

        return started

    def fulfill(self, payment: Payment) -> bool:
        """
        Mark the payment paid and start its ship items.
        Returns True only when this call transitioned the payment (fulfillment runs once).
        Must run inside a unit_of_work so mark-paid and item start commit together.
        """
        transitioned = self.payment_repo.mark_as_paid_if_unpaid(id=payment.id)
        if not transitioned:
            return False
        self.start_ship_items(payment)
        return True


def build_payment_paid_email_messages(payment: Payment) -> List[Dict[str, Any]]:
    """
    SQS messages sent once a commission payment is paid:
    - commission paid email to the transporter
    - transporter moving email to the shipper
    Build these while the session is open (they read relationships).
    """
    ship_items = [i for i in payment.ship_items if not getattr(i, "deleted", False)]
    if not ship_items:
        return []

    first_item = ship_items[0]
    transporter = first_item.transporter
    ship = first_item.ship
    item_count = len(ship_items)

    return [
        {
            "job_type": "send_commission_paid_email",
            "payload": {
                "to_email": transporter.email,
                "transporter_name": transporter.name,
                "ship_tracking_number": ship.tracking_number,
                "ship_item_count": item_count,
                "commission": f"{payment.total - payment.vat:.2f}",
                "vat": f"{payment.vat:.2f}",
                "total": f"{payment.total:.2f}",
            },
        },
        {
            "job_type": "send_transporter_moving_email",
            "payload": {
                "to_email": ship.shipper.email,
                "shipper_name": ship.shipper.name,
                "transporter_name": transporter.name,
                "ship_tracking_number": ship.tracking_number,
                "ship_item_count": item_count,
                "origin": ship.origin.value,
                "destination": ship.destination.value,
                "pickup_date": ship.pickup_date.strftime("%Y-%m-%d"),
                "delivery_date": ship.delivery_date.strftime("%Y-%m-%d"),
            },
        },
    ]


def fulfill_payment_by_payment_id(payment_id) -> Tuple[bool, List[Dict[str, Any]]]:
    """
    Used by background jobs (Telebirr confirmation). Opens its own session, marks the
    payment identified by its public UUID as paid and starts its ship items in a single
    transaction, then closes the session.

    Returns (transitioned, email_messages). email_messages is empty unless this call
    transitioned the payment; the caller publishes them after this returns (post-commit).
    """
    db = SessionLocal()
    try:
        payment_repo = PaymentRepository(db=db, organization_id=None, tenant_enabled=False)
        ship_item_repo = ShipItemRepository(db=db, organization_id=None, tenant_enabled=False)
        ship_repo = ShipRepository(db=db, organization_id=None, tenant_enabled=False)

        with unit_of_work(payment_repo, ship_item_repo, ship_repo):
            payment: Optional[Payment] = payment_repo.get_payment_by_id(payment_id=payment_id)
            if not payment:
                logger.warning(f"Payment {payment_id} not found; nothing to fulfill")
                return False, []

            transitioned = PaymentFulfillmentService(
                payment_repo, ship_item_repo, ship_repo
            ).fulfill(payment)

            messages = build_payment_paid_email_messages(payment) if transitioned else []

        return transitioned, messages
    finally:
        db.close()


__all__ = [
    "PaymentFulfillmentService",
    "build_payment_paid_email_messages",
    "fulfill_payment_by_payment_id",
]
