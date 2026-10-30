"""
Automatic matching (push offers) and backhaul.

Register in src/api/router.py:
    api_router.include_router(matching.transporter_router, prefix="/matching", tags=["Matching"])
    api_router.include_router(matching.cs_router, prefix="/cs", tags=["CustomerSupport"])
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from src.api.schemas.generic import GenericCUDResponse
from src.api.schemas.pricing import (
    AcceptOfferResult,
    AutoOfferRequest,
    AutoOfferResult,
    BackhaulResponse,
    DeclineOfferRequest,
    LoadOfferCSResponse,
    LoadOfferPaginatedResponse,
    LoadOfferResponse,
    ShipLoadOffersResponse,
)
from src.aws_sqs_client.dependencies import get_sqs_client
from src.aws_sqs_client.sqs_client import SQSClient
from src.core.app_logging import logger
from src.core.db.session import get_db
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import cs_only, get_current_user, get_current_user_tenant, transporter_only
from src.domain.enums.pricing import LoadOfferStatusEnum
from src.repositories.load_offer_repository import LoadOfferRepository
from src.services.backhaul_service import find_backhaul_loads
from src.services.load_matching_service import (
    accept_offer,
    all_containers_covered,
    auto_offer_for_ship,
    cancel_offer_by_cs,
    cancel_open_offers_for_ship,
    decline_offer,
)

transporter_router = APIRouter(dependencies=[Depends(transporter_only)])
cs_router = APIRouter(dependencies=[Depends(cs_only)])


async def _publish_all(sqs_client: SQSClient, messages: List[dict]) -> None:
    """Publish after commit; a failed notification must not undo the business action."""
    for message in messages:
        try:
            await sqs_client.publish_message(message_body=message)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"failed to publish notification {message.get('payload', {}).get('event')}: {exc}")


def _offer_repo(db: Session) -> LoadOfferRepository:
    return LoadOfferRepository(db=db, organization_id=None, tenant_enabled=False)


# ---------------------------------------------------------------------------
# CS
# ---------------------------------------------------------------------------

@cs_router.post("/ship/{ship_id}/auto-offer", response_model=GenericCUDResponse[AutoOfferResult])
async def auto_offer_ship(
    ship_id: int,
    payload: Optional[AutoOfferRequest] = None,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    """Rank transporters and push each truck load of the ship to the top N with a deadline."""
    payload = payload or AutoOfferRequest()
    summary, messages = auto_offer_for_ship(
        db,
        ship_id,
        top_n=payload.top_n,
        ttl_minutes=payload.ttl_minutes,
        created_by_user_id=int(current_user.get("sub")),
    )
    await _publish_all(sqs_client, messages)
    return GenericCUDResponse(
        status=True,
        success_message=f"{summary['offers_created']} offers sent for ship {ship_id}",
        result=AutoOfferResult.model_validate(summary),
    )


@cs_router.get("/ship/{ship_id}/load-offers", response_model=ShipLoadOffersResponse)
def list_ship_load_offers(ship_id: int, db: Session = Depends(get_db)):
    offers = _offer_repo(db).list_for_ship(ship_id)
    return ShipLoadOffersResponse(
        ship_id=ship_id,
        all_containers_covered=all_containers_covered(db, ship_id),
        items=[LoadOfferCSResponse.from_offer(o) for o in offers],
    )


@cs_router.post("/ship/{ship_id}/load-offers/cancel", response_model=GenericCUDResponse)
def cancel_ship_load_offers(ship_id: int, db: Session = Depends(get_db)):
    ids = cancel_open_offers_for_ship(db, ship_id)
    return GenericCUDResponse(status=True, success_message=f"{len(ids)} open offers cancelled", result=None)


@cs_router.post("/load-offers/{offer_id}/cancel", response_model=GenericCUDResponse)
def cancel_load_offer(offer_id: int, db: Session = Depends(get_db)):
    cancel_offer_by_cs(db, offer_id)
    return GenericCUDResponse(status=True, success_message=f"Offer {offer_id} cancelled", result=None)


# ---------------------------------------------------------------------------
# Transporter: offers
# ---------------------------------------------------------------------------

@transporter_router.get("/offers", response_model=LoadOfferPaginatedResponse)
def list_my_offers(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    status_filter: Optional[List[LoadOfferStatusEnum]] = Query(None, alias="status"),
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_db),
):
    items, total, page, per_page, pages = _offer_repo(db).paginated_for_transporter(
        transporter_id=organization_id, statuses=status_filter, page=page, per_page=per_page
    )
    return LoadOfferPaginatedResponse(
        status=True,
        message="Offers fetched successfully",
        items=[LoadOfferResponse.from_offer(o) for o in items],
        total=total,
        page=page,
        pages=pages,
        per_page=per_page,
    )


@transporter_router.get("/offers/{offer_id}", response_model=LoadOfferResponse)
def get_my_offer(
    offer_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_db),
):
    try:
        offer = _offer_repo(db).get_with_containers(offer_id)
    except Exception:
        offer = None
    if offer is None or offer.transporter_id != organization_id:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Offer not found", code="OFFER_NOT_FOUND")
    return LoadOfferResponse.from_offer(offer)


@transporter_router.post("/offers/{offer_id}/accept", response_model=GenericCUDResponse[AcceptOfferResult])
def accept_my_offer(
    offer_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_db),
):
    result = accept_offer(db, offer_id, organization_id)
    return GenericCUDResponse(
        status=True,
        success_message="Offer accepted. The load is yours once the shipper accepts the price.",
        result=AcceptOfferResult.model_validate(result),
    )


@transporter_router.post("/offers/{offer_id}/decline", response_model=GenericCUDResponse)
async def decline_my_offer(
    offer_id: int,
    payload: Optional[DeclineOfferRequest] = None,
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    messages = decline_offer(db, offer_id, organization_id, reason=payload.reason if payload else None)
    await _publish_all(sqs_client, messages)
    return GenericCUDResponse(status=True, success_message="Offer declined", result=None)


# ---------------------------------------------------------------------------
# Transporter: backhaul
# ---------------------------------------------------------------------------

@transporter_router.get("/backhaul", response_model=BackhaulResponse)
def get_backhaul_loads(
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_db),
):
    """Open loads starting where your trucks are finishing (or just finished) a delivery."""
    return find_backhaul_loads(db, organization_id)
