"""
Document verification API (docs/document-verification.md section 7).

cs_router      mounted at /cs           - CS review queue (cs_only; settings: admin or cs)
router         mounted at /verifications - uploader polling (owner organization only)
"""
from __future__ import annotations

from typing import List, Optional, Union

from fastapi import APIRouter, Depends, Query, status as http_status
from sqlalchemy.orm import Session

from src.api.schemas.verification import (
    ApproveRequest,
    DecisionResponse,
    ReasonItem,
    RejectRequest,
    VerificationDetail,
    VerificationListResponse,
    VerificationSettingsResponse,
    VerificationSettingUpdate,
    VerificationStatsResponse,
    VerificationSummary,
)
from src.core.db.session import get_db
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import admin_or_cs, cs_only, shipper_or_transporter
from src.domain.enums.verification import (
    REJECTION_REASON_LABELS_EN,
    AssignedFilterEnum,
    RiskLevelEnum,
    VerificationDocTypeEnum,
    VerificationQueueTabEnum,
    VerificationStatusEnum,
    VerificationSubjectTypeEnum,
)
from src.services.verification import service as svc

cs_router = APIRouter()
router = APIRouter()


def _actor(user: dict, db: Session) -> int:
    actor_id = int(user["sub"])
    # audit_log attributes ORM writes to the session's current user
    db.info["current_user_id"] = actor_id
    db.info["organization_id"] = user.get("organization_id")
    return actor_id


async def _enqueue_job(db: Session, verification_id: int, notify: bool, allow_auto_approve: bool) -> None:
    from src.notifications.outbox import publish_or_enqueue

    await publish_or_enqueue(None, db, svc.job_message(verification_id, notify=notify,
                                                       allow_auto_approve=allow_auto_approve))


# ---------------------------------------------------------------------------------------------
# CS queue
# ---------------------------------------------------------------------------------------------
@cs_router.get("/verifications", response_model=VerificationListResponse,
               summary="Document verification queue (overdue first, then risk high->low, then due_at)")
async def list_verifications(
    status: Optional[VerificationStatusEnum] = Query(None, description="Default pending_review (when no tab is given)"),
    tab: Optional[VerificationQueueTabEnum] = Query(None, description="queue | spot_checks | decided"),
    doc_type: Optional[VerificationDocTypeEnum] = None,
    subject_type: Optional[VerificationSubjectTypeEnum] = None,
    risk_level: Optional[RiskLevelEnum] = None,
    assigned: AssignedFilterEnum = AssignedFilterEnum.ANY,
    organization_id: Optional[int] = None,
    overdue: Optional[bool] = None,
    search: Optional[str] = Query(None, max_length=100, description="Organization name, BL number, reference, ..."),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    user: dict = Depends(cs_only),
    db: Session = Depends(get_db),
):
    actor_id = _actor(user, db)
    rows, total = svc.list_verifications(
        db, actor_user_id=actor_id, status=status, tab=tab,
        doc_type=doc_type.value if doc_type else None, subject_type=subject_type,
        risk_level=risk_level.value if risk_level else None, assigned=assigned,
        organization_id=organization_id, overdue=overdue, search=search, page=page, per_page=per_page,
    )
    items = await svc.build_list_items(db, rows)
    pages = max(1, (total + per_page - 1) // per_page)
    return VerificationListResponse(status=True, message="Fetched successfully", items=items, total=total,
                                    page=page, per_page=per_page, pages=pages)


@cs_router.get("/verifications/stats", response_model=VerificationStatsResponse,
               summary="Queue counts, overdue, time to decision, auto-approval rate, shadow agreement (30 days)")
def verification_stats(
    days: int = Query(30, ge=1, le=365),
    user: dict = Depends(cs_only),
    db: Session = Depends(get_db),
):
    return VerificationStatsResponse(status=True, **svc.stats(db, window_days=days))


@cs_router.get("/verifications/{verification_id}", response_model=VerificationDetail,
               summary="Verification detail with document URL, history and related records")
async def get_verification(
    verification_id: int,
    user: dict = Depends(cs_only),
    db: Session = Depends(get_db),
):
    _actor(user, db)
    v = svc.get_or_404(db, verification_id)
    return await svc.build_detail(db, v)


@cs_router.post("/verifications/{verification_id}/claim", response_model=VerificationDetail, summary="Assign to me")
async def claim_verification(
    verification_id: int,
    user: dict = Depends(cs_only),
    db: Session = Depends(get_db),
):
    actor_id = _actor(user, db)
    v = svc.claim(db, svc.get_or_404(db, verification_id, for_update=True), actor_id)
    return await svc.build_detail(db, v)


@cs_router.post("/verifications/{verification_id}/unclaim", response_model=VerificationDetail, summary="Release")
async def unclaim_verification(
    verification_id: int,
    user: dict = Depends(cs_only),
    db: Session = Depends(get_db),
):
    _actor(user, db)
    v = svc.unclaim(db, svc.get_or_404(db, verification_id, for_update=True))
    return await svc.build_detail(db, v)


@cs_router.post("/verifications/{verification_id}/approve", response_model=DecisionResponse,
                summary="Approve (optionally correcting fields; 409 CHECKS_FAILING unless override + note)")
async def approve_verification(
    verification_id: int,
    req: ApproveRequest,
    user: dict = Depends(cs_only),
    db: Session = Depends(get_db),
):
    actor_id = _actor(user, db)
    v = svc.get_or_404(db, verification_id, for_update=True)
    post = svc.decide_approve(db, v, actor_id, confirmed_fields=req.confirmed_fields, note=req.note,
                              override=req.override)
    await svc.run_post_commit(db, post)
    return DecisionResponse(status=True, message="Approved", verification=await svc.build_detail(db, v))


@cs_router.post("/verifications/{verification_id}/reject", response_model=DecisionResponse, summary="Reject with a reason code")
async def reject_verification(
    verification_id: int,
    req: RejectRequest,
    user: dict = Depends(cs_only),
    db: Session = Depends(get_db),
):
    actor_id = _actor(user, db)
    v = svc.get_or_404(db, verification_id, for_update=True)
    post = svc.decide_reject(db, v, actor_id, req.reason_code, req.note)
    await svc.run_post_commit(db, post)
    return DecisionResponse(status=True, message="Rejected", verification=await svc.build_detail(db, v))


@cs_router.post("/verifications/{verification_id}/recheck", response_model=VerificationDetail,
                summary="Re-run checks (local now, external lookups in the background)")
async def recheck_verification(
    verification_id: int,
    user: dict = Depends(cs_only),
    db: Session = Depends(get_db),
):
    _actor(user, db)
    v = svc.recheck_inline(db, svc.get_or_404(db, verification_id, for_update=True))
    await _enqueue_job(db, v.id, notify=False, allow_auto_approve=False)
    return await svc.build_detail(db, v)


@cs_router.post("/verifications/{verification_id}/reverse", response_model=DecisionResponse,
                summary="Reverse an auto-approval (spot check) -> rejected")
async def reverse_verification(
    verification_id: int,
    req: RejectRequest,
    user: dict = Depends(cs_only),
    db: Session = Depends(get_db),
):
    actor_id = _actor(user, db)
    v = svc.get_or_404(db, verification_id, for_update=True)
    post = svc.decide_reverse(db, v, actor_id, req.reason_code, req.note)
    await svc.run_post_commit(db, post)
    message = "Reversed"
    if not post.underlying_reverted:
        message = "Reversed. The payment was already confirmed and stays paid; follow up with the transporter."
    return DecisionResponse(status=True, message=message, verification=await svc.build_detail(db, v),
                            underlying_reverted=post.underlying_reverted)


@cs_router.get("/verification-reasons", response_model=List[ReasonItem], summary="Rejection reason codes")
def list_verification_reasons(user: dict = Depends(cs_only)):
    return [ReasonItem(code=code.value, label_en=label) for code, label in REJECTION_REASON_LABELS_EN.items()]


@cs_router.get("/verification-settings", response_model=VerificationSettingsResponse,
               summary="Rule settings per doc_type (admin or cs)")
def get_verification_settings(user: dict = Depends(admin_or_cs), db: Session = Depends(get_db)):
    return VerificationSettingsResponse(status=True, items=[s.as_dict() for s in svc.list_settings(db)])


@cs_router.put("/verification-settings", response_model=VerificationSettingsResponse,
               summary="Update rule settings: one object (with doc_type) or a list of them (admin or cs)")
def update_verification_settings(
    req: Union[VerificationSettingUpdate, List[VerificationSettingUpdate]],
    user: dict = Depends(admin_or_cs),
    db: Session = Depends(get_db),
):
    actor_id = _actor(user, db)
    updates = req if isinstance(req, list) else [req]
    if not updates:
        raise CustomHTTPException(http_status.HTTP_422_UNPROCESSABLE_ENTITY, "No settings given", code="NO_SETTINGS")
    try:
        svc.update_settings(db, updates, actor_id)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return VerificationSettingsResponse(status=True, items=[s.as_dict() for s in svc.list_settings(db)])


# ---------------------------------------------------------------------------------------------
# Uploader
# ---------------------------------------------------------------------------------------------
@router.get("/subject/{subject_type}/{subject_id}", response_model=VerificationSummary,
            summary="Verification summary of my document / payment (poll after upload until checks_complete)")
def get_subject_verification(
    subject_type: VerificationSubjectTypeEnum,
    subject_id: int,
    user: dict = Depends(shipper_or_transporter),
    db: Session = Depends(get_db),
):
    org_id = user.get("organization_id")
    v = svc.get_active(db, subject_type, subject_id)
    if v is None or org_id is None or int(v.organization_id) != int(org_id):
        raise CustomHTTPException(http_status.HTTP_404_NOT_FOUND, "Verification not found", code="VERIFICATION_NOT_FOUND")
    return svc.summary(v)
