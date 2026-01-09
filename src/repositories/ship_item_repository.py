from src.models.models import ShipItem
from src.repositories.base_repository import BaseRepository


class ShipItemRepository(BaseRepository[ShipItem]):
    model = ShipItem
