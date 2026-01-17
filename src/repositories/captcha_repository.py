from datetime import UTC, datetime, timedelta, timezone
from src.core.db.decorators import transactional
from src.models.models import Captcha
from src.repositories.base_repository import BaseRepository


class CaptchaRepository(BaseRepository[Captcha]):
    model = Captcha

    # @transactional()
    def test_transaction(self):

        new_captcha = Captcha(
            captcha_id = "jsdjhjshdjshdj7",
            solution = "sssss",
            expires_at = datetime.now(UTC) + timedelta(seconds=1000)
        )
        self.create(obj_in=new_captcha.to_dict(include_solution=True))

        new_captcha2 = Captcha(
            captcha_id = "jsdjhjshdjshdj8",
            solution = "sssss2",
            expires_at = datetime.now(UTC) + timedelta(seconds=1000)
        )
        self.create(obj_in=new_captcha2.to_dict(include_solution=True))
        
        # raise Exception("FAIL")
        return "OK!"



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