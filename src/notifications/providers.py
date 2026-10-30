"""
Channel providers. Provider-agnostic interface: `async send(address, message) -> SendResult`.

SMS:      ConsoleSmsProvider (log only) | AfroMessageSmsProvider (HTTP gateway)
Telegram: MockTelegramProvider          | TelegramBotProvider (Bot API sendMessage)
Email:    ConsoleEmailProvider          | SmtpEmailProvider (existing src.email.sender)

Rules: never log a full phone number / chat id / email, never log or return the bot or
gateway token (httpx errors include the request URL, which for Telegram holds the token).
"""
from __future__ import annotations

import asyncio
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Dict, Optional

import httpx

from src.core.settings.notification_settings import NotificationSettings, notification_settings
from src.notifications.contact import mask_chat_id, mask_email, mask_phone


def _log():
    # Lazy: src.core.app_logging needs the main settings; keep this module importable without them
    from src.core.app_logging import logger

    return logger


@dataclass
class OutgoingMessage:
    text: str
    subject: Optional[str] = None
    silent: bool = False          # Telegram disable_notification (quiet hours)
    link_url: Optional[str] = None
    sensitive: bool = False       # contains a one-time code: never log the text


@dataclass
class TelegramFile:
    content: bytes
    mime_type: Optional[str] = None
    file_path: Optional[str] = None    # Telegram's path (e.g. photos/file_1.jpg); never includes the token


# 1x1 PNG returned by the mock provider so the POD flow works offline
_MOCK_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


@dataclass
class SendResult:
    ok: bool
    provider: str
    message_id: Optional[str] = None
    error: Optional[str] = None


def _loggable(message: "OutgoingMessage") -> str:
    if message.sensitive:
        import re

        return repr(re.sub(r"\d", "*", message.text))
    return repr(message.text)


def _scrub(text: str, *secrets: str) -> str:
    out = str(text)
    for s in secrets:
        if s:
            out = out.replace(s, "***")
    return out[:480]


class ChannelProvider(ABC):
    name: str = "base"

    @abstractmethod
    async def send(self, address: str, message: OutgoingMessage) -> SendResult:
        raise NotImplementedError


# ---------------------------------------------------------------------------
# SMS
# ---------------------------------------------------------------------------
class ConsoleSmsProvider(ChannelProvider):
    name = "console_sms"

    async def send(self, address: str, message: OutgoingMessage) -> SendResult:
        _log().info(f"[console sms] to={mask_phone(address)} chars={len(message.text)} text={_loggable(message)}")
        return SendResult(ok=True, provider=self.name, message_id=f"console-{uuid.uuid4().hex[:12]}")


class AfroMessageSmsProvider(ChannelProvider):
    """
    AfroMessage-style gateway: Authorization: Bearer <token>; params from / sender / to / message.
    POST sends a JSON body, GET sends query params. Success: {"acknowledge": "success",
    "response": {"message_id": ...}}; error: {"acknowledge": "error", "response": {"errors": [...]}}.
    """
    name = "afromessage"

    def __init__(self, cfg: NotificationSettings, client: Optional[httpx.AsyncClient] = None):
        self.cfg = cfg
        self._client = client

    async def send(self, address: str, message: OutgoingMessage) -> SendResult:
        cfg = self.cfg
        params: Dict[str, Any] = {"to": address, "message": message.text}
        if cfg.afromessage_identifier_id:
            params["from"] = cfg.afromessage_identifier_id
        if cfg.afromessage_sender_name:
            params["sender"] = cfg.afromessage_sender_name
        headers = {"Authorization": f"Bearer {cfg.afromessage_token}"}
        try:
            client = self._client or httpx.AsyncClient(timeout=cfg.sms_timeout_seconds)
            try:
                if cfg.afromessage_http_method.upper() == "GET":
                    resp = await client.get(cfg.afromessage_base_url, params=params, headers=headers)
                else:
                    resp = await client.post(cfg.afromessage_base_url, json=params, headers=headers)
            finally:
                if self._client is None:
                    await client.aclose()
            try:
                data = resp.json()
            except ValueError:
                data = {}
            if resp.status_code < 300 and str(data.get("acknowledge", "")).lower() == "success":
                response = data.get("response") or {}
                return SendResult(ok=True, provider=self.name, message_id=str(response.get("message_id") or "") or None)
            errors = (data.get("response") or {}).get("errors") if isinstance(data.get("response"), dict) else None
            err = f"HTTP {resp.status_code}: {errors or data or resp.text[:200]}"
            return SendResult(ok=False, provider=self.name, error=_scrub(err, cfg.afromessage_token, address))
        except httpx.HTTPError as exc:
            return SendResult(
                ok=False, provider=self.name,
                error=_scrub(f"{type(exc).__name__}: {exc}", cfg.afromessage_token, address),
            )


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------
class MockTelegramProvider(ChannelProvider):
    name = "mock_telegram"

    async def download_file(self, file_id: str, max_bytes: Optional[int] = None) -> TelegramFile:
        """Offline stand-in for getFile + download: a tiny PNG."""
        return TelegramFile(content=_MOCK_PNG, mime_type="image/png", file_path="mock/pod.png")

    async def send(self, address: str, message: OutgoingMessage) -> SendResult:
        _log().info(f"[mock telegram] to={mask_chat_id(address)} silent={message.silent} text={_loggable(message)}")
        return SendResult(ok=True, provider=self.name, message_id=f"mock-{uuid.uuid4().hex[:12]}")


class TelegramBotProvider(ChannelProvider):
    name = "telegram"

    def __init__(self, cfg: NotificationSettings, client: Optional[httpx.AsyncClient] = None):
        self.cfg = cfg
        self._client = client

    def _url(self, method: str) -> str:
        return f"{self.cfg.telegram_api_base_url.rstrip('/')}/bot{self.cfg.telegram_bot_token}/{method}"

    async def call(self, method: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Raw Bot API call. Raises RuntimeError with a scrubbed message on failure."""
        try:
            client = self._client or httpx.AsyncClient(timeout=self.cfg.telegram_timeout_seconds)
            try:
                resp = await client.post(self._url(method), json=payload)
            finally:
                if self._client is None:
                    await client.aclose()
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise RuntimeError(_scrub(f"{type(exc).__name__}: {exc}", self.cfg.telegram_bot_token)) from None
        if not data.get("ok"):
            raise RuntimeError(_scrub(
                f"telegram error {data.get('error_code')}: {data.get('description')}", self.cfg.telegram_bot_token
            ))
        return data.get("result") or {}

    async def send(self, address: str, message: OutgoingMessage) -> SendResult:
        try:
            result = await self.call("sendMessage", {
                "chat_id": address,
                "text": message.text[:4096],
                "disable_notification": bool(message.silent),
                "link_preview_options": {"is_disabled": True},
            })
            return SendResult(ok=True, provider=self.name, message_id=str(result.get("message_id") or "") or None)
        except RuntimeError as exc:
            return SendResult(ok=False, provider=self.name, error=_scrub(str(exc), address))

    async def get_file_url(self, file_id: str) -> str:
        """Temporary download URL for a Telegram file. Contains the bot token: never return it to clients."""
        result = await self.call("getFile", {"file_id": file_id})
        path = result.get("file_path")
        if not path:
            raise RuntimeError("telegram getFile returned no file_path")
        return f"{self.cfg.telegram_api_base_url.rstrip('/')}/file/bot{self.cfg.telegram_bot_token}/{path}"

    async def download_file(self, file_id: str, max_bytes: Optional[int] = None) -> TelegramFile:
        """getFile + download. Raises RuntimeError (token scrubbed) on any failure or when too large."""
        result = await self.call("getFile", {"file_id": file_id})
        path = result.get("file_path")
        if not path:
            raise RuntimeError("telegram getFile returned no file_path")
        size = result.get("file_size")
        if max_bytes and size and int(size) > max_bytes:
            raise RuntimeError(f"telegram file too large ({size} bytes)")
        url = f"{self.cfg.telegram_api_base_url.rstrip('/')}/file/bot{self.cfg.telegram_bot_token}/{path}"
        try:
            client = self._client or httpx.AsyncClient(timeout=self.cfg.telegram_timeout_seconds)
            try:
                resp = await client.get(url)
            finally:
                if self._client is None:
                    await client.aclose()
        except httpx.HTTPError as exc:
            raise RuntimeError(_scrub(f"{type(exc).__name__}: {exc}", self.cfg.telegram_bot_token)) from None
        if resp.status_code != 200:
            raise RuntimeError(f"telegram file download HTTP {resp.status_code}")
        if max_bytes and len(resp.content) > max_bytes:
            raise RuntimeError(f"telegram file too large ({len(resp.content)} bytes)")
        mime = (resp.headers.get("content-type") or "").split(";")[0].strip() or None
        return TelegramFile(content=resp.content, mime_type=mime, file_path=path)


# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------
class ConsoleEmailProvider(ChannelProvider):
    name = "console_email"

    async def send(self, address: str, message: OutgoingMessage) -> SendResult:
        _log().info(f"[console email] to={mask_email(address)} subject={message.subject!r} text={_loggable(message)}")
        return SendResult(ok=True, provider=self.name, message_id=f"console-{uuid.uuid4().hex[:12]}")


class SmtpEmailProvider(ChannelProvider):
    """Generic notification email through the existing renderer + SMTP sender."""
    name = "smtp"

    async def send(self, address: str, message: OutgoingMessage) -> SendResult:
        from src.email.renderer import render_template
        from src.email.sender import send_email

        def _send():
            html = render_template("notification_generic.html", {
                "subject": message.subject or "",
                "body": message.text,
                "link_url": message.link_url,
            })
            send_email(to_email=address, subject=message.subject or "", message=html)

        try:
            await asyncio.to_thread(_send)
            return SendResult(ok=True, provider=self.name)
        except Exception as exc:  # smtplib raises many types
            return SendResult(ok=False, provider=self.name, error=_scrub(f"{type(exc).__name__}: {exc}", address))


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------
def get_telegram_file_provider(cfg: Optional[NotificationSettings] = None):
    """Provider with `download_file(file_id)`: the Bot API one, or the offline mock."""
    cfg = cfg or notification_settings
    return TelegramBotProvider(cfg) if cfg.effective_telegram_provider() == "telegram" else MockTelegramProvider()


def get_provider(channel: str, cfg: Optional[NotificationSettings] = None) -> ChannelProvider:
    cfg = cfg or notification_settings
    if channel == "sms":
        return AfroMessageSmsProvider(cfg) if cfg.effective_sms_provider() == "afromessage" else ConsoleSmsProvider()
    if channel == "telegram":
        return TelegramBotProvider(cfg) if cfg.effective_telegram_provider() == "telegram" else MockTelegramProvider()
    if channel == "email":
        return SmtpEmailProvider() if cfg.effective_email_provider() == "smtp" else ConsoleEmailProvider()
    raise ValueError(f"Unknown channel {channel!r}")
