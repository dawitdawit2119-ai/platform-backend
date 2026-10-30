from __future__ import annotations

import asyncio
from typing import Any, Dict

from src.core.app_logging import logger
from src.jobs.base import Job


class DriverScorecardBackfill(Job):
    """
    Daily: compute driver trip scores for delivered ship items that have a driver and truck
    but no score yet (e.g. delivered before scorecards existed, or the delivery hook failed).

    Payload (optional): {"batch_size": 200, "recompute_ship_item_ids": [1, 2]}
    """

    async def run(self, payload: Dict[str, Any]) -> None:
        payload = payload or {}

        def sync_job() -> int:
            from sqlalchemy import select

            from src.core.db.session import SessionLocal
            from src.core.settings.tracking_settings import tracking_settings
            from src.domain.enums.ship_item import ShipItemStatusEnum
            from src.models.models import ShipItem
            from src.models.tracking import DriverTripScore
            from src.services.tracking.scorecard import compute_trip_score

            batch = int(payload.get("batch_size") or tracking_settings.backfill_batch_size)
            with SessionLocal() as db:
                ids = list(payload.get("recompute_ship_item_ids") or [])
                if not ids:
                    ids = list(db.scalars(
                        select(ShipItem.id)
                        .outerjoin(DriverTripScore, DriverTripScore.ship_item_id == ShipItem.id)
                        .where(
                            ShipItem.status == ShipItemStatusEnum.DELIVERED,
                            ShipItem.driver_id.is_not(None),
                            ShipItem.truck_id.is_not(None),
                            ShipItem.deleted.is_(False),
                            DriverTripScore.id.is_(None),
                        )
                        .order_by(ShipItem.id.desc())
                        .limit(batch)
                    ).all())
                done = 0
                for ship_item_id in ids:
                    try:
                        if compute_trip_score(db, ship_item_id, commit=True):
                            done += 1
                    except Exception as exc:
                        db.rollback()
                        logger.error(f"driver_scorecard_backfill: ship_item {ship_item_id} failed: {exc}")
                return done

        done = await asyncio.to_thread(sync_job)
        logger.info(f"driver_scorecard_backfill: computed {done} trip scores")
