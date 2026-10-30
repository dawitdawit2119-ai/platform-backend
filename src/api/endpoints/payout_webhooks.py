"""
Signed payout callbacks from providers.

Mount (src/api/router.py):
    api_router.include_router(payout_webhooks.router, prefix="/webhooks", tags=["Webhooks"])
-> POST /api/v1/webhooks/payouts/{provider}     provider: telebirr | cbe_birr (| telebirr_sim | cbe_birr_sim outside PROD)

No auth token: the provider signature is the authentication (verified per provider, constant-time
compare). Callbacks older than FINANCE_PAYOUT_CALLBACK_MAX_AGE_MINUTES are rejected; a re-delivered
callback (same nonce) gets 200 {"status": "duplicate"}. Unknown provider -> 404, bad signature -> 401.
A processing error -> 500 so the provider retries.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from src.aws_sqs_client.dependencies import get_sqs_client
from src.aws_sqs_client.sqs_client import SQSClient
from src.core.db.session import get_db
from src.services import payout_rails_service as rails

router = APIRouter()


def _log():
    from src.core.app_logging import logger

    return logger


@router.post("/payouts/{provider}", include_in_schema=False)
async def payout_provider_callback(
    provider: str,
    request: Request,
    db: Session = Depends(get_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    body = await request.body()
    try:
        outcome = rails.process_callback(db, provider, dict(request.headers), body)
        if outcome.http_status == 200:
            db.commit()
        else:
            db.rollback()
    except Exception:
        db.rollback()
        _log().exception(f"payout callback from {provider[:30]}: processing failed")
        return JSONResponse(status_code=500, content={"detail": "Internal error"})
    for message in outcome.messages:
        try:
            await sqs_client.publish_message(message_body=message)
        except Exception as exc:
            _log().error(f"payout callback: failed to publish notification: {type(exc).__name__}")
    return JSONResponse(status_code=outcome.http_status, content=outcome.body)
