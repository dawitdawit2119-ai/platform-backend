from __future__ import annotations

from typing import Any
from typing import Dict

from src.core.app_logging import logger
from src.jobs.base import Job


class ShipmentGpsTracker(Job):
    async def run(self, payload: Dict[str, Any]) -> None:
        logger.info(f"Starting Shipment GPS Tracker job -> {payload} ")

