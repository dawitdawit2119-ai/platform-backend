from datetime import datetime
from src.models.models import Otp
from src.repositories.base_repository import BaseRepository


class OtpRepository(BaseRepository[Otp]):
    model = Otp


    def get_code(self, code: str, user_id: int):
        
        return self.db.query(Otp).filter(
                Otp.user_id == user_id,
                Otp.code == code,
                Otp.expires_at >= datetime.utcnow(),
                Otp.used.is_(False)
                ).first()
        
