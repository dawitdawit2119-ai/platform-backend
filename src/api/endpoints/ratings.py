"""
Two-way ratings (shipper <-> transporter per delivered ship item) and the verified badge.

Suggested mount: api_router.include_router(ratings.router, prefix="/ratings", tags=["Ratings"])
"""
from __future__ import annotations

import math
from typing import List, Optional

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.api.schemas.engagement import (
    OrganizationRatingSummary,
    PendingRatingItem,
    RatingCreate,
    RatingPaginatedResponse,
    RatingResponse,
    VerificationResponse,
)
from src.api.schemas.generic import GenericCUDResponse
from src.core.db.session import get_db
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import get_current_user, shipper_or_transporter
from src.domain.enums.engagement import RaterRoleEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.user import UserTypeEnum
from src.models.engagement import Rating
from src.models.models import Organization, Ship, ShipItem
from src.services.ratings import get_verification, rating_summary

router = APIRouter()


def _org_id(user: dict) -> int:
    org_id = user.get("organization_id")
    if org_id is None:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "Organization ID not found in token.",
                                  code="ORGANIZATION_MISSING")
    return int(org_id)


def _pages(total: int, per_page: int) -> int:
    return max(1, math.ceil(total / per_page))


def _to_response(r: Rating) -> RatingResponse:
    return RatingResponse.model_validate(r)


@router.post("", response_model=GenericCUDResponse[RatingResponse], status_code=status.HTTP_201_CREATED)
def create_rating(payload: RatingCreate, user: dict = Depends(shipper_or_transporter), db: Session = Depends(get_db)):
    """
    Shipper rates the transporter of one of its delivered ship items; the transporter rates the
    shipper of an item it delivered. One rating per (ship item, rater organization).
    """
    org_id = _org_id(user)
    role = user.get("role")
    item = db.get(ShipItem, payload.ship_item_id)
    ship = db.get(Ship, item.ship_id) if item is not None else None
    if item is None or item.deleted or ship is None or ship.deleted:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Ship item not found", code="SHIP_ITEM_NOT_FOUND")

    if role == UserTypeEnum.SHIPPER.value:
        if ship.shipper_id != org_id:
            raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Ship item not found", code="SHIP_ITEM_NOT_FOUND")
        rater_role, ratee_org_id = RaterRoleEnum.SHIPPER, item.transporter_id
    else:  # transporter
        if item.transporter_id != org_id:
            raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Ship item not found", code="SHIP_ITEM_NOT_FOUND")
        rater_role, ratee_org_id = RaterRoleEnum.TRANSPORTER, ship.shipper_id

    if item.status != ShipItemStatusEnum.DELIVERED:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "Ratings are allowed only after delivery.",
                                  code="SHIP_ITEM_NOT_DELIVERED")
    if ratee_org_id == org_id:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "You cannot rate your own organization.",
                                  code="SELF_RATING")

    existing = db.scalars(select(Rating.id).where(
        Rating.ship_item_id == item.id, Rating.rater_organization_id == org_id, Rating.deleted.is_(False),
    )).first()
    if existing is not None:
        raise CustomHTTPException(status.HTTP_409_CONFLICT, "You already rated this ship item.",
                                  code="RATING_ALREADY_EXISTS")

    db.info["current_user_id"] = int(user["sub"])
    db.info["organization_id"] = org_id
    rating = Rating(
        ship_id=ship.id,
        ship_item_id=item.id,
        rater_organization_id=org_id,
        ratee_organization_id=ratee_org_id,
        rater_user_id=int(user["sub"]),
        rater_role=rater_role,
        stars=payload.stars,
        tags=payload.tags,
        comment=payload.comment,
    )
    db.add(rating)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise CustomHTTPException(status.HTTP_409_CONFLICT, "You already rated this ship item.",
                                  code="RATING_ALREADY_EXISTS")
    db.refresh(rating)
    return GenericCUDResponse(status=True, success_message="Rating saved", result=_to_response(rating))


def _list(db: Session, column, org_id: int, page: int, per_page: int, message: str) -> RatingPaginatedResponse:
    stmt = select(Rating).where(column == org_id, Rating.deleted.is_(False))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Rating.id.desc()).offset((page - 1) * per_page).limit(per_page)).all()
    return RatingPaginatedResponse(status=True, message=message, items=[_to_response(r) for r in rows],
                                   total=total, page=page, per_page=per_page, pages=_pages(total, per_page))


@router.get("/received", response_model=RatingPaginatedResponse)
def list_ratings_received(page: int = Query(1, ge=1), per_page: int = Query(20, ge=1, le=100),
                          user: dict = Depends(shipper_or_transporter), db: Session = Depends(get_db)):
    return _list(db, Rating.ratee_organization_id, _org_id(user), page, per_page, "Ratings received")


@router.get("/given", response_model=RatingPaginatedResponse)
def list_ratings_given(page: int = Query(1, ge=1), per_page: int = Query(20, ge=1, le=100),
                       user: dict = Depends(shipper_or_transporter), db: Session = Depends(get_db)):
    return _list(db, Rating.rater_organization_id, _org_id(user), page, per_page, "Ratings given")


@router.get("/pending", response_model=GenericCUDResponse[List[PendingRatingItem]])
def list_pending_ratings(user: dict = Depends(shipper_or_transporter), db: Session = Depends(get_db)):
    """Delivered ship items of my organization that I have not rated yet (latest 100)."""
    org_id = _org_id(user)
    is_shipper = user.get("role") == UserTypeEnum.SHIPPER.value
    rated = select(Rating.ship_item_id).where(Rating.rater_organization_id == org_id, Rating.deleted.is_(False))
    stmt = (
        select(ShipItem, Ship)
        .join(Ship, Ship.id == ShipItem.ship_id)
        .where(
            ShipItem.deleted.is_(False), Ship.deleted.is_(False),
            ShipItem.status == ShipItemStatusEnum.DELIVERED,
            (Ship.shipper_id == org_id) if is_shipper else (ShipItem.transporter_id == org_id),
            ShipItem.id.notin_(rated),
        )
        .order_by(ShipItem.id.desc())
        .limit(100)
    )
    rows = db.execute(stmt).all()
    ratee_ids = {(i.transporter_id if is_shipper else s.shipper_id) for i, s in rows}
    names = dict(db.execute(select(Organization.id, Organization.name).where(Organization.id.in_(ratee_ids))).all()) \
        if ratee_ids else {}
    result = []
    for item, ship in rows:
        ratee = item.transporter_id if is_shipper else ship.shipper_id
        result.append(PendingRatingItem(ship_id=ship.id, ship_item_id=item.id, tracking_number=ship.tracking_number,
                                        ratee_organization_id=ratee, ratee_name=names.get(ratee)))
    return GenericCUDResponse(status=True, success_message="Pending ratings", result=result)


@router.get("/organizations/{organization_id}/summary", response_model=GenericCUDResponse[OrganizationRatingSummary])
def organization_rating_summary(organization_id: int, user: dict = Depends(get_current_user),
                                db: Session = Depends(get_db)):
    """Aggregates only (no comments, no rater identities) + verified badge. Any logged-in user."""
    org = db.get(Organization, organization_id)
    if org is None or org.deleted:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Organization not found", code="ORGANIZATION_NOT_FOUND")
    summary = rating_summary(db, organization_id)
    verification = get_verification(db, organization_id)
    return GenericCUDResponse(
        status=True,
        success_message="Rating summary",
        result=OrganizationRatingSummary(
            **summary,
            name=org.name,
            organization_type=org.type.value if org.type else None,
            verification=VerificationResponse(**verification),
        ),
    )
