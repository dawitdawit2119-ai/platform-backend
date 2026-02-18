from typing import Optional
from sqlalchemy import select, desc
from src.models.models import GPSClientState
from src.repositories.base_repository import BaseRepository

class GpsClientStateRepository(BaseRepository[GPSClientState]):
    model = GPSClientState

    def get_latest_state(self) -> Optional[GPSClientState]:
        """
        Returns the latest GPSClientState row.
        Mostly used when there is only one row in the table.
        """
        stmt = (
            select(GPSClientState)
            .where(GPSClientState.deleted.is_(False))
            .order_by(desc(GPSClientState.updated_at), desc(GPSClientState.id))
            .limit(1)
        )

        def action() -> Optional[GPSClientState]:
            return self.db.scalars(stmt).first()

        return self._execute(action)
