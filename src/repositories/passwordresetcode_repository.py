from datetime import datetime
from src.models.models import PasswordResetCode, ShipperUser
from src.repositories.base_repository import BaseRepository


class PasswordResetCodRepository(BaseRepository[PasswordResetCode]):
    model = PasswordResetCode


    def get_code(self, code: str, user_id: int):
        
        return self.db.query(PasswordResetCode).filter(
                PasswordResetCode.user_id == user_id,
                PasswordResetCode.code == code,
                PasswordResetCode.expires_at >= datetime.utcnow(),
                PasswordResetCode.used.is_(False)
                ).first()
        
