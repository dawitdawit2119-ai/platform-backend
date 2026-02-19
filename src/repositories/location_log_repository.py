from collections import defaultdict
from typing import List, Dict
from sqlalchemy import and_, or_, select,insert
from src.api.schemas.public_tracking import LocationLogResponse, PublicTrackingFilter, PublicTrackingResponse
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


    async def get_locations_trajectory_for_trucks(
        self,
        filters: List[PublicTrackingFilter]
    ) -> List[PublicTrackingResponse]:

        if not filters:
            return []

        # Build per-truck conditions (some may have time filter, some not)
        conditions = []
        for f in filters:
            if f.updated_at:
                conditions.append(
                    and_(
                        LocationLog.truck_id == f.truck_id,
                        LocationLog.update_time >= f.updated_at
                    )
                )
            else:
                conditions.append(LocationLog.truck_id == f.truck_id)

        stmt = (
            select(LocationLog)
            .where(or_(*conditions))
            .order_by(LocationLog.truck_id, LocationLog.update_time.asc())   # chronological
        )

        location_logs: List[LocationLog] = self.db.execute(stmt).scalars().all()

        # Group by truck_id
        grouped = defaultdict(list)
        for log in location_logs:
            grouped[log.truck_id].append(log)

        # Build final response — one entry per input filter (even if no new locations)
        result: List[PublicTrackingResponse] = []
        for f in filters:                                 # preserve input order
            logs = grouped.get(f.truck_id, [])
            location_responses = [
                LocationLogResponse.model_validate(log) for log in logs
            ]

            result.append(
                PublicTrackingResponse(
                    truck_id=f.truck_id,
                    ship_item=f.ship_item,
                    location_log=location_responses,
                )
            )

        return result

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
