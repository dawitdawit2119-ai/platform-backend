from __future__ import annotations

import asyncio
from typing import Any, Dict

from src.core.app_logging import logger
from src.jobs.base import Job
from src.repositories.contract_rate_repository import ContractRateRepository
from src.repositories.dependencies import get_instance


class ExpireContractRates(Job):
    """Sets ACTIVE contract rates whose valid_to has passed to EXPIRED. Schedule: daily."""

    async def run(self, payload: Dict[str, Any]) -> None:
        repo: ContractRateRepository = get_instance(ContractRateRepository)
        try:
            affected = await asyncio.to_thread(repo.expire_past_contracts)
        finally:
            repo.db.close()
        logger.info(f"expire_contract_rates: {affected} contract rates expired")
