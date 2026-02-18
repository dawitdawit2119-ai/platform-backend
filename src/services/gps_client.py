from datetime import datetime, timedelta, timezone
from typing import List, Dict, Any, Optional
import hashlib
import requests

from src.core.app_logging import logger
from src.repositories.gps_client_state_repository import GpsClientStateRepository


class GPS51Client:
    BASE_URL = "https://api.gps51.com/webapi"

    def __init__(
        self,
        username: str,
        password: str,
        gps_repo: GpsClientStateRepository,
        login_type: str = "USER",
        login_from: str = "WEB",
        browser: str = "Chrome/129.0.0.0",
        timeout: int = 15,
    ):
        self.username = username
        self.password = password
        self.gps_client_state_repo = gps_repo  # use injected repo
        self.login_type = login_type
        self.login_from = login_from
        self.browser = browser
        self.timeout = timeout

        self._session = requests.Session()
        self._token: Optional[str] = None
        self._server_id: Optional[int] = None
        self._expires_at: Optional[datetime] = None
        self._last_query_time: int = 0

        # Load latest state from DB (if exists)
        latest_state = self.gps_client_state_repo.get_latest_state()
        if latest_state:
            self._token = latest_state.token
            self._server_id = latest_state.server_id
            self._expires_at = latest_state.token_expires_at
            self._last_query_time = latest_state.last_query_time or 0

    # -----------------------------
    # AUTH SECTION
    # -----------------------------
    @staticmethod
    def _md5_hash(text: str) -> str:
        return hashlib.md5(text.encode("utf-8")).hexdigest()

    def _is_token_valid(self) -> bool:
        if self._token is None or self._expires_at is None:
            return False

        expires_at_utc = self._expires_at
        if expires_at_utc.tzinfo is not None:
            expires_at_utc = expires_at_utc.astimezone(timezone.utc)

        now_utc = datetime.now(timezone.utc)
        return now_utc < expires_at_utc

    def _login(self) -> None:
        logger.info("Logging in to GPS51 API...")

        payload = {
            "type": self.login_type,
            "from": self.login_from,
            "username": self.username,
            "password": self._md5_hash(self.password),
            "browser": self.browser,
        }

        response = self._session.post(
            f"{self.BASE_URL}?action=login",
            json=payload,
            timeout=self.timeout,
        )
        response.raise_for_status()
        data = response.json()

        if data.get("status") != 0:
            error_message = data.get("cause", "Unknown error")
            logger.error(f"GPS51 login failed. Cause: {error_message}")
            raise Exception(f"Login failed: {error_message}")

        self._token = data["token"]
        self._server_id = data["serverid"]

        # Set token expiry 23 hours from now
        self._expires_at = datetime.now(timezone.utc) + timedelta(hours=23)

        # Persist token/server/expiry using injected repo
        latest_state = self.gps_client_state_repo.get_latest_state()
        if latest_state:
            self.gps_client_state_repo.update(latest_state.id, {
                "token": self._token,
                "server_id": self._server_id,
                "token_expires_at": self._expires_at,
            })
        else:
            self.gps_client_state_repo.create({
                "token": self._token,
                "server_id": self._server_id,
                "token_expires_at": self._expires_at,
            })

        logger.info("GPS login successful.")

    def _ensure_authenticated(self):
        if not self._is_token_valid():
            self._login()

    # -----------------------------
    # LAST POSITION
    # -----------------------------
    def get_last_positions(
        self,
        device_ids: List[str],
        last_query_time: Optional[int] = None,
    ) -> Dict[str, Any]:
        if not device_ids:
            raise ValueError("device_ids cannot be empty")

        self._ensure_authenticated()
        last_query_time = last_query_time or self._last_query_time

        url = (
            f"{self.BASE_URL}?action=lastposition"
            f"&token={self._token}"
            f"&serverid={self._server_id}"
            f"&extend=self&streamtype=http"
        )

        payload = {
            "username": self.username,
            "deviceids": device_ids,
            "lastquerypositiontime": last_query_time,
        }

        response = self._session.post(url, json=payload, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        # If token expired or invalid (-1 or 9903), retry once
        if data.get("status") in (-1, 9903):
            logger.warning("GPS token expired. Re-authenticating...")
            self._login()
            return self.get_last_positions(device_ids, last_query_time)

        if data.get("status") != 0:
            status = data.get("status")
            cause = data.get("cause") or "Unknown error"
            logger.error(f"GPS API Error | status={status} | cause={cause}")
            raise Exception(f"GPS API Error: {cause}")

        # Save last query time in DB
        self._last_query_time = data.get("lastquerypositiontime", last_query_time)
        latest_state = self.gps_client_state_repo.get_latest_state()
        if latest_state:
            self.gps_client_state_repo.update(
                latest_state.id,
                {"last_query_time": self._last_query_time},
            )

        return {
            "records": data.get("records", []),
            "next_query_time": self._last_query_time,
        }
