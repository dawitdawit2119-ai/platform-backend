from sqlalchemy import UUID, select
from src.models.models import Payment
from src.repositories.base_repository import BaseRepository


class PaymentRepository(BaseRepository[Payment]):
    model = Payment


    def get_payment_by_id(self, payment_id: UUID) -> Payment | None:
        """
        Search Payment by payment_id.
        Returns None if not found.
        """
        query = select(Payment).where(Payment.payment_id == payment_id)
        result = self.db.execute(query)
        payment = result.scalar_one_or_none()
        return payment
