from __future__ import annotations

from typing import Dict, Any
from src.core.app_logging import logger
from src.email.service import EmailTemplateService
from src.jobs.base import Job

class SendCommissionEmailToTransporter(Job):

    async def run(self, payload: Dict[str, Any]) -> None:
        logger.info(f"Sending commission email to transporter -> {payload}")

        EmailTemplateService.send_commission_notification(
            to_email=payload["to_email"],
            transporter_name=payload["transporter_name"],
            ship_tracking_number=payload["ship_tracking_number"],
            ship_item_count=payload["ship_item_count"],
            commission=payload["commission"],
            vat=payload["vat"],
            total=payload["total"]
        )