from __future__ import annotations

from typing import Dict, Any
from src.core.app_logging import logger
from src.email.service import EmailTemplateService
from src.jobs.base import Job

class SendShipAcceptedEmailToShipper(Job):

    async def run(self, payload: Dict[str, Any]) -> None:
        logger.info(f"Sending ship accepted email to shipper -> {payload}")

        EmailTemplateService.send_ship_accepted(
            to_email=payload["to_email"],
            shipper_name=payload["shipper_name"],
            tracking_number=payload["tracking_number"],
            ship_item_count=payload["ship_item_count"],
            origin=payload["origin"],
            destination=payload["destination"],
            pickup_date=payload["pickup_date"],
            delivery_date=payload["delivery_date"],
            status=payload["status"],
        )