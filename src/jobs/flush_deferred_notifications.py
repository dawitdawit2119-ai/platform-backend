from __future__ import annotations

from typing import Any, Dict, Optional

from src.jobs.base import Job


class FlushDeferredNotifications(Job):
    """
    Send SMS that were deferred because the recipient was in quiet hours (see send_notification).
    Rows older than NOTIFICATION_DEFERRED_MAX_AGE_HOURS (24h) are dropped.
    Schedule: every 15 minutes. Payload: none.
    """

    def __init__(self, providers: Optional[Dict[str, Any]] = None, session_factory=None):
        self._providers = providers
        self._session_factory = session_factory

    async def run(self, payload: Dict[str, Any]) -> None:
        from src.notifications.deferred import flush_deferred

        await flush_deferred(providers=self._providers, session_factory=self._session_factory)
