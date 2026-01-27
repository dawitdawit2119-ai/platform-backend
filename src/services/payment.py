

from fastapi import Depends
from src.aws_sqs_client.schema import SQSMessageConsume
from src.models.models import Payment
from src.repositories.dependencies import get_instance
from src.repositories.payment_repository import PaymentRepository
from src.services.singleton import SingletonMeta


payment_repo: PaymentRepository = get_instance(PaymentRepository)


class PaymentService(metaclass=SingletonMeta):

    def __init__(self,):
        if not hasattr(self, '_initialized'):
            self._initialized = True

    def update_payment_status(self, request: SQSMessageConsume):
        
        payment: Payment = payment_repo.get_payment_by_id(payment_id=request.payload.shipment_id)
        
        if payment:
            payment_repo.update(id=payment.id, obj_in = {"paid": True})
        
        print(1)
