from datetime import datetime, timezone
from src.models.models import Captcha
from src.repositories.base_repository import BaseRepository


class CaptchaRepository(BaseRepository[Captcha]):
    model = Captcha

    def get_captcha_by_id(self, captcha_id: str):
        stmt = self.db.query(Captcha).filter(Captcha.captcha_id == captcha_id)

        # Apply deleted filter
        stmt = self._apply_deleted_filter(stmt, [False])
        captcha = stmt.first()

        self.delete_expired_captchas()

        return captcha
    

    def delete_expired_captchas(self) -> int:
        """
        Find all expired CAPTCHAs and delete them.
        Returns the number of deleted records.
        """
        now = datetime.now(timezone.utc)

        # Query expired captchas
        expired_captchas = self.db.query(Captcha).filter(Captcha.expires_at < now).all()
        count = len(expired_captchas)

        # Delete them
        for captcha in expired_captchas:
            self.db.delete(captcha)

        self.db.commit()
        return count