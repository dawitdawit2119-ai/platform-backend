from src.models.models import PaymentShip
from src.repositories.base_repository import BaseRepository


class PaymentShipRepository(BaseRepository[PaymentShip]):
    model = PaymentShip
