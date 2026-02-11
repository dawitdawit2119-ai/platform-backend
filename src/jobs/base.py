from __future__ import annotations

from abc import ABC
from abc import abstractmethod
from typing import Any
from typing import Dict


class Job(ABC):
    """Abstract base class for all jobs."""

    @abstractmethod
    async def run(self, payload: Dict[str, Any]) -> None:
        """Execute the job logic."""
        raise NotImplementedError
