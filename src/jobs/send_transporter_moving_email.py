from __future__ import annotations
from typing import Dict, Any
from src.core.app_logging import logger
from src.email.service import EmailTemplateService
from src.jobs.base import Job


class SendTransporterMovingEmail(Job):
    async def run(self, payload: Dict[str, Any]) -> None:
        logger.info(f"Sending transporter moving email -> {payload}")
        EmailTemplateService.send_transporter_moving(
            to_email=payload["to_email"],
            shipper_name=payload["shipper_name"],
            transporter_name=payload["transporter_name"],
            ship_tracking_number=payload["ship_tracking_number"],
            ship_item_count=payload["ship_item_count"],
            origin=payload["origin"],
            destination=payload["destination"],
            pickup_date=payload["pickup_date"],
            delivery_date=payload["delivery_date"],
        )