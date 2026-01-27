from typing import Optional
from typing import List
from sqlalchemy import select
from src.models.models import Payment, PaymentShip
from src.repositories.base_repository import BaseRepository


class PaymentShipRepository(BaseRepository[PaymentShip]):
    model = PaymentShip

    def exists_by_ship_and_transporter(
        self,
        ship_id: int,
        transporter_id: int,
    ) -> bool:
        stmt = (
            select(1)
            .select_from(PaymentShip)
            .where(
                PaymentShip.ship_id == ship_id,
                PaymentShip.transporter_id == transporter_id,
                PaymentShip.deleted.is_(False),
            )
            .limit(1)
        )

        def action():
            return self.db.execute(stmt).first() is not None

        return self._execute(action)


    def get_by_payment_ship_transporter_with_payment_flag(
        self,
        payment_id: int,
        ship_id: int,
        transporter_id: int,
        is_paid: bool,

    ) -> Optional[PaymentShip]:
        stmt = (
            select(PaymentShip)
            .join(Payment, Payment.id == PaymentShip.payment_id)
            .where(
                PaymentShip.payment_id == payment_id,
                PaymentShip.ship_id == ship_id,
                PaymentShip.transporter_id == transporter_id,
                Payment.paid.is_(is_paid),
            )
        )

        def action():
            return self.db.scalar(stmt)

        return self._execute(action)
    
    def get_payments_by_ship_and_transporter(
       self, ship_id: int, transporter_id: int
    ) -> List[Payment]:
        """
        Fetch all Payment objects associated with a given ship_id and transporter_id
        via the PaymentShip relationship.
        """

        payments = (
            self.db.query(Payment)
            .join(PaymentShip, Payment.id == PaymentShip.payment_id)
            .filter(
                PaymentShip.ship_id == ship_id,
                PaymentShip.transporter_id == transporter_id
            )
            .all()
        )

        return payments

    def unpaid_exists_by_ship_and_transporter(
        self,
        ship_id: int,
        transporter_id: int,
    ) -> bool:
        subquery = (
            select(1)
            .select_from(PaymentShip)
            .join(Payment, Payment.id == PaymentShip.payment_id)
            .where(
                PaymentShip.ship_id == ship_id,
                PaymentShip.transporter_id == transporter_id,
                Payment.paid.is_(False),
            )
        )

        stmt = select(subquery.exists())

        def action():
            return bool(self.db.scalar(stmt))

        return self._execute(action)
