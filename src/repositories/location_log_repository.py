from typing import List
from sqlalchemy import select,insert
from src.models.models import LocationLog
from src.repositories.base_repository import BaseRepository


class LocationLogRepository(BaseRepository[LocationLog]):
    model = LocationLog

    def get_latest_locations_for_trucks(self, truck_ids: List[int]) -> List[LocationLog]:
        if not truck_ids:
            return []

        stmt = (
            select(LocationLog)
            .distinct(LocationLog.truck_id)
            .where(
                LocationLog.truck_id.in_(truck_ids),
                LocationLog.deleted.is_(False),
            )
            .order_by(
                LocationLog.truck_id,      # required for DISTINCT ON
                LocationLog.gps_time.desc(),
                LocationLog.id.desc(),     # tie-breaker if gps_time is same
            )
        )

        def action():
            return list(self.db.scalars(stmt).all())

        return self._execute(action)


    def bulk_insert(self, objects: List[LocationLog]) -> None:
        """
        Bulk insert using ORM (keeps property setters working).
        Accepts list of LocationLog model instances.
        """

        if not objects:
            return

        def action():
            self.db.add_all(objects)
            self.db.commit()

        self._execute(action)
