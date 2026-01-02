from src.models.models import Ship
from src.repositories.base_repository import BaseRepository


class ShipRepository(BaseRepository[Ship]):
    model = Ship
