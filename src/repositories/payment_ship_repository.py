from sqlalchemy import select
from src.models.models import Payment, PaymentShip
from src.repositories.base_repository import BaseRepository


class PaymentShipRepository(BaseRepository[PaymentShip]):
    model = PaymentShip

    def get_payment_for_ship_and_transporter(
        self,
        ship_id: int,
        transporter_id: int,
    ):
        stmt = (
            select(
                Payment.id,
                Payment.created_at,
                Payment.updated_at,
                Payment.organization_id,
            )
            .join(PaymentShip, PaymentShip.payment_id == Payment.id)
            .where(
                PaymentShip.ship_id == ship_id,
                PaymentShip.transporter_id == transporter_id,
                PaymentShip.deleted.is_(False),
                Payment.deleted.is_(False),
            )
        )

        row = self.db.execute(stmt).first()
        if not row:
            return None

        return {
            "payment_id": row.id,
            "organization_id": row.organization_id,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
        }
