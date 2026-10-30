"""
Shipper shares the public tracking link by SMS / Telegram.

Suggested mount: api_router.include_router(tracking_share.router, prefix="/ship", tags=["Ship"])
-> POST /api/v1/ship/{ship_id}/share-tracking
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from src.api.schemas.engagement import ShareTrackingRequest, ShareTrackingResponse
from src.api.schemas.generic import GenericCUDResponse
from src.aws_sqs_client.dependencies import get_sqs_client
from src.aws_sqs_client.sqs_client import SQSClient
from src.core.db.session import get_db
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import shipper_only
from src.core.settings.notification_settings import notification_settings as cfg
from src.domain.ship_status import TRACKABLE_SHIP_STATUSES
from src.models.models import Ship
from src.notifications.hooks import count_recent_shares, send_tracking_link

router = APIRouter()


@router.post("/{ship_id}/share-tracking", response_model=GenericCUDResponse[ShareTrackingResponse])
async def share_tracking_link(
    ship_id: int,
    payload: ShareTrackingRequest,
    user: dict = Depends(shipper_only),
    db: Session = Depends(get_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    org_id = user.get("organization_id")
    ship = db.get(Ship, ship_id)
    # Own ships only (explicit tenant check; 404 so ids of other shippers are not revealed)
    if ship is None or ship.deleted or org_id is None or ship.shipper_id != org_id:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Ship not found", code="SHIP_NOT_FOUND")
    if ship.status not in TRACKABLE_SHIP_STATUSES:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST,
                                  "Tracking is only available while the shipment is active.",
                                  code="SHIP_NOT_TRACKABLE")
    if len(payload.phones) > cfg.tracking_share_max_phones:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST,
                                  f"At most {cfg.tracking_share_max_phones} phone numbers per share.",
                                  code="TOO_MANY_PHONES")
    used = count_recent_shares(db, ship_id)
    limit = cfg.tracking_share_max_per_ship_per_day
    if used >= limit:
        raise CustomHTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                                  f"The tracking link can be shared at most {limit} times per day.",
                                  code="TRACKING_SHARE_RATE_LIMITED")

    include_org = payload.include_my_organization
    if include_org is None:
        include_org = not payload.phones

    db.info["current_user_id"] = int(user["sub"])
    db.info["organization_id"] = org_id
    message = await send_tracking_link(
        ship_id, payload.phones, db=db, sqs_client=sqs_client,
        shared_by_user_id=int(user["sub"]), include_shipper=include_org,
    )
    if message is None:
        raise CustomHTTPException(status.HTTP_502_BAD_GATEWAY, "Could not send the tracking link, try again.",
                                  code="TRACKING_SHARE_FAILED")
    return GenericCUDResponse(
        status=True,
        success_message="Tracking link sent",
        result=ShareTrackingResponse(
            ship_id=ship_id,
            tracking_url=cfg.tracking_url(ship.tracking_number),
            recipients=len(message["payload"]["recipients"]),
            remaining_today=max(0, limit - used - 1),
        ),
    )
