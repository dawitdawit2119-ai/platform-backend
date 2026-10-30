"""
Telegram bot webhook.

Suggested mount: api_router.include_router(telegram.router, prefix="/webhooks", tags=["Webhooks"])
-> POST /api/v1/webhooks/telegram/{secret}

Register with Telegram (once, outside the app):
    setWebhook url=<api>/api/v1/webhooks/telegram/<TELEGRAM_WEBHOOK_PATH_SECRET>
               secret_token=<TELEGRAM_WEBHOOK_HEADER_SECRET>
               allowed_updates=["message"]
"""
from __future__ import annotations

import hmac
from typing import Optional

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from src.core.db.session import get_db
from src.core.settings.notification_settings import notification_settings as cfg

router = APIRouter()

MAX_UPDATE_BYTES = 256 * 1024


def _log():
    from src.core.app_logging import logger

    return logger


def _secret_ok(given: Optional[str], expected: str) -> bool:
    return bool(expected) and given is not None and hmac.compare_digest(given.encode(), expected.encode())


@router.post("/telegram/{secret}", include_in_schema=False)
async def telegram_webhook(
    secret: str,
    request: Request,
    x_telegram_bot_api_secret_token: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    # Both the path segment and the header must match; unconfigured -> behave as if absent
    if not (_secret_ok(secret, cfg.telegram_webhook_path_secret)
            and _secret_ok(x_telegram_bot_api_secret_token, cfg.telegram_webhook_header_secret)):
        return JSONResponse(status_code=404, content={"detail": "Not Found"})

    body = await request.body()
    if len(body) > MAX_UPDATE_BYTES:
        return JSONResponse(status_code=200, content={})
    try:
        update = await request.json()
    except ValueError:
        return JSONResponse(status_code=200, content={})
    if not isinstance(update, dict):
        return JSONResponse(status_code=200, content={})

    from src.notifications.telegram_bot import handle_update

    db.info["current_user_id"] = None
    try:
        reply = handle_update(db, update)
    except Exception:
        db.rollback()
        # Always 200 so Telegram does not retry the same update forever
        _log().exception(f"telegram webhook: failed to handle update {update.get('update_id')}")
        return JSONResponse(status_code=200, content={})
    # Reply via the webhook response (Bot API method in the body): no outbound call needed
    return JSONResponse(status_code=200, content=reply or {})
