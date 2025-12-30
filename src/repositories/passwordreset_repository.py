from src.models.models import PasswordResetCode, ShipperUser
from src.repositories.base_repository import BaseRepository


class PasswordResetCodeUserRepository(BaseRepository[PasswordResetCode]):
    model = PasswordResetCode
