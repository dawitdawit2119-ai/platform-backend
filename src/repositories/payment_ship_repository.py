from typing import Optional
from sqlalchemy import select
from src.models.models import PaymentShip, Payment
from src.repositories.base_repository import BaseRepository


class PaymentShipRepository(BaseRepository[PaymentShip]):
    model = PaymentShip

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


    def get_unpaid_by_payment_ship_and_transporter(
        self,
        payment_id: int,
        ship_id: int,
        transporter_id: int,
    ) -> Optional[PaymentShip]:
        stmt = (
            select(PaymentShip)
            .join(Payment, Payment.id == PaymentShip.payment_id)
            .where(
                PaymentShip.payment_id == payment_id,
                PaymentShip.ship_id == ship_id,
                PaymentShip.transporter_id == transporter_id,
                Payment.paid.is_(False),
            )
        )

        def action():
            return self.db.scalar(stmt)

        return self._execute(action)