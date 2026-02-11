from __future__ import annotations

from typing import Any
from typing import Dict

from src.core.app_logging import logger
from src.jobs.base import Job



class DispatchShipment(Job):
    async def run(self, payload: Dict[str, Any]) -> None:
        shipment_id_str = payload.get("shipment_id")
        logger.info(shipment_id_str)
