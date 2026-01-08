from src.models.models import ShipItemDocument
from src.repositories.base_repository import BaseRepository


class ShipItemDocumentRepository(BaseRepository[ShipItemDocument]):
    model = ShipItemDocument


