from collections import defaultdict
from typing import List, Dict
from sqlalchemy import Integer, and_, func, or_, select,insert
from src.api.schemas.public_tracking import LocationLogResponse, PublicTrackingFilter, PublicTrackingResponse
from src.domain.enums.location import RESOLUTION_MIDDLE_POINTS, TrajectoryResolution
from src.models.models import LocationLog
from src.repositories.base_repository import BaseRepository


class LocationLogRepository(BaseRepository[LocationLog]):
    model = LocationLog

    """ 
        |                    | NTILE (rows)                            | Distance-based             |
        |--------------------|-----------------------------------------|----------------------------|
        | **Bucket unit**    | Equal row count                         | Equal km traveled          |
        | **Idle handling**  | Many points, same location              | Collapses to 1 point       |
        | **Fast highway**   | Under-samples (few rows, long distance) | Properly sampled           |
        | **Dense city**     | Over-samples (slow speed, many rows)    | Even coverage              |
        | **Implementation** | Simple                                  | Complex (haversine in SQL) |
        | **Best for**       | Uniform speed routes                    | Real-world truck routes    |
    
    """
    def get_latest_locations_for_trucks_distance(self, truck_ids: List[int]) -> List[LocationLog]:
  
    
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


    async def get_locations_trajectory_for_trucks_all(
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

    async def get_locations_trajectory_for_trucks_with_time(
        self,
        filters: List[PublicTrackingFilter],
        resolution: TrajectoryResolution = TrajectoryResolution.MID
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

        MIDDLE_POINTS: int = RESOLUTION_MIDDLE_POINTS[resolution]

        subq = (
            select(
                LocationLog,
                func.row_number().over(
                    partition_by=LocationLog.truck_id,
                    order_by=LocationLog.update_time.asc()
                ).label("rn"),
                func.count().over(
                    partition_by=LocationLog.truck_id
                ).label("total"),
                func.ntile(MIDDLE_POINTS).over(
                    partition_by=LocationLog.truck_id,
                    order_by=LocationLog.update_time.asc()
                ).label("tile"),
            )
            .where(or_(*conditions))
            .subquery()
        )

        inner = (
            select(
                subq,
                func.row_number().over(
                    partition_by=[subq.c.truck_id, subq.c.tile],
                    order_by=subq.c.update_time.asc()
                ).label("tile_rn")
            )
            .subquery()
        )
        stmt = (
            select(inner)
            .where(
                or_(
                    inner.c.tile_rn == 1,           # first of each tile (covers first + middles)
                    inner.c.rn == inner.c.total,    # always include last point
                )
            )
            .order_by(inner.c.truck_id, inner.c.update_time.asc())
        )

        location_logs = self.db.execute(stmt).mappings().all()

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



    async def get_locations_trajectory_for_trucks_with_distance(
        self,
        filters: List[PublicTrackingFilter],
        resolution: TrajectoryResolution = TrajectoryResolution.MID,
    ) -> List[PublicTrackingResponse]:
        if not filters:
            return []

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

        MIDDLE_POINTS = RESOLUTION_MIDDLE_POINTS[resolution]

        # Step 1: per-row incremental haversine distance using lag()
        lag_subq = (
            select(
                LocationLog,
                func.row_number().over(
                    partition_by=LocationLog.truck_id,
                    order_by=LocationLog.update_time.asc()
                ).label("rn"),
                func.count().over(
                    partition_by=LocationLog.truck_id
                ).label("total"),
                (
                    6371 * 2 * func.asin(
                        func.sqrt(
                            func.pow(
                                func.sin(
                                    func.radians(
                                        LocationLog.latitude -
                                        func.lag(LocationLog.latitude, 1, LocationLog.latitude).over(
                                            partition_by=LocationLog.truck_id,
                                            order_by=LocationLog.update_time.asc()
                                        )
                                    ) / 2
                                ), 2
                            ) +
                            func.cos(func.radians(
                                func.lag(LocationLog.latitude, 1, LocationLog.latitude).over(
                                    partition_by=LocationLog.truck_id,
                                    order_by=LocationLog.update_time.asc()
                                )
                            )) *
                            func.cos(func.radians(LocationLog.latitude)) *
                            func.pow(
                                func.sin(
                                    func.radians(
                                        LocationLog.longitude -
                                        func.lag(LocationLog.longitude, 1, LocationLog.longitude).over(
                                            partition_by=LocationLog.truck_id,
                                            order_by=LocationLog.update_time.asc()
                                        )
                                    ) / 2
                                ), 2
                            )
                        )
                    )
                ).label("step_distance_km"),
            )
            .where(or_(*conditions))
            .subquery()
        )

        # Step 2: cumulative distance sum per truck
        subq = (
            select(
                lag_subq,
                func.sum(lag_subq.c.step_distance_km).over(
                    partition_by=lag_subq.c.truck_id,
                    order_by=lag_subq.c.update_time.asc(),
                    rows=(None, 0)
                ).label("cum_distance_km"),
            )
            .subquery()
        )

        # Step 3: assign distance-based bucket using width_bucket()
        # This correctly divides the TOTAL distance into exactly MIDDLE_POINTS equal parts
        total_distance = func.max(subq.c.cum_distance_km).over(
            partition_by=subq.c.truck_id
        )
        tiled = (
            select(
                subq,
                func.width_bucket(
                    subq.c.cum_distance_km,
                    0,                                           # min
                    func.coalesce(total_distance, 0) + 0.001,    # max + tiny epsilon → final point always lands in last bucket
                    MIDDLE_POINTS                                # number of buckets = MIDDLE_POINTS
                ).label("tile")
            )
            .subquery()
        )

        # Step 4: pick first row per (truck, tile)
        inner = (
            select(
                tiled,
                func.row_number().over(
                    partition_by=[tiled.c.truck_id, tiled.c.tile],
                    order_by=tiled.c.update_time.asc()
                ).label("tile_rn")
            )
            .subquery()
        )

        # Step 5: filter — first point of each tile + always the very last point
        # (ensures true final position is never dropped when truck stops in last bucket)
        stmt = (
            select(inner)
            .where(
                or_(
                    inner.c.tile_rn == 1,
                    inner.c.rn == inner.c.total,
                )
            )
            .order_by(inner.c.truck_id, inner.c.update_time.asc())
        )

        # Execute
        location_logs = self.db.execute(stmt).mappings().all()

        # Group by truck
        grouped: dict = defaultdict(list)
        for log in location_logs:
            grouped[log["truck_id"]].append(log)

        # Build final response
        result: List[PublicTrackingResponse] = []
        for f in filters:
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

    async def get_locations_trajectory_for_trucks(
        self,
        filters: List[PublicTrackingFilter],
        resolution: TrajectoryResolution = TrajectoryResolution.MID,
    ) -> List[PublicTrackingResponse]:
        if not filters:
            return []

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

        MIDDLE_POINTS = RESOLUTION_MIDDLE_POINTS[resolution]

        # Step 1: per-row incremental haversine distance using lag()
        lag_subq = (
            select(
                LocationLog,
                func.row_number().over(
                    partition_by=LocationLog.truck_id,
                    order_by=LocationLog.update_time.asc()
                ).label("rn"),
                func.count().over(
                    partition_by=LocationLog.truck_id
                ).label("total"),
                (
                    6371 * 2 * func.asin(
                        func.sqrt(
                            func.pow(
                                func.sin(
                                    func.radians(
                                        LocationLog.latitude -
                                        func.lag(LocationLog.latitude, 1, LocationLog.latitude).over(
                                            partition_by=LocationLog.truck_id,
                                            order_by=LocationLog.update_time.asc()
                                        )
                                    ) / 2
                                ), 2
                            ) +
                            func.cos(func.radians(
                                func.lag(LocationLog.latitude, 1, LocationLog.latitude).over(
                                    partition_by=LocationLog.truck_id,
                                    order_by=LocationLog.update_time.asc()
                                )
                            )) *
                            func.cos(func.radians(LocationLog.latitude)) *
                            func.pow(
                                func.sin(
                                    func.radians(
                                        LocationLog.longitude -
                                        func.lag(LocationLog.longitude, 1, LocationLog.longitude).over(
                                            partition_by=LocationLog.truck_id,
                                            order_by=LocationLog.update_time.asc()
                                        )
                                    ) / 2
                                ), 2
                            )
                        )
                    )
                ).label("step_distance_km"),
            )
            .where(or_(*conditions))
            .subquery()
        )

        # Step 2: cumulative distance sum per truck
        subq = (
            select(
                lag_subq,
                func.sum(lag_subq.c.step_distance_km).over(
                    partition_by=lag_subq.c.truck_id,
                    order_by=lag_subq.c.update_time.asc(),
                    rows=(None, 0)
                ).label("cum_distance_km"),
            )
            .subquery()
        )

        # Step 3: assign distance-based tile bucket
        total_distance = func.max(subq.c.cum_distance_km).over(
            partition_by=subq.c.truck_id
        )

        tiled = (
            select(
                subq,
                func.least(
                    func.floor(
                        subq.c.cum_distance_km /
                        func.nullif(total_distance, 0) *
                        MIDDLE_POINTS
                    ).cast(Integer),
                    MIDDLE_POINTS - 1
                ).label("tile")
            )
            .subquery()
        )

        # Step 4: pick first row per (truck, tile)
        inner = (
            select(
                tiled,
                func.row_number().over(
                    partition_by=[tiled.c.truck_id, tiled.c.tile],
                    order_by=tiled.c.update_time.asc()
                ).label("tile_rn")
            )
            .subquery()
        )

        # Step 5: filter — first of each tile + always last point
        stmt = (
            select(inner)
            .where(
                or_(
                    inner.c.tile_rn == 1,
                    inner.c.rn == inner.c.total,
                )
            )
            .order_by(inner.c.truck_id, inner.c.update_time.asc())
        )

        location_logs = self.db.execute(stmt).mappings().all()

        grouped: dict = defaultdict(list)
        for log in location_logs:
            grouped[log["truck_id"]].append(log)

        result: List[PublicTrackingResponse] = []
        for f in filters:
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
