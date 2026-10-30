from typing import Optional, Tuple

from src.aws_sqs_client.schema import SQSMessageConsume
from src.models.models import Payment
from src.repositories.payment_repository import PaymentRepository


class PaymentService:
    """
    Marks payments as paid.

    The caller owns the session: pass a PaymentRepository bound to the request /
    job session (no module-level session is shared across requests or threads).
    """

    def __init__(self, payment_repo: PaymentRepository):
        self.payment_repo = payment_repo

    def update_payment_status(self, request: SQSMessageConsume) -> Tuple[Optional[Payment], bool]:
        return self.update_payment_status_by_payment_id(request.payload.shipment_id)

    def update_payment_status_by_payment_id(self, payment_id) -> Tuple[Optional[Payment], bool]:
        """
        Mark the payment identified by its public payment_id (UUID) as paid.
        Returns (payment, transitioned). `transitioned` is True only for the call that
        actually moved the payment from unpaid to paid, so fulfillment runs once.
        """
        payment: Payment | None = self.payment_repo.get_payment_by_id(payment_id=payment_id)
        if not payment:
            return None, False

        transitioned = self.payment_repo.mark_as_paid_if_unpaid(id=payment.id)
        return payment, transitioned
