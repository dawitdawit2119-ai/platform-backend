from sqlalchemy import UUID, select
from sqlalchemy.orm import joinedload
from src.models.models import Payment, ShipItem, Ship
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

    def get_with_relationships(self, payment_id: int) -> Payment | None:
        """
        Get payment by ID with all necessary relationships eager loaded for receipt generation.
        """
        query = select(Payment).options(
            joinedload(Payment.ship_items).joinedload(ShipItem.ship)
        ).where(Payment.id == payment_id)
        result = self.db.execute(query)
        payment = result.unique().scalar_one_or_none()
        return payment
