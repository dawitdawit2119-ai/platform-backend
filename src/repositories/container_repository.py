from src.models.models import Container
from src.repositories.base_repository import BaseRepository


class ContainerRepository(BaseRepository[Container]):
    model = Container
