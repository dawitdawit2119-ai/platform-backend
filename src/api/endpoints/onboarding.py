"""
Self-registration with KYC review.

    router     (mount at /onboarding)    public sign-up / verification, applicant status + submit, team invitations
    cs_router  (mount at /cs/onboarding) CS review queue, approve / reject / request changes

Document uploads go through the existing /organization/documents endpoints.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.api.schemas.generic import GenericCUDResponse
from src.api.schemas.onboarding import (
    AcceptInviteRequest,
    ApplicantUser,
    DuplicateMatch,
    OnboardingDetailResponse,
    OnboardingMeResponse,
    OnboardingMessageResponse,
    OnboardingOrganizationInfo,
    OnboardingQueueItem,
    OnboardingQueueResponse,
    OnboardingReviewResult,
    RequestChangesRequest,
    RequiredDocumentState,
    ResendVerificationRequest,
    ReviewDocument,
    ReviewReasonRequest,
    SignupOrganizationType,
    SignupRequest,
    TeamInvitationPreview,
    TeamInvitationRead,
    TeamInviteRequest,
    TokenRequest,
    VerifyEmailResponse,
)
from src.aws_sqs_client.dependencies import get_sqs_client
from src.core.app_logging import logger
from src.core.db.session import get_db
from src.core.exceptions import CustomHTTPException
from src.core.security.captcha import verify_captcha
from src.core.security.dependencies import cs_only, get_current_user, get_current_user_tenant, shipper_or_transporter
from src.core.security.password import hash_password
from src.core.security.throttle import (
    count_attempts,
    enforce_ip_failure_limit,
    get_client_ip,
    normalize_identifier,
    record_attempt,
    too_many_requests,
)
from src.core.settings.onboarding_settings import onboarding_settings
from src.domain.enums.onboarding import OnboardingStatusEnum
from src.models.models import User
from src.services import onboarding_emails as emails
from src.services import onboarding_service as svc
from src.services.s3_service import S3FileService

router = APIRouter()
cs_router = APIRouter(dependencies=[Depends(cs_only)])

SIGNUP_MESSAGE = (
    "Thank you. If the details are valid, we have sent an email with a link to verify your address. "
    "Please check your inbox (and spam folder)."
)
RESEND_MESSAGE = "If an unverified registration exists for this email, a new verification link has been sent."
INVITE_MESSAGE = "If this email can be invited, an invitation has been sent."

_s3 = S3FileService()


def _captcha(db: Session, captcha_id: Optional[str], solution: Optional[str], *, action: str, ip, identifier) -> None:
    """verify_captcha (no-op when REQUIRE_CAPTCHA=false); a failure is recorded and committed before raising."""
    try:
        verify_captcha(captcha_id=captcha_id or "", solution=solution or "", db=db)
    except HTTPException:
        record_attempt(db, action=action, ip=ip, identifier=identifier, success=False)
        db.commit()
        raise


def _email_after_commit(background_tasks: BackgroundTasks, outcome: svc.EmailOutcome) -> None:
    if outcome.kind in ("created", "resent") and outcome.token:
        background_tasks.add_task(
            emails.send_verify_email, outcome.email, outcome.contact_name, outcome.organization_name, outcome.token
        )
    elif outcome.kind == "exists":
        background_tasks.add_task(emails.send_account_exists, outcome.email, outcome.contact_name)


# ================================================================= public

@router.post(
    "/signup",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=OnboardingMessageResponse,
    summary="Self-register a shipper or transporter company",
    description="Same response whether or not the email is already registered. A verification link is emailed.",
)
def signup(
    req: SignupRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    email_key = normalize_identifier(req.contact_email)
    hour = timedelta(hours=1)

    if ip and count_attempts(db, action=svc.ACTION_SIGNUP, window=hour, ip=ip) >= onboarding_settings.signup_max_per_ip_per_hour:
        raise too_many_requests(hour.total_seconds())

    _captcha(db, req.captcha_id, req.captcha_solution, action=svc.ACTION_SIGNUP, ip=ip, identifier=email_key)

    # Hash first on every path so response time doesn't reveal whether the email exists.
    password_hash = hash_password(req.password)
    over_email_limit = (
        count_attempts(db, action=svc.ACTION_SIGNUP, window=hour, identifier=email_key)
        >= onboarding_settings.signup_max_per_email_per_hour
    )

    outcome = svc.EmailOutcome("none")
    if not over_email_limit:
        try:
            outcome = svc.signup(db, req, password_hash, ip)
        except IntegrityError:
            # Concurrent sign-up with the same email / username: nothing was created.
            db.rollback()
            outcome = svc.EmailOutcome("none")
    record_attempt(db, action=svc.ACTION_SIGNUP, ip=ip, identifier=email_key, success=not over_email_limit)
    db.commit()

    _email_after_commit(background_tasks, outcome)
    return OnboardingMessageResponse(message=SIGNUP_MESSAGE)


@router.post(
    "/resend-verification",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=OnboardingMessageResponse,
    summary="Send a new email verification link",
)
def resend_verification(
    req: ResendVerificationRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    ip = get_client_ip(request)
    email_key = normalize_identifier(req.email)
    hour = timedelta(hours=1)

    if ip and count_attempts(db, action=svc.ACTION_RESEND, window=hour, ip=ip) >= onboarding_settings.resend_max_per_ip_per_hour:
        raise too_many_requests(hour.total_seconds())
    _captcha(db, req.captcha_id, req.captcha_solution, action=svc.ACTION_RESEND, ip=ip, identifier=email_key)

    over_email_limit = (
        count_attempts(db, action=svc.ACTION_RESEND, window=hour, identifier=email_key)
        >= onboarding_settings.resend_max_per_email_per_hour
    )
    outcome = svc.EmailOutcome("none") if over_email_limit else svc.resend_verification(db, req.email)
    record_attempt(db, action=svc.ACTION_RESEND, ip=ip, identifier=email_key, success=not over_email_limit)
    db.commit()

    _email_after_commit(background_tasks, outcome)
    return OnboardingMessageResponse(message=RESEND_MESSAGE)


@router.post(
    "/verify-email",
    response_model=VerifyEmailResponse,
    summary="Verify the account email with the token from the verification link",
)
def verify_email(req: TokenRequest, request: Request, db: Session = Depends(get_db)):
    ip = get_client_ip(request)
    enforce_ip_failure_limit(
        db,
        action=svc.ACTION_VERIFY,
        ip=ip,
        limit=onboarding_settings.verify_ip_max_failed_attempts,
        window_minutes=onboarding_settings.verify_ip_window_minutes,
    )
    ob = svc.verify_email(db, req.token)
    if ob is None:
        db.rollback()
        record_attempt(db, action=svc.ACTION_VERIFY, ip=ip, identifier=None, success=False)
        db.commit()
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, svc.INVALID_TOKEN_MESSAGE, code="INVALID_OR_EXPIRED_TOKEN")
    record_attempt(db, action=svc.ACTION_VERIFY, ip=ip, identifier=None, success=True)
    db.commit()
    return VerifyEmailResponse(
        message="Email verified. Sign in and upload your company documents.",
        onboarding_status=ob.status,
    )


# ================================================================= applicant (logged in)

@router.get(
    "/me",
    response_model=OnboardingMeResponse,
    dependencies=[Depends(shipper_or_transporter)],
    summary="Onboarding status and required documents of my organization",
)
def get_my_onboarding(
    organization_id: int = Depends(get_current_user_tenant),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    view = svc.get_applicant_view(db, organization_id, int(current_user["sub"]))
    return OnboardingMeResponse(
        organization=OnboardingOrganizationInfo.model_validate(view.pop("organization")),
        required_documents=[RequiredDocumentState(**s) for s in view.pop("required_documents")],
        **view,
    )


@router.post(
    "/submit",
    response_model=GenericCUDResponse[OnboardingReviewResult],
    dependencies=[Depends(shipper_or_transporter)],
    summary="Submit the application for CS review (all required documents uploaded)",
)
def submit_application(
    organization_id: int = Depends(get_current_user_tenant),
    db: Session = Depends(get_db),
):
    ob = svc.submit(db, organization_id)
    db.commit()
    return GenericCUDResponse(
        status=True,
        success_message="Application submitted for review",
        result=OnboardingReviewResult(organization_id=organization_id, status=ob.status),
    )


# ================================================================= team invitations

@router.post(
    "/team/invite",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=OnboardingMessageResponse,
    dependencies=[Depends(shipper_or_transporter)],
    summary="Invite a teammate to my (approved) organization; owner only",
)
def invite_teammate(
    req: TeamInviteRequest,
    background_tasks: BackgroundTasks,
    organization_id: int = Depends(get_current_user_tenant),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    outcome = svc.invite(db, organization_id, int(current_user["sub"]), req)
    db.commit()
    if outcome.created and outcome.token:
        invitee = " ".join(p for p in (req.first_name, req.last_name) if p) or None
        background_tasks.add_task(
            emails.send_team_invite,
            req.email,
            invitee,
            svc.display_name(outcome.inviter) or (outcome.organization.name or ""),
            outcome.organization.name or "",
            outcome.token,
        )
    return OnboardingMessageResponse(message=INVITE_MESSAGE)


@router.get(
    "/team/invitations",
    response_model=List[TeamInvitationRead],
    dependencies=[Depends(shipper_or_transporter)],
    summary="Open invitations of my organization; owner only",
)
def list_team_invitations(
    organization_id: int = Depends(get_current_user_tenant),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = svc.list_invitations(db, organization_id, int(current_user["sub"]))
    return [
        TeamInvitationRead(
            id=r.id, email=r.email, first_name=r.first_name, last_name=r.last_name,
            invited_by_user_id=r.invited_by_user_id, created_at=r.created_at, expires_at=r.expires_at,
        )
        for r in rows
    ]


@router.delete(
    "/team/invitations/{invitation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(shipper_or_transporter)],
    summary="Revoke an open invitation; owner only",
)
def revoke_team_invitation(
    invitation_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    svc.revoke_invitation(db, organization_id, int(current_user["sub"]), invitation_id)
    db.commit()
    return None


def _invite_ip_guard(db: Session, ip) -> None:
    enforce_ip_failure_limit(
        db,
        action=svc.ACTION_INVITE_ACCEPT,
        ip=ip,
        limit=onboarding_settings.invite_accept_ip_max_failed_attempts,
        window_minutes=onboarding_settings.invite_accept_ip_window_minutes,
    )


def _invite_failed(db: Session, ip) -> CustomHTTPException:
    db.rollback()
    record_attempt(db, action=svc.ACTION_INVITE_ACCEPT, ip=ip, identifier=None, success=False)
    db.commit()
    return CustomHTTPException(status.HTTP_400_BAD_REQUEST, svc.INVALID_TOKEN_MESSAGE, code="INVALID_OR_EXPIRED_TOKEN")


@router.post(
    "/team/invitation/preview",
    response_model=TeamInvitationPreview,
    summary="Show who an invitation is from (public; does not consume the token)",
)
def preview_team_invitation(req: TokenRequest, request: Request, db: Session = Depends(get_db)):
    ip = get_client_ip(request)
    _invite_ip_guard(db, ip)
    found = svc.preview_invitation(db, req.token)
    if found is None:
        raise _invite_failed(db, ip)
    tok, org = found
    return TeamInvitationPreview(
        organization_name=org.name, organization_type=org.type, email=tok.email,
        first_name=tok.first_name, last_name=tok.last_name, expires_at=tok.expires_at,
    )


@router.post(
    "/team/accept",
    status_code=status.HTTP_201_CREATED,
    response_model=OnboardingMessageResponse,
    summary="Accept an invitation and set a password (public)",
)
def accept_team_invitation(req: AcceptInviteRequest, request: Request, db: Session = Depends(get_db)):
    ip = get_client_ip(request)
    _invite_ip_guard(db, ip)
    password_hash = hash_password(req.password)
    try:
        user: Optional[User] = svc.accept_invitation(db, req, password_hash)
    except IntegrityError:
        user = None
    if user is None:
        raise _invite_failed(db, ip)
    record_attempt(db, action=svc.ACTION_INVITE_ACCEPT, ip=ip, identifier=normalize_identifier(user.email), success=True)
    db.commit()
    return OnboardingMessageResponse(message="Your account has been created. You can now sign in with your email.")


# ================================================================= CS review

@cs_router.get("", response_model=OnboardingQueueResponse, summary="KYC review queue (oldest first)")
def list_onboarding_queue(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    status_filter: Optional[OnboardingStatusEnum] = Query(None, alias="status"),
    type: Optional[SignupOrganizationType] = Query(None, description="shipper | transporter"),
    date_from: Optional[date] = Query(None, description="submitted (or signed up, if never submitted) on/after"),
    date_to: Optional[date] = Query(None, description="submitted (or signed up) on/before"),
    search: Optional[str] = Query(None, max_length=100, description="company name, owner email, TIN or licence"),
    db: Session = Depends(get_db),
):
    items, total, pages = svc.list_queue(
        db,
        status_filter=status_filter,
        org_type=type.to_org_type() if type else None,
        date_from=date_from,
        date_to=date_to,
        search=search,
        page=page,
        per_page=per_page,
    )
    return OnboardingQueueResponse(
        status=True,
        message="Fetched successfully",
        items=[OnboardingQueueItem(**i) for i in items],
        total=total,
        page=page,
        pages=pages,
        per_page=per_page,
    )


async def _presigned(file_path: str, file_ext: str) -> Optional[str]:
    try:
        return await _s3.generate_presigned_url(file_path, file_ext)
    except Exception:  # noqa: BLE001
        logger.exception("Failed to presign onboarding document")
        return None


@cs_router.get("/{org_id}", response_model=OnboardingDetailResponse, summary="Application detail with documents and duplicate checks")
async def get_onboarding_detail(org_id: int, db: Session = Depends(get_db)):
    ctx = svc.get_review_context(db, org_id)
    ob, org, owner = ctx["ob"], ctx["org"], ctx["owner"]
    documents = [
        ReviewDocument(
            id=d.id, document_type=d.document_type, status=d.status, rejection_reason=d.rejection_reason,
            expired_at=d.expired_at, file_ext=d.file_ext, presigned_url=await _presigned(d.file_path, d.file_ext),
            created_at=d.created_at, updated_at=d.updated_at,
        )
        for d in ctx["documents"]
    ]
    return OnboardingDetailResponse(
        organization=OnboardingOrganizationInfo.model_validate(org),
        status=ob.status,
        tin=ob.tin,
        trade_licence_number=ob.trade_licence_number,
        signup_ip=ob.signup_ip,
        owner=ApplicantUser.model_validate(owner) if owner else None,
        users=[ApplicantUser.model_validate(u) for u in ctx["users"]],
        required_documents=[RequiredDocumentState(**s) for s in ctx["required_documents"]],
        documents=documents,
        all_required_approved=ctx["all_required_approved"],
        duplicates=[DuplicateMatch(**m) for m in ctx["duplicates"]],
        review_reason=ob.review_reason,
        created_at=ob.created_at,
        email_verified_at=ob.email_verified_at,
        submitted_at=ob.submitted_at,
        submission_count=ob.submission_count or 0,
        reviewed_at=ob.reviewed_at,
        reviewed_by_user_id=ob.reviewed_by_user_id,
        approved_at=ob.approved_at,
        approved_by_user_id=ob.approved_by_user_id,
    )


async def _notify(sqs_client, message: Optional[dict]) -> None:
    if not message or sqs_client is None:
        return
    try:
        await sqs_client.publish_message(message_body=message)
    except Exception:  # noqa: BLE001 - state change is committed; a lost SMS must not fail the request
        logger.exception("Failed to publish onboarding notification")


def _result(ob, org_id: int, msg: str) -> GenericCUDResponse:
    return GenericCUDResponse(
        status=True,
        success_message=msg,
        result=OnboardingReviewResult(
            organization_id=org_id, status=ob.status, reviewed_at=ob.reviewed_at, approved_at=ob.approved_at
        ),
    )


@cs_router.post("/{org_id}/approve", response_model=GenericCUDResponse[OnboardingReviewResult], summary="Approve (all required documents must be approved)")
async def approve_onboarding(
    org_id: int,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
    sqs_client=Depends(get_sqs_client),
):
    ob, org = svc.approve(db, org_id, int(current_user["sub"]))
    owner = db.get(User, ob.owner_user_id) if ob.owner_user_id else None
    db.commit()
    if owner:
        background_tasks.add_task(emails.send_approved, owner.email, svc.display_name(owner), org.name or "")
    await _notify(sqs_client, svc.review_notification(svc.EVENT_ONBOARDING_APPROVED, ob, org, owner))
    return _result(ob, org_id, "Organization approved")


@cs_router.post("/{org_id}/reject", response_model=GenericCUDResponse[OnboardingReviewResult], summary="Reject with a reason (applicant can fix and resubmit)")
async def reject_onboarding(
    org_id: int,
    req: ReviewReasonRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
    sqs_client=Depends(get_sqs_client),
):
    ob, org = svc.reject(db, org_id, int(current_user["sub"]), req.reason)
    owner = db.get(User, ob.owner_user_id) if ob.owner_user_id else None
    db.commit()
    if owner:
        background_tasks.add_task(emails.send_rejected, owner.email, svc.display_name(owner), org.name or "", req.reason)
    await _notify(sqs_client, svc.review_notification(svc.EVENT_ONBOARDING_REJECTED, ob, org, owner, req.reason))
    return _result(ob, org_id, "Application rejected")


@cs_router.post("/{org_id}/request-changes", response_model=GenericCUDResponse[OnboardingReviewResult], summary="Ask the applicant for changes; optionally reject specific documents")
async def request_onboarding_changes(
    org_id: int,
    req: RequestChangesRequest,
    background_tasks: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
    sqs_client=Depends(get_sqs_client),
):
    ob, org, rejected_docs = svc.request_changes(db, org_id, int(current_user["sub"]), req.reason, req.document_rejections)
    owner = db.get(User, ob.owner_user_id) if ob.owner_user_id else None
    db.commit()
    if owner:
        background_tasks.add_task(
            emails.send_changes_requested, owner.email, svc.display_name(owner), org.name or "", req.reason, rejected_docs
        )
    await _notify(
        sqs_client,
        svc.review_notification(svc.EVENT_ONBOARDING_CHANGES_REQUESTED, ob, org, owner, req.reason, rejected_docs),
    )
    return _result(ob, org_id, "Changes requested")
