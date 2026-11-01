"""
Self-registration with KYC review.

Lifecycle (organization_onboarding.status):

    sign-up ──> email_unverified ──verify-email──> documents_required ──submit──> submitted
                                                         ^                          │
                                                         │      CS: approve ────────┼──> approved
                          changes_requested / rejected <─┴── CS: request-changes / reject
                          (applicant fixes documents and submits again)

Organizations without an onboarding row were created by CS and count as approved.

Functions here only add / flush; the caller commits (and sends emails / notifications after the commit).
Tokens (email verification, team invitations) are random 256-bit strings; only an HMAC-SHA256 of
the token, keyed with a server-side pepper, is stored.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import re
import secrets
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from fastapi import status
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from src.core.exceptions import CustomHTTPException
from src.core.settings.onboarding_settings import onboarding_settings
from src.domain.enums.document import DocumentEntityType, DocumentStatusEnum, DocumentTypeEnum
from src.domain.enums.onboarding import (
    OnboardingStatusEnum,
    OnboardingTokenPurposeEnum,
    RequiredDocumentStateEnum,
)
from src.domain.enums.organization import OrganizationTypeEnum
from src.domain.enums.user import UserStatusEnum, UserTypeEnum
from src.models.models import Document, Organization, ShipperUser, TransporterUser, User
from src.models.onboarding import OnboardingToken, OrganizationOnboarding
from src.services.notifications import build_notification_message
from src.services.ratings import REQUIRED_KYC_DOCUMENTS, get_verification

# ---------------------------------------------------------------- constants

# auth_attempt.action values used for throttling
ACTION_SIGNUP = "onboarding_signup"
ACTION_RESEND = "onboarding_resend_verification"
ACTION_VERIFY = "onboarding_verify_email"
ACTION_INVITE_ACCEPT = "onboarding_invite_accept"

# Notification events (send_notification job; need Amharic + English templates)
EVENT_ONBOARDING_APPROVED = "onboarding_approved"
EVENT_ONBOARDING_REJECTED = "onboarding_rejected"
EVENT_ONBOARDING_CHANGES_REQUESTED = "onboarding_changes_requested"
NOTIFICATION_CHANNELS = ["sms", "telegram"]  # email is sent directly with the onboarding_* templates

SELF_SIGNUP_ORG_TYPES = (OrganizationTypeEnum.SHIPPER, OrganizationTypeEnum.TRANSPORTER)
SUBMITTABLE_STATES = {
    OnboardingStatusEnum.DOCUMENTS_REQUIRED,
    OnboardingStatusEnum.CHANGES_REQUESTED,
    OnboardingStatusEnum.REJECTED,
}
REVIEWABLE_STATES = {
    OnboardingStatusEnum.SUBMITTED,
    OnboardingStatusEnum.DOCUMENTS_REQUIRED,
    OnboardingStatusEnum.CHANGES_REQUESTED,
    OnboardingStatusEnum.REJECTED,
}

INVALID_TOKEN_MESSAGE = "Invalid or expired link"


def _now() -> datetime:
    return datetime.now(UTC)


def display_name(user: Optional[User]) -> str:
    if user is None:
        return ""
    return " ".join(p for p in (user.first_name, user.last_name) if p) or user.username


# ---------------------------------------------------------------- tokens

def hash_token(purpose: OnboardingTokenPurposeEnum, raw_token: str) -> str:
    message = f"{purpose.value}:{raw_token.strip()}".encode()
    return hmac.new(onboarding_settings.effective_token_pepper.encode(), message, hashlib.sha256).hexdigest()


def revoke_active_tokens(db: Session, *, purpose: OnboardingTokenPurposeEnum, organization_id: int, email: Optional[str] = None) -> None:
    stmt = update(OnboardingToken).where(
        OnboardingToken.purpose == purpose,
        OnboardingToken.organization_id == organization_id,
        OnboardingToken.used_at.is_(None),
        OnboardingToken.revoked_at.is_(None),
    )
    if email is not None:
        stmt = stmt.where(func.lower(OnboardingToken.email) == email.lower())
    db.execute(stmt.values(revoked_at=_now()).execution_options(synchronize_session=False))


def issue_token(
    db: Session,
    *,
    purpose: OnboardingTokenPurposeEnum,
    organization_id: int,
    email: str,
    ttl: timedelta,
    user_id: Optional[int] = None,
    invited_by_user_id: Optional[int] = None,
    first_name: Optional[str] = None,
    last_name: Optional[str] = None,
) -> Tuple[str, OnboardingToken]:
    """Revoke earlier unused tokens for the same purpose/org/email and create a new one. Returns (raw, row)."""
    revoke_active_tokens(db, purpose=purpose, organization_id=organization_id, email=email)
    raw = secrets.token_urlsafe(32)
    row = OnboardingToken(
        purpose=purpose,
        code_hash=hash_token(purpose, raw),
        organization_id=organization_id,
        user_id=user_id,
        email=email.lower(),
        invited_by_user_id=invited_by_user_id,
        first_name=first_name,
        last_name=last_name,
        expires_at=_now() + ttl,
    )
    db.add(row)
    db.flush()
    return raw, row


def find_active_token(
    db: Session, purpose: OnboardingTokenPurposeEnum, raw_token: str, *, for_update: bool = False
) -> Optional[OnboardingToken]:
    if not raw_token:
        return None
    stmt = select(OnboardingToken).where(
        OnboardingToken.code_hash == hash_token(purpose, raw_token),
        OnboardingToken.purpose == purpose,
        OnboardingToken.deleted.is_(False),
    )
    if for_update:
        stmt = stmt.with_for_update()
    row = db.scalars(stmt).first()
    if row is None or row.used_at is not None or row.revoked_at is not None or row.expires_at <= _now():
        return None
    return row


# ---------------------------------------------------------------- lookups

def get_onboarding(db: Session, organization_id: int, *, for_update: bool = False) -> Optional[OrganizationOnboarding]:
    stmt = select(OrganizationOnboarding).where(
        OrganizationOnboarding.organization_id == organization_id,
        OrganizationOnboarding.deleted.is_(False),
    )
    if for_update:
        stmt = stmt.with_for_update()
    return db.scalars(stmt).first()


def get_onboarding_status(db: Session, organization_id: Optional[int]) -> Optional[OnboardingStatusEnum]:
    """None = organization has no onboarding row (created by CS) -> treat as approved."""
    if organization_id is None:
        return None
    return db.scalar(
        select(OrganizationOnboarding.status).where(
            OrganizationOnboarding.organization_id == organization_id,
            OrganizationOnboarding.deleted.is_(False),
        )
    )


def is_organization_approved(db: Session, organization_id: Optional[int]) -> bool:
    st = get_onboarding_status(db, organization_id)
    return st is None or st == OnboardingStatusEnum.APPROVED


def find_user_by_email(db: Session, email: str) -> Optional[User]:
    return db.scalars(select(User).where(func.lower(User.email) == email.strip().lower())).first()


def _not_found() -> CustomHTTPException:
    return CustomHTTPException(status.HTTP_404_NOT_FOUND, "Onboarding application not found", code="ONBOARDING_NOT_FOUND")


def _bad_state(current: OnboardingStatusEnum, action: str) -> CustomHTTPException:
    return CustomHTTPException(
        status.HTTP_409_CONFLICT,
        f"Cannot {action} while the application is '{current.value}'",
        code="INVALID_ONBOARDING_STATE",
    )


# ---------------------------------------------------------------- required documents

def required_document_types(org_type: OrganizationTypeEnum) -> List[DocumentTypeEnum]:
    return list(REQUIRED_KYC_DOCUMENTS.get(org_type, []))


def required_document_states(db: Session, organization: Organization, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    now = now or _now()
    required = required_document_types(organization.type)
    if not required:
        return []
    docs = db.scalars(
        select(Document)
        .where(
            Document.organization_id == organization.id,
            Document.entity_type == DocumentEntityType.ORGANIZATION,
            Document.document_type.in_(required),
            Document.deleted.is_(False),
        )
        .order_by(Document.created_at.desc(), Document.id.desc())
    ).all()

    result: List[Dict[str, Any]] = []
    for doc_type in required:
        of_type = [d for d in docs if d.document_type == doc_type]
        valid = next(
            (d for d in of_type if d.status == DocumentStatusEnum.APPROVED and (d.expired_at is None or d.expired_at > now)),
            None,
        )
        pending = next((d for d in of_type if d.status == DocumentStatusEnum.PENDING), None)
        expired = next((d for d in of_type if d.status == DocumentStatusEnum.APPROVED), None)
        latest = of_type[0] if of_type else None
        if valid:
            state, doc = RequiredDocumentStateEnum.APPROVED, valid
        elif pending:
            state, doc = RequiredDocumentStateEnum.PENDING, pending
        elif expired:
            state, doc = RequiredDocumentStateEnum.EXPIRED, expired
        elif latest is not None:
            state, doc = RequiredDocumentStateEnum.REJECTED, latest
        else:
            state, doc = RequiredDocumentStateEnum.MISSING, None
        result.append({
            "document_type": doc_type,
            "state": state,
            "document_id": doc.id if doc else None,
            "uploaded_at": doc.created_at if doc else None,
            "expired_at": doc.expired_at if doc else None,
            "rejection_reason": doc.rejection_reason if (doc and state == RequiredDocumentStateEnum.REJECTED) else None,
        })
    return result


def all_required_uploaded(states: Sequence[Dict[str, Any]]) -> bool:
    return bool(states) and all(
        s["state"] in (RequiredDocumentStateEnum.APPROVED, RequiredDocumentStateEnum.PENDING) for s in states
    )


def all_required_approved(db: Session, organization_id: int) -> Tuple[bool, List[str]]:
    v = get_verification(db, organization_id)
    return bool(v.get("verified")), list(v.get("missing") or [])


# ---------------------------------------------------------------- sign-up

@dataclass
class EmailOutcome:
    """What the endpoint should email after the commit. kind: created | resent | exists | none."""
    kind: str
    email: str = ""
    contact_name: str = ""
    organization_name: str = ""
    token: Optional[str] = None


_USERNAME_CLEAN = re.compile(r"[^a-z0-9]")


def generate_username(db: Session, email: str) -> str:
    """Username matching USERNAME_REGEX (^[a-z][a-z0-9._]{2,29}$); users sign in with their email anyway."""
    local = _USERNAME_CLEAN.sub("", email.split("@", 1)[0].lower())[:20]
    if not local or not local[0].isalpha():
        local = ("u" + local)[:20]
    for _ in range(5):
        candidate = f"{local}_{secrets.token_hex(3)}"
        if not db.scalar(select(User.id).where(User.username == candidate)):
            return candidate
    return f"u_{secrets.token_hex(10)}"


def add_user_profile(db: Session, user: User) -> None:
    if user.user_type == UserTypeEnum.SHIPPER:
        db.add(ShipperUser(user_id=user.id))
    elif user.user_type == UserTypeEnum.TRANSPORTER:
        db.add(TransporterUser(user_id=user.id))


def _issue_verification(db: Session, onboarding: OrganizationOnboarding, user: User) -> str:
    raw, _ = issue_token(
        db,
        purpose=OnboardingTokenPurposeEnum.EMAIL_VERIFICATION,
        organization_id=onboarding.organization_id,
        email=user.email,
        user_id=user.id,
        ttl=timedelta(hours=onboarding_settings.email_verification_ttl_hours),
    )
    return raw


def _pending_verification_for(db: Session, user: Optional[User]) -> Optional[Tuple[OrganizationOnboarding, Organization]]:
    if user is None or user.deleted or not user.organization_id:
        return None
    ob = get_onboarding(db, user.organization_id)
    if ob is None or ob.status != OnboardingStatusEnum.EMAIL_UNVERIFIED or ob.owner_user_id != user.id:
        return None
    org = db.get(Organization, user.organization_id)
    if org is None or org.deleted:
        return None
    return ob, org


def signup(db: Session, req, password_hash: str, ip: Optional[str]) -> EmailOutcome:
    """
    Create organization + onboarding row + owner user + profile + verification token (flush only).
    If the email already belongs to a user nothing is created: an unverified owner gets a fresh
    verification link, anyone else gets an "account already exists" email.
    """
    email = req.contact_email.lower()
    existing = find_user_by_email(db, email)
    if existing is not None:
        pending = _pending_verification_for(db, existing)
        if pending is not None:
            ob, org = pending
            return EmailOutcome("resent", existing.email, display_name(existing), org.name or "", _issue_verification(db, ob, existing))
        if existing.deleted:
            return EmailOutcome("none")
        return EmailOutcome("exists", existing.email, display_name(existing))

    org_type: OrganizationTypeEnum = req.organization_type.to_org_type()
    if org_type not in SELF_SIGNUP_ORG_TYPES:  # schema already restricts this; defence in depth
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "Unsupported organization type", code="INVALID_ORGANIZATION_TYPE")

    org = Organization(type=org_type, name=req.company_name, email=req.company_email, phone=req.company_phone)
    db.add(org)
    db.flush()

    user = User(
        user_type=UserTypeEnum(org_type.value),
        username=generate_username(db, email),
        password=password_hash,
        email=email,
        phone=req.contact_phone,
        first_name=req.contact_first_name,
        last_name=req.contact_last_name,
        status=UserStatusEnum.ACTIVE,
        organization_id=org.id,
    )
    db.add(user)
    db.flush()
    add_user_profile(db, user)

    ob = OrganizationOnboarding(
        organization_id=org.id,
        owner_user_id=user.id,
        status=OnboardingStatusEnum.EMAIL_UNVERIFIED,
        tin=req.tin,
        trade_licence_number=req.trade_licence_number,
        signup_ip=ip,
        submission_count=0,
    )
    db.add(ob)
    db.flush()
    return EmailOutcome("created", email, display_name(user), org.name or "", _issue_verification(db, ob, user))


def resend_verification(db: Session, email: str) -> EmailOutcome:
    user = find_user_by_email(db, email)
    pending = _pending_verification_for(db, user)
    if pending is None:
        return EmailOutcome("none")
    ob, org = pending
    return EmailOutcome("resent", user.email, display_name(user), org.name or "", _issue_verification(db, ob, user))


def verify_email(db: Session, raw_token: str) -> Optional[OrganizationOnboarding]:
    """Consume the token and move email_unverified -> documents_required. None if the token is invalid."""
    tok = find_active_token(db, OnboardingTokenPurposeEnum.EMAIL_VERIFICATION, raw_token, for_update=True)
    if tok is None:
        return None
    now = _now()
    tok.used_at = now
    ob = get_onboarding(db, tok.organization_id, for_update=True)
    if ob is None:
        return None
    if ob.status == OnboardingStatusEnum.EMAIL_UNVERIFIED:
        ob.status = OnboardingStatusEnum.DOCUMENTS_REQUIRED
        ob.email_verified_at = now
    revoke_active_tokens(db, purpose=OnboardingTokenPurposeEnum.EMAIL_VERIFICATION, organization_id=ob.organization_id)
    db.flush()
    return ob


# ---------------------------------------------------------------- applicant

def get_applicant_view(db: Session, organization_id: int, user_id: int) -> Dict[str, Any]:
    org = db.get(Organization, organization_id)
    if org is None or org.deleted:
        raise _not_found()
    ob = get_onboarding(db, organization_id)
    states = required_document_states(db, org)
    if ob is None:
        # CS-created organization: already approved
        return {
            "organization": org,
            "status": OnboardingStatusEnum.APPROVED,
            "is_owner": False,
            "required_documents": states,
            "can_submit": False,
        }
    return {
        "organization": org,
        "status": ob.status,
        "is_owner": ob.owner_user_id == user_id,
        "tin": ob.tin,
        "trade_licence_number": ob.trade_licence_number,
        "required_documents": states,
        "can_submit": ob.status in SUBMITTABLE_STATES and all_required_uploaded(states),
        "review_reason": ob.review_reason
        if ob.status in (OnboardingStatusEnum.REJECTED, OnboardingStatusEnum.CHANGES_REQUESTED)
        else None,
        "email_verified_at": ob.email_verified_at,
        "submitted_at": ob.submitted_at,
        "approved_at": ob.approved_at,
    }


def submit(db: Session, organization_id: int) -> OrganizationOnboarding:
    ob = get_onboarding(db, organization_id, for_update=True)
    if ob is None:
        raise CustomHTTPException(status.HTTP_409_CONFLICT, "Your organization is already approved", code="ALREADY_APPROVED")
    if ob.status == OnboardingStatusEnum.EMAIL_UNVERIFIED:
        raise CustomHTTPException(status.HTTP_403_FORBIDDEN, "Please verify your email address first", code="EMAIL_NOT_VERIFIED")
    if ob.status == OnboardingStatusEnum.APPROVED:
        raise CustomHTTPException(status.HTTP_409_CONFLICT, "Your organization is already approved", code="ALREADY_APPROVED")
    if ob.status == OnboardingStatusEnum.SUBMITTED:
        raise CustomHTTPException(status.HTTP_409_CONFLICT, "Your application is already under review", code="ALREADY_SUBMITTED")
    if ob.status not in SUBMITTABLE_STATES:
        raise _bad_state(ob.status, "submit")

    org = db.get(Organization, organization_id)
    states = required_document_states(db, org)
    if not all_required_uploaded(states):
        missing = [s["document_type"].value for s in states if s["state"] not in (
            RequiredDocumentStateEnum.APPROVED, RequiredDocumentStateEnum.PENDING)]
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Upload every required document before submitting. Missing or rejected: " + ", ".join(missing),
            code="REQUIRED_DOCUMENTS_MISSING",
        )
    ob.status = OnboardingStatusEnum.SUBMITTED
    ob.submitted_at = _now()
    ob.submission_count = (ob.submission_count or 0) + 1
    db.flush()
    return ob


# ---------------------------------------------------------------- CS review

def _day_start(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=UTC)


def list_queue(
    db: Session,
    *,
    status_filter: Optional[OnboardingStatusEnum],
    org_type: Optional[OrganizationTypeEnum],
    date_from: Optional[date],
    date_to: Optional[date],
    search: Optional[str],
    page: int,
    per_page: int,
) -> Tuple[List[Dict[str, Any]], int, int]:
    waiting = func.coalesce(OrganizationOnboarding.submitted_at, OrganizationOnboarding.created_at)
    stmt = (
        select(OrganizationOnboarding, Organization, User, waiting.label("waiting_since"))
        .join(Organization, Organization.id == OrganizationOnboarding.organization_id)
        .outerjoin(User, User.id == OrganizationOnboarding.owner_user_id)
        .where(OrganizationOnboarding.deleted.is_(False), Organization.deleted.is_(False))
    )
    if status_filter is not None:
        stmt = stmt.where(OrganizationOnboarding.status == status_filter)
    if org_type is not None:
        stmt = stmt.where(Organization.type == org_type)
    if date_from is not None:
        stmt = stmt.where(waiting >= _day_start(date_from))
    if date_to is not None:
        stmt = stmt.where(waiting < _day_start(date_to) + timedelta(days=1))
    if search:
        like = f"%{search.strip().lower()}%"
        stmt = stmt.where(or_(
            func.lower(Organization.name).like(like),
            func.lower(User.email).like(like),
            OrganizationOnboarding.tin.like(like),
            func.lower(OrganizationOnboarding.trade_licence_number).like(like),
        ))

    total = int(db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    pages = max(1, math.ceil(total / per_page)) if total else 1
    rows = db.execute(
        stmt.order_by(waiting.asc(), OrganizationOnboarding.id.asc()).offset((page - 1) * per_page).limit(per_page)
    ).all()
    items = [
        {
            "organization_id": org.id,
            "organization_name": org.name,
            "organization_type": org.type,
            "status": ob.status,
            "tin": ob.tin,
            "trade_licence_number": ob.trade_licence_number,
            "owner_email": owner.email if owner else None,
            "owner_name": display_name(owner) if owner else None,
            "created_at": ob.created_at,
            "email_verified_at": ob.email_verified_at,
            "submitted_at": ob.submitted_at,
            "submission_count": ob.submission_count or 0,
            "waiting_since": waiting_since,
        }
        for ob, org, owner, waiting_since in rows
    ]
    return items, total, pages


def find_duplicates(db: Session, org: Organization, ob: OrganizationOnboarding, owner: Optional[User]) -> List[Dict[str, Any]]:
    """Other organizations / users sharing this applicant's TIN, trade licence, email or phone."""
    found: Dict[Tuple[str, str, int, str], Dict[str, Any]] = {}

    def add(field_name: str, value: str, other_org_id: Optional[int], matched_on: str) -> None:
        if other_org_id is None or other_org_id == org.id:
            return
        found.setdefault((field_name, value, other_org_id, matched_on), {
            "field": field_name, "value": value, "organization_id": other_org_id, "matched_on": matched_on,
        })

    if ob.tin:
        for oid in db.scalars(select(OrganizationOnboarding.organization_id).where(
            OrganizationOnboarding.tin == ob.tin, OrganizationOnboarding.organization_id != org.id,
            OrganizationOnboarding.deleted.is_(False),
        )):
            add("tin", ob.tin, oid, "organization")
    if ob.trade_licence_number:
        for oid in db.scalars(select(OrganizationOnboarding.organization_id).where(
            func.upper(OrganizationOnboarding.trade_licence_number) == ob.trade_licence_number.upper(),
            OrganizationOnboarding.organization_id != org.id,
            OrganizationOnboarding.deleted.is_(False),
        )):
            add("trade_licence_number", ob.trade_licence_number, oid, "organization")

    emails = {e.strip().lower() for e in (org.email, owner.email if owner else None) if e}
    phones = {p.strip() for p in (org.phone, owner.phone if owner else None) if p}
    if emails:
        for oid, em in db.execute(select(Organization.id, Organization.email).where(
            func.lower(Organization.email).in_(emails), Organization.id != org.id, Organization.deleted.is_(False),
        )):
            add("email", em.lower(), oid, "organization")
        for oid, em in db.execute(select(User.organization_id, User.email).where(
            func.lower(User.email).in_(emails), User.organization_id.is_not(None),
            User.organization_id != org.id, User.deleted.is_(False),
        )):
            add("email", em.lower(), oid, "user")
    if phones:
        for oid, ph in db.execute(select(Organization.id, Organization.phone).where(
            Organization.phone.in_(phones), Organization.id != org.id, Organization.deleted.is_(False),
        )):
            add("phone", ph, oid, "organization")
        for oid, ph in db.execute(select(User.organization_id, User.phone).where(
            User.phone.in_(phones), User.organization_id.is_not(None),
            User.organization_id != org.id, User.deleted.is_(False),
        )):
            add("phone", ph, oid, "user")

    if not found:
        return []
    org_ids = {k[2] for k in found}
    orgs = {o.id: o for o in db.scalars(select(Organization).where(Organization.id.in_(org_ids)))}
    statuses = dict(db.execute(select(OrganizationOnboarding.organization_id, OrganizationOnboarding.status).where(
        OrganizationOnboarding.organization_id.in_(org_ids), OrganizationOnboarding.deleted.is_(False),
    )).all())
    result = []
    for (_, _, oid, _), item in sorted(found.items()):
        other = orgs.get(oid)
        item["organization_name"] = other.name if other else None
        item["organization_type"] = other.type if other else None
        item["onboarding_status"] = statuses.get(oid)
        result.append(item)
    return result


def get_review_context(db: Session, organization_id: int) -> Dict[str, Any]:
    org = db.get(Organization, organization_id)
    ob = get_onboarding(db, organization_id)
    if org is None or org.deleted or ob is None:
        raise _not_found()
    owner = db.get(User, ob.owner_user_id) if ob.owner_user_id else None
    users = db.scalars(
        select(User).where(User.organization_id == organization_id, User.deleted.is_(False)).order_by(User.id)
    ).all()
    documents = db.scalars(
        select(Document)
        .where(
            Document.organization_id == organization_id,
            Document.entity_type == DocumentEntityType.ORGANIZATION,
            Document.deleted.is_(False),
        )
        .order_by(Document.created_at.desc())
    ).all()
    approved, _missing = all_required_approved(db, organization_id)
    return {
        "org": org,
        "ob": ob,
        "owner": owner,
        "users": users,
        "documents": documents,
        "required_documents": required_document_states(db, org),
        "all_required_approved": approved,
        "duplicates": find_duplicates(db, org, ob, owner),
    }


def _load_for_review(db: Session, organization_id: int) -> Tuple[OrganizationOnboarding, Organization]:
    ob = get_onboarding(db, organization_id, for_update=True)
    org = db.get(Organization, organization_id)
    if ob is None or org is None or org.deleted:
        raise _not_found()
    return ob, org


def approve(db: Session, organization_id: int, actor_user_id: int) -> Tuple[OrganizationOnboarding, Organization]:
    ob, org = _load_for_review(db, organization_id)
    if ob.status != OnboardingStatusEnum.SUBMITTED:
        raise _bad_state(ob.status, "approve")
    approved, missing = all_required_approved(db, organization_id)
    if not approved:
        raise CustomHTTPException(
            status.HTTP_409_CONFLICT,
            "Approve every required document first. Not approved: " + ", ".join(missing),
            code="REQUIRED_DOCUMENTS_NOT_APPROVED",
        )
    now = _now()
    ob.status = OnboardingStatusEnum.APPROVED
    ob.approved_at = now
    ob.approved_by_user_id = actor_user_id
    ob.reviewed_at = now
    ob.reviewed_by_user_id = actor_user_id
    ob.review_reason = None
    db.flush()
    return ob, org


def reject(db: Session, organization_id: int, actor_user_id: int, reason: str) -> Tuple[OrganizationOnboarding, Organization]:
    ob, org = _load_for_review(db, organization_id)
    if ob.status not in REVIEWABLE_STATES:
        raise _bad_state(ob.status, "reject")
    now = _now()
    ob.status = OnboardingStatusEnum.REJECTED
    ob.reviewed_at = now
    ob.reviewed_by_user_id = actor_user_id
    ob.review_reason = reason
    db.flush()
    return ob, org


def request_changes(
    db: Session,
    organization_id: int,
    actor_user_id: int,
    reason: str,
    document_rejections: Sequence[Any] = (),
) -> Tuple[OrganizationOnboarding, Organization, List[Dict[str, str]]]:
    ob, org = _load_for_review(db, organization_id)
    if ob.status not in REVIEWABLE_STATES:
        raise _bad_state(ob.status, "request changes")

    rejected_docs: List[Dict[str, str]] = []
    for item in document_rejections:
        doc = db.scalars(select(Document).where(
            Document.id == item.document_id,
            Document.organization_id == organization_id,
            Document.entity_type == DocumentEntityType.ORGANIZATION,
            Document.deleted.is_(False),
        )).first()
        if doc is None:
            raise CustomHTTPException(
                status.HTTP_404_NOT_FOUND,
                f"Document {item.document_id} not found for this organization",
                code="DOCUMENT_NOT_FOUND",
            )
        doc.status = DocumentStatusEnum.IN_ACTIVE
        doc.rejection_reason = item.reason
        # Mirror the rejection on the document verification record (if any)
        from src.services.verification import service as verification_service

        verification_service.sync_from_subject_decision(
            db, verification_service.ST.ORG_DOCUMENT, doc.id, DocumentStatusEnum.IN_ACTIVE, actor_user_id, item.reason)
        rejected_docs.append({"document_type": doc.document_type.value, "reason": item.reason})

    now = _now()
    ob.status = OnboardingStatusEnum.CHANGES_REQUESTED
    ob.reviewed_at = now
    ob.reviewed_by_user_id = actor_user_id
    ob.review_reason = reason
    db.flush()
    return ob, org, rejected_docs


def review_notification(
    event: str,
    ob: OrganizationOnboarding,
    org: Organization,
    owner: Optional[User],
    reason: Optional[str] = None,
    document_rejections: Optional[List[Dict[str, str]]] = None,
) -> Optional[Dict[str, Any]]:
    """SQS body for the send_notification job (SMS/Telegram to the owner, else the organization contact)."""
    recipients = [{"user_id": owner.id}] if owner else [{"organization_id": org.id}]
    context = {
        "organization_id": org.id,
        "organization_name": org.name or "",
        "organization_type": org.type.value,
        "contact_name": display_name(owner) if owner else (org.name or ""),
        "status": ob.status.value,
        "reason": reason or "",
        "login_url": onboarding_settings.login_url(),
    }
    if event == EVENT_ONBOARDING_CHANGES_REQUESTED:
        context["document_rejections"] = document_rejections or []
    return build_notification_message(event, recipients, context, NOTIFICATION_CHANNELS)


# ---------------------------------------------------------------- team invitations

@dataclass
class InviteOutcome:
    created: bool
    token: Optional[str] = None
    row: Optional[OnboardingToken] = None
    organization: Optional[Organization] = None
    inviter: Optional[User] = None
    extra: Dict[str, Any] = field(default_factory=dict)


def _require_owner_of_approved_org(db: Session, organization_id: int, actor_user_id: int) -> Tuple[OrganizationOnboarding, Organization]:
    ob = get_onboarding(db, organization_id)
    org = db.get(Organization, organization_id)
    if org is None or org.deleted:
        raise _not_found()
    if ob is None or ob.owner_user_id != actor_user_id:
        raise CustomHTTPException(
            status.HTTP_403_FORBIDDEN, "Only the organization owner can manage team invitations", code="NOT_ORGANIZATION_OWNER"
        )
    if ob.status != OnboardingStatusEnum.APPROVED:
        raise CustomHTTPException(
            status.HTTP_403_FORBIDDEN,
            "Your organization must be approved before inviting teammates",
            code="ORGANIZATION_PENDING_APPROVAL",
        )
    return ob, org


def _active_invites_stmt(organization_id: int):
    return select(OnboardingToken).where(
        OnboardingToken.organization_id == organization_id,
        OnboardingToken.purpose == OnboardingTokenPurposeEnum.TEAM_INVITE,
        OnboardingToken.used_at.is_(None),
        OnboardingToken.revoked_at.is_(None),
        OnboardingToken.deleted.is_(False),
        OnboardingToken.expires_at > _now(),
    )


def invite(db: Session, organization_id: int, actor_user_id: int, req) -> InviteOutcome:
    _ob, org = _require_owner_of_approved_org(db, organization_id, actor_user_id)

    sent_today = int(db.scalar(select(func.count(OnboardingToken.id)).where(
        OnboardingToken.organization_id == organization_id,
        OnboardingToken.purpose == OnboardingTokenPurposeEnum.TEAM_INVITE,
        OnboardingToken.created_at >= _now() - timedelta(days=1),
    )) or 0)
    if sent_today >= onboarding_settings.invite_max_per_org_per_day:
        raise CustomHTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many invitations today. Please try again tomorrow.", code="TOO_MANY_INVITATIONS")

    members = int(db.scalar(select(func.count(User.id)).where(
        User.organization_id == organization_id, User.deleted.is_(False))) or 0)
    open_invites = int(db.scalar(select(func.count()).select_from(_active_invites_stmt(organization_id).subquery())) or 0)
    if members + open_invites >= onboarding_settings.max_team_members:
        raise CustomHTTPException(status.HTTP_409_CONFLICT, "Team size limit reached", code="TEAM_LIMIT_REACHED")

    # Existing account (in any organization): send nothing, answer the same way (no enumeration).
    if find_user_by_email(db, req.email) is not None:
        return InviteOutcome(created=False)

    raw, row = issue_token(
        db,
        purpose=OnboardingTokenPurposeEnum.TEAM_INVITE,
        organization_id=organization_id,
        email=req.email,
        invited_by_user_id=actor_user_id,
        first_name=req.first_name,
        last_name=req.last_name,
        ttl=timedelta(hours=onboarding_settings.invite_ttl_hours),
    )
    return InviteOutcome(created=True, token=raw, row=row, organization=org, inviter=db.get(User, actor_user_id))


def list_invitations(db: Session, organization_id: int, actor_user_id: int) -> List[OnboardingToken]:
    _require_owner_of_approved_org(db, organization_id, actor_user_id)
    return list(db.scalars(_active_invites_stmt(organization_id).order_by(OnboardingToken.created_at.desc())))


def revoke_invitation(db: Session, organization_id: int, actor_user_id: int, invitation_id: int) -> None:
    _require_owner_of_approved_org(db, organization_id, actor_user_id)
    row = db.scalars(_active_invites_stmt(organization_id).where(OnboardingToken.id == invitation_id)).first()
    if row is None:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Invitation not found", code="INVITATION_NOT_FOUND")
    row.revoked_at = _now()
    db.flush()


def _invite_target_org(db: Session, tok: OnboardingToken) -> Optional[Organization]:
    org = db.get(Organization, tok.organization_id)
    if org is None or org.deleted or org.type not in SELF_SIGNUP_ORG_TYPES:
        return None
    if not is_organization_approved(db, org.id):
        return None
    return org


def preview_invitation(db: Session, raw_token: str) -> Optional[Tuple[OnboardingToken, Organization]]:
    tok = find_active_token(db, OnboardingTokenPurposeEnum.TEAM_INVITE, raw_token)
    if tok is None:
        return None
    org = _invite_target_org(db, tok)
    return (tok, org) if org else None


def accept_invitation(db: Session, req, password_hash: str) -> Optional[User]:
    """Create the invited user (user_type = organization type). None if the token can't be used."""
    tok = find_active_token(db, OnboardingTokenPurposeEnum.TEAM_INVITE, req.token, for_update=True)
    if tok is None:
        return None
    org = _invite_target_org(db, tok)
    now = _now()
    if org is None or find_user_by_email(db, tok.email) is not None:
        tok.revoked_at = now
        db.flush()
        return None

    user = User(
        user_type=UserTypeEnum(org.type.value),
        username=generate_username(db, tok.email),
        password=password_hash,
        email=tok.email,
        phone=req.phone,
        first_name=req.first_name,
        last_name=req.last_name,
        status=UserStatusEnum.ACTIVE,
        organization_id=org.id,
    )
    db.add(user)
    db.flush()
    add_user_profile(db, user)
    tok.used_at = now
    tok.user_id = user.id
    db.flush()
    return user
