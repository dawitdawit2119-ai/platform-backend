from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.core.app_logging import logger
from src.core.db.session import SessionLocal
from src.core.db.unit_of_work import unit_of_work
from src.domain.enums.payment import ConfirmationMethodEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.ship_status import sync_ship_status
from src.models.models import Payment, ShipItem
from src.repositories.payment_repository import PaymentRepository
from src.repositories.ship_item_repository import ShipItemRepository
from src.repositories.ship_repository import ShipRepository

# (ship_id, old ShipStatusEnum, new ShipStatusEnum)
ShipStatusTransition = Tuple[int, Any, Any]


@dataclass
class FulfillmentResult:
    """Outcome of PaymentFulfillmentService.fulfill. Truthy when the payment was transitioned."""
    transitioned: bool
    started_item_ids: List[int] = field(default_factory=list)
    status_changes: List[ShipStatusTransition] = field(default_factory=list)

    def __bool__(self) -> bool:
        return self.transitioned


@dataclass
class FulfillmentOutcome:
    """Result of fulfill_payment_by_payment_id_detailed (built while the session was open)."""
    transitioned: bool
    email_messages: List[Dict[str, Any]] = field(default_factory=list)
    status_changes: List[ShipStatusTransition] = field(default_factory=list)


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
        self.status_changes: List[ShipStatusTransition] = []

    def start_ship_items(self, payment: Payment) -> List[ShipItem]:
        """
        Idempotent: only items still in ACCEPTED_BY_SHIPPER move to STARTED.
        Then the status of every affected ship is re-derived (-> ALLOCATED / READY_FOR_PICKUP).
        Returns the items that were started by this call (status changes: `self.status_changes`).
        """
        started, _ = self.start_ship_items_with_transitions(payment)
        return started

    def start_ship_items_with_transitions(
        self, payment: Payment
    ) -> Tuple[List[ShipItem], List[ShipStatusTransition]]:
        """Like start_ship_items, also returning the ship status changes [(ship_id, old, new)]."""
        started: List[ShipItem] = []
        ship_ids = []
        for ship_item in payment.ship_items:
            if getattr(ship_item, "deleted", False):
                continue
            if ship_item.ship_id not in ship_ids:
                ship_ids.append(ship_item.ship_id)
            if ship_item.status != ShipItemStatusEnum.ACCEPTED_BY_SHIPPER:
                continue
            started.append(
                self.ship_item_repo.update(
                    id=ship_item.id,
                    obj_in={"status": ShipItemStatusEnum.STARTED},
                )
            )

        transitions: List[ShipStatusTransition] = []
        for ship_id in ship_ids:
            old_status, new_status = sync_ship_status(ship_id, self.ship_repo, self.ship_item_repo)
            if old_status != new_status:
                transitions.append((ship_id, old_status, new_status))

        self.status_changes.extend(transitions)
        return started, transitions

    def fulfill(self, payment: Payment) -> "FulfillmentResult":
        """
        Mark the payment paid and start its ship items.
        Returns a FulfillmentResult that is truthy only when this call transitioned the payment
        (fulfillment runs once); `.status_changes` lists the ship status changes to notify
        (call `on_ship_status_changes` AFTER commit).
        Must run inside a unit_of_work so mark-paid and item start commit together.
        """
        transitioned = self.payment_repo.mark_as_paid_if_unpaid(id=payment.id)
        if not transitioned:
            return FulfillmentResult(transitioned=False)
        started, transitions = self.start_ship_items_with_transitions(payment)
        return FulfillmentResult(transitioned=True, started_item_ids=[i.id for i in started],
                                 status_changes=list(transitions))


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


def fulfill_payment_by_payment_id_detailed(payment_id) -> FulfillmentOutcome:
    """
    Used by background jobs (Telebirr confirmation). Opens its own session, marks the
    payment identified by its public UUID as paid and starts its ship items in a single
    transaction, then closes the session.

    email_messages / status_changes are empty unless this call transitioned the payment; the
    caller publishes the emails and calls `on_ship_status_changes` after this returns (post-commit).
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
                return FulfillmentOutcome(transitioned=False)

            result = PaymentFulfillmentService(
                payment_repo, ship_item_repo, ship_repo
            ).fulfill(payment)

            messages = build_payment_paid_email_messages(payment) if result else []

        return FulfillmentOutcome(transitioned=bool(result), email_messages=messages,
                                  status_changes=list(result.status_changes))
    finally:
        db.close()


def fulfill_payment_by_payment_id(payment_id) -> Tuple[bool, List[Dict[str, Any]]]:
    """Backwards-compatible wrapper: (transitioned, email_messages). Prefer the detailed variant."""
    outcome = fulfill_payment_by_payment_id_detailed(payment_id)
    return outcome.transitioned, outcome.email_messages



# ---------------------------------------------------------------------------
# Manual (receipt) confirmation by CS - shared by PATCH /cs/payments/confirm/{id} and the
# document verification approve endpoint / rule auto-approval (one code path).
# ---------------------------------------------------------------------------
@dataclass
class ManualConfirmationOutcome:
    payment: Payment
    fulfillment: FulfillmentResult
    email_messages: List[Dict[str, Any]] = field(default_factory=list)


def confirm_manual_payment(
    payment_repo: PaymentRepository,
    ship_repo: ShipRepository,
    ship_item_repo: ShipItemRepository,
    payment_id: int,
    on_confirmed: Optional[Callable[[Payment], None]] = None,
) -> ManualConfirmationOutcome:
    """
    Validate and confirm a manual payment request: mark paid + start ship items + sync ship
    status in ONE transaction (commits). `on_confirmed(payment)` runs inside that transaction
    (e.g. to update the document verification record) and rolls back with it.

    Raises 409 PAYMENT_ALREADY_PAID / PAYMENT_NOT_MANUAL / PAYMENT_DETAILS_MISSING,
    400 PAYMENT_HAS_NO_SHIP_ITEMS. After it returns, call
    `publish_manual_confirmation_side_effects` (emails + ship status notifications).
    """
    from fastapi import status as http_status

    from src.core.exceptions import CustomHTTPException
    from src.validation.payment import validate_manual_confirmation

    payment: Payment = payment_repo.get(id=payment_id)
    if payment.paid:
        raise CustomHTTPException(
            http_status.HTTP_409_CONFLICT,
            f"Payment {payment_id} is already paid",
            code="PAYMENT_ALREADY_PAID",
        )
    validate_manual_confirmation(payment=payment)
    if not payment.ship_items:
        raise CustomHTTPException(
            http_status.HTTP_400_BAD_REQUEST,
            f"Payment {payment_id} has no ship items",
            code="PAYMENT_HAS_NO_SHIP_ITEMS",
        )

    with unit_of_work(payment_repo, ship_repo, ship_item_repo):
        fulfillment = PaymentFulfillmentService(payment_repo, ship_item_repo, ship_repo).fulfill(payment)
        if not fulfillment:
            # Lost a race with another confirmation (row is locked, re-checked)
            raise CustomHTTPException(
                http_status.HTTP_409_CONFLICT,
                f"Payment {payment_id} is already paid",
                code="PAYMENT_ALREADY_PAID",
            )
        email_messages = build_payment_paid_email_messages(payment)
        if on_confirmed is not None:
            on_confirmed(payment)
    return ManualConfirmationOutcome(payment=payment, fulfillment=fulfillment, email_messages=email_messages)


async def publish_manual_confirmation_side_effects(sqs_client, db_session, outcome: ManualConfirmationOutcome) -> None:
    """After commit: transporter paid + shipper moving emails (outbox on failure), ship status notifications."""
    from src.notifications.hooks import on_ship_status_changes
    from src.notifications.outbox import publish_many_or_enqueue

    await publish_many_or_enqueue(sqs_client, db_session, outcome.email_messages)
    # ACCEPTED_BY_SHIPPER -> ALLOCATED / READY_FOR_PICKUP (never raises)
    await on_ship_status_changes(outcome.fulfillment.status_changes, sqs_client=sqs_client)


def reject_manual_payment(payment: Payment, reason: Optional[str]) -> None:
    """
    CS rejects a manual confirmation request (no commit). The payment stays unpaid and goes back
    to SYSTEM confirmation, so the transporter can pay by Telebirr or submit a new receipt; the
    rejection reason is kept in manual_payment_details for the transporter to see.
    """
    from fastapi import status as http_status

    from src.core.exceptions import CustomHTTPException

    if payment.paid:
        raise CustomHTTPException(
            http_status.HTTP_409_CONFLICT,
            f"Payment {payment.id} is already paid",
            code="PAYMENT_ALREADY_PAID",
        )
    if payment.confirmation_method != ConfirmationMethodEnum.MANUAL:
        raise CustomHTTPException(
            http_status.HTTP_409_CONFLICT,
            "Only payments the transporter submitted for manual confirmation can be rejected",
            code="PAYMENT_NOT_MANUAL",
        )
    details = dict(payment.manual_payment_details or {})
    details["rejection_reason"] = (reason or "")[:500] or None
    payment.manual_payment_details = details
    payment.confirmation_method = ConfirmationMethodEnum.SYSTEM

__all__ = [
    "FulfillmentOutcome",
    "FulfillmentResult",
    "PaymentFulfillmentService",
    "ShipStatusTransition",
    "fulfill_payment_by_payment_id_detailed",
    "build_payment_paid_email_messages",
    "fulfill_payment_by_payment_id",
    "ManualConfirmationOutcome",
    "confirm_manual_payment",
    "publish_manual_confirmation_side_effects",
    "reject_manual_payment",
]
