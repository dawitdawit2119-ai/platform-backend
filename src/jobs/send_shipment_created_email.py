from __future__ import annotations

from typing import Any, Dict

from src.core.app_logging import logger
from src.email.service import EmailTemplateService
from src.jobs.base import Job


class SendShipmentCreatedEmail(Job):

    async def run(self, payload: Dict[str, Any]) -> None:
        logger.info(f"Sending shipment created email -> {payload}")

        EmailTemplateService.send_shipment_created(
            to_email=payload["to_email"],
            shipper_name=payload["shipper_name"],
            tracking_number=payload["tracking_number"],
            origin=payload["origin"],
            destination=payload["destination"],
            pickup_date=payload["pickup_date"],
            delivery_date=payload["delivery_date"],
            status=payload["status"],
        )