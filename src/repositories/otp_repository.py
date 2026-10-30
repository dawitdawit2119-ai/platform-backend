from datetime import UTC, datetime
from typing import Optional

from sqlalchemy import select, update

from src.models.models import Otp
from src.repositories.base_repository import BaseRepository


class OtpRepository(BaseRepository[Otp]):
    model = Otp

    def invalidate_unused_for_user(self, user_id: int) -> None:
        """Mark every still-unused code of the user as used (does not commit)."""
        self.db.execute(
            update(Otp)
            .where(Otp.user_id == user_id, Otp.used.is_(False))
            .values(used=True, used_at=datetime.now(UTC))
        )

    def get_active_for_user_for_update(self, user_id: int) -> Optional[Otp]:
        """Newest unused, unexpired code of the user, row-locked."""
        return self.db.execute(
            select(Otp)
            .where(
                Otp.user_id == user_id,
                Otp.used.is_(False),
                Otp.deleted.is_(False),
                Otp.expires_at >= datetime.now(UTC),
            )
            .order_by(Otp.created_at.desc(), Otp.id.desc())
            .limit(1)
            .with_for_update()
        ).scalar_one_or_none()
