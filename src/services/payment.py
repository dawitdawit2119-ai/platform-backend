from src.aws_sqs_client.schema import SQSMessageConsume
from src.models.models import Payment
from src.repositories.dependencies import get_instance
from src.repositories.payment_repository import PaymentRepository
from src.services.singleton import SingletonMeta

payment_repo: PaymentRepository = get_instance(PaymentRepository)


class PaymentService(metaclass=SingletonMeta):

    def __init__(self):
        if not hasattr(self, "_initialized"):
            self._initialized = True

    def update_payment_status(self, request: SQSMessageConsume) -> Payment | None:
        payment: Payment | None = payment_repo.get_payment_by_id(
            payment_id=request.payload.shipment_id
        )

        if not payment:
            return None

        if not payment.paid:
            payment_repo.update(
                id=payment.id,
                obj_in={"paid": True}
            )

        return payment



    def update_payment_status_by_payment_id(self, payment_id: str) -> Payment | None:
        payment: Payment | None = payment_repo.get_payment_by_id(
            payment_id=payment_id
        )

        if not payment:
            return None

        if not payment.paid:
            payment_repo.update(
                id=payment.id,
                obj_in={"paid": True}
            )

        return payment