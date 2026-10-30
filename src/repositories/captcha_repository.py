from datetime import UTC, datetime
from typing import Optional

from sqlalchemy import delete, select

from src.models.models import Captcha
from src.repositories.base_repository import BaseRepository


class CaptchaRepository(BaseRepository[Captcha]):
    model = Captcha

    def get_captcha_by_id(self, captcha_id: str) -> Optional[Captcha]:
        stmt = select(Captcha).where(Captcha.captcha_id == captcha_id)
        stmt = self._apply_deleted_filter(stmt, [False])
        return self.db.execute(stmt).scalar_one_or_none()

    def consume(self, captcha_id: str) -> Optional[Captcha]:
        """Atomically delete the captcha and return it (None if it did not exist).
        Single use: whatever the answer, a captcha can only be checked once."""
        return self.db.execute(
            delete(Captcha).where(Captcha.captcha_id == captcha_id).returning(Captcha)
        ).scalar_one_or_none()

    def delete_expired_captchas(self) -> int:
        """Delete expired CAPTCHAs (does not commit). Returns the number deleted."""
        result = self.db.execute(delete(Captcha).where(Captcha.expires_at < datetime.now(UTC)))
        return result.rowcount or 0
