from __future__ import annotations
from typing import Any, Dict
import asyncio
from src.core.app_logging import logger
from src.jobs.base import Job
from src.repositories.dependencies import get_instance
from src.repositories.price_quote_repository import PriceQuoteRepository

class ValidateQuoteValidity(Job):

    async def run(self, payload: Dict[str, Any]) -> None:
        logger.info(f"Running daily quote validation job -> {payload}")

        # Get repository instance
        price_quote_repo: PriceQuoteRepository = get_instance(PriceQuoteRepository)

        # Bulk expire quotes in a separate thread to avoid blocking
        affected_rows = await asyncio.to_thread(price_quote_repo.expire_active_quotes)

        logger.info(
            f"Quote validation completed. "
            f"{affected_rows} expired ACTIVE quotes were set to INACTIVE."
        )
