"""
Ratings aggregation and the organization "verified" badge.

    average_rating_by_org(db, org_ids) -> {org_id: {"average": float, "count": int}}
    get_verification(db, org_id)       -> {"verified": bool, "required": [...], "missing": [...], ...}
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from src.domain.enums.document import DocumentEntityType, DocumentStatusEnum, DocumentTypeEnum
from src.domain.enums.organization import OrganizationTypeEnum
from src.models.engagement import Rating
from src.models.models import Document, Organization

ALLOWED_TAGS = {
    # about a transporter
    "on_time", "late", "damage", "no_damage", "communication", "poor_communication",
    "professional_driver", "documents_complete", "good_condition_truck",
    # about a shipper
    "cargo_ready", "loading_delay", "clear_instructions", "fast_payment", "documents_ready",
}

REQUIRED_KYC_DOCUMENTS: Dict[OrganizationTypeEnum, List[DocumentTypeEnum]] = {
    OrganizationTypeEnum.SHIPPER: [
        DocumentTypeEnum.TRADE_LICENCE,
        DocumentTypeEnum.AUTHORISED_CONTACT_PERSON_COMPANY_ID,
    ],
    OrganizationTypeEnum.TRANSPORTER: [DocumentTypeEnum.TRADE_LICENCE],
}


def average_rating_by_org(db_session: Session, org_ids: Iterable[int]) -> Dict[int, Dict[str, Any]]:
    """Average stars received per organization. Orgs without ratings are absent from the result."""
    ids = list({int(i) for i in org_ids if i is not None})
    if not ids:
        return {}
    rows = db_session.execute(
        select(Rating.ratee_organization_id, func.avg(Rating.stars), func.count(Rating.id))
        .where(Rating.ratee_organization_id.in_(ids), Rating.deleted.is_(False))
        .group_by(Rating.ratee_organization_id)
    ).all()
    return {int(org_id): {"average": round(float(avg), 2), "count": int(cnt)} for org_id, avg, cnt in rows}


def rating_summary(db_session: Session, org_id: int) -> Dict[str, Any]:
    ratings = db_session.execute(
        select(Rating.stars, Rating.tags).where(Rating.ratee_organization_id == org_id, Rating.deleted.is_(False))
    ).all()
    count = len(ratings)
    stars = Counter(int(s) for s, _ in ratings)
    tags: Counter = Counter()
    for _, t in ratings:
        for tag in (t or []):
            tags[str(tag)] += 1
    return {
        "organization_id": org_id,
        "average": round(sum(k * v for k, v in stars.items()) / count, 2) if count else None,
        "count": count,
        "star_counts": {str(k): stars.get(k, 0) for k in range(1, 6)},
        "tag_counts": dict(tags.most_common()),
    }


def get_verification(db_session: Session, org_id: int, now: Optional[datetime] = None) -> Dict[str, Any]:
    """
    Verified = every required KYC document for the org type has an APPROVED, non-deleted,
    non-expired document. Shipper: trade licence + authorised contact person ID; transporter: trade licence.
    """
    now = now or datetime.now(timezone.utc)
    org = db_session.get(Organization, org_id)
    if org is None or org.deleted:
        return {"verified": False, "organization_type": None, "required": [], "missing": [], "expires_at": None}

    required = REQUIRED_KYC_DOCUMENTS.get(org.type, [])
    if not required:
        return {"verified": False, "organization_type": org.type.value, "required": [], "missing": [], "expires_at": None}

    docs = db_session.scalars(
        select(Document).where(
            Document.organization_id == org_id,
            Document.entity_type == DocumentEntityType.ORGANIZATION,
            Document.document_type.in_(required),
            Document.status == DocumentStatusEnum.APPROVED,
            Document.deleted.is_(False),
            or_(Document.expired_at.is_(None), Document.expired_at > now),
        )
    ).all()
    valid_types = {d.document_type for d in docs}
    missing = [t.value for t in required if t not in valid_types]
    # Earliest expiry among the best (latest-expiring) document of each required type
    best: Dict[DocumentTypeEnum, Optional[datetime]] = {}
    for d in docs:
        cur = best.get(d.document_type, "unset")
        if cur == "unset" or (cur is not None and (d.expired_at is None or d.expired_at > cur)):
            best[d.document_type] = d.expired_at
    expiries = [e for e in best.values() if e is not None]
    return {
        "verified": not missing,
        "organization_type": org.type.value,
        "required": [t.value for t in required],
        "missing": missing,
        "expires_at": min(expiries) if (expiries and not missing) else None,
    }
