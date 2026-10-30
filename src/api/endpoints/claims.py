"""
Incidents (with photo / document attachments) and damage / loss claims.

Suggested mount:
    api_router.include_router(claims.incident_router, prefix="/incidents", tags=["Incidents"])
    api_router.include_router(claims.claim_router, prefix="/claims", tags=["Claims"])

Access (explicit, see src/services/claims_service.py):
    incidents: shipper -> own ships; transporter -> own (accepted) ship items; CS / admin -> all
    claims:    shipper files + submits for own incidents; transporter reads non-draft claims against it;
               CS / admin read all, review, decide and settle
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from sqlalchemy.orm import Session

from src.api.schemas.claims import (
    ClaimCreate,
    ClaimDecisionRequest,
    ClaimPaginatedResponse,
    ClaimResponse,
    ClaimReviewRequest,
    ClaimSettleRequest,
    ClaimUpdate,
    IncidentAttachmentListResponse,
    IncidentAttachmentResponse,
    IncidentCreate,
    IncidentFromAlertRequest,
    IncidentPaginatedResponse,
    IncidentResponse,
    IncidentUpdate,
)
from src.api.schemas.generic import GenericCUDResponse
from src.aws_sqs_client.dependencies import get_sqs_client
from src.aws_sqs_client.sqs_client import SQSClient
from src.core.app_logging import logger
from src.core.security.dependencies import require_roles
from src.domain.enums.claims import (
    ClaimAgainstPartyEnum,
    ClaimStatusEnum,
    IncidentSeverityEnum,
    IncidentStatusEnum,
    IncidentTypeEnum,
)
from src.domain.enums.user import UserTypeEnum
from src.models.claims import Incident, IncidentAttachment
from src.services import claims_service
from src.services.claims_service import transaction
from src.services.ship_access import Caller, get_audited_db, get_caller

_SHIPPER = UserTypeEnum.SHIPPER.value
_TRANSPORTER = UserTypeEnum.TRANSPORTER.value
_CS = UserTypeEnum.CUSTOMER_SUPPORT.value
_ADMIN = UserTypeEnum.ADMIN.value

party_guard = require_roles(_SHIPPER, _TRANSPORTER, _CS, _ADMIN)
claimant_guard = require_roles(_SHIPPER, _CS, _ADMIN)
alert_guard = require_roles(_TRANSPORTER, _CS, _ADMIN)
staff_guard = require_roles(_CS, _ADMIN)

incident_router = APIRouter()
claim_router = APIRouter()


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
async def _publish(sqs_client: SQSClient, messages: List[Dict[str, Any]]) -> None:
    """After commit; a failed publish is logged, never raised (the change already happened)."""
    for body in messages or []:
        try:
            await sqs_client.publish_message(message_body=body)
        except Exception:  # noqa: BLE001
            logger.exception("Failed to publish claims notification")


def _incident_response(incident: Incident, attachment_count: int = 0) -> IncidentResponse:
    resp = IncidentResponse.model_validate(incident)
    resp.attachment_count = attachment_count
    return resp


async def _attachment_response(att: IncidentAttachment) -> IncidentAttachmentResponse:
    from src.services.document import s3_service

    resp = IncidentAttachmentResponse.model_validate(att)
    try:
        resp.presigned_url = await s3_service.generate_presigned_url(att.file_path, att.file_ext)
    except Exception:  # noqa: BLE001
        resp.presigned_url = None
    return resp


# ============================================================== incidents

@incident_router.get(
    "",
    dependencies=[Depends(party_guard)],
    response_model=IncidentPaginatedResponse,
    summary="List incidents visible to the caller",
)
def list_incidents(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    ship_id: Optional[int] = Query(None),
    ship_item_id: Optional[int] = Query(None),
    status_: Optional[IncidentStatusEnum] = Query(None, alias="status"),
    type_: Optional[IncidentTypeEnum] = Query(None, alias="type"),
    severity: Optional[IncidentSeverityEnum] = Query(None),
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    items, total, pages = claims_service.list_incidents(
        db, caller, page, per_page, ship_id=ship_id, ship_item_id=ship_item_id,
        status_=status_, type_=type_, severity=severity,
    )
    counts = claims_service.attachment_counts(db, [i.id for i in items])
    return IncidentPaginatedResponse(
        message="Incidents fetched successfully",
        items=[_incident_response(i, counts.get(i.id, 0)) for i in items],
        total=total, page=page, per_page=per_page, pages=pages,
    )


@incident_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(party_guard)],
    response_model=GenericCUDResponse[IncidentResponse],
    summary="Report an incident (transporter: own ship items; shipper: own ships; CS: any)",
)
async def report_incident(
    payload: IncidentCreate,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    with transaction(db):
        incident, messages = claims_service.report_incident(db, caller, payload)
    db.refresh(incident)
    await _publish(sqs_client, messages)
    return GenericCUDResponse(status=True, success_message="Incident reported", result=_incident_response(incident))


@incident_router.post(
    "/from-alert/{alert_id}",
    dependencies=[Depends(alert_guard)],
    response_model=GenericCUDResponse[IncidentResponse],
    summary="Raise an incident from a GPS truck alert (idempotent; CS any, transporter own alerts)",
)
async def incident_from_alert(
    alert_id: int,
    payload: Optional[IncidentFromAlertRequest] = None,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    payload = payload or IncidentFromAlertRequest()
    with transaction(db):
        incident, created, messages = claims_service.incident_from_alert(
            db, alert_id, caller, type=payload.type, severity=payload.severity, description=payload.description,
        )
    db.refresh(incident)
    await _publish(sqs_client, messages)
    count = claims_service.attachment_counts(db, [incident.id]).get(incident.id, 0)
    return GenericCUDResponse(
        status=True,
        success_message="Incident created from alert" if created else "Incident already exists for this alert",
        result=_incident_response(incident, count),
    )


@incident_router.get(
    "/{incident_id}",
    dependencies=[Depends(party_guard)],
    response_model=IncidentResponse,
    summary="Get one incident",
)
def get_incident(
    incident_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    incident = claims_service.get_incident_for(db, caller, incident_id)
    count = claims_service.attachment_counts(db, [incident.id]).get(incident.id, 0)
    return _incident_response(incident, count)


@incident_router.patch(
    "/{incident_id}",
    dependencies=[Depends(party_guard)],
    response_model=GenericCUDResponse[IncidentResponse],
    summary="Update an incident (details: reporter / CS; status: CS, or a party marking it resolved)",
)
async def update_incident(
    incident_id: int,
    payload: IncidentUpdate,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    with transaction(db):
        incident, messages = claims_service.update_incident(db, caller, incident_id, payload)
    db.refresh(incident)
    await _publish(sqs_client, messages)
    count = claims_service.attachment_counts(db, [incident.id]).get(incident.id, 0)
    return GenericCUDResponse(status=True, success_message="Incident updated", result=_incident_response(incident, count))


# ---------------------------------------------------------------- attachments

@incident_router.post(
    "/{incident_id}/attachments",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(party_guard)],
    response_model=GenericCUDResponse[IncidentAttachmentResponse],
    summary="Upload a photo / document (pdf, jpg, png, tiff) to an incident",
)
async def upload_incident_attachment(
    incident_id: int,
    file: UploadFile = File(...),
    description: Optional[str] = Form(None),
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    att = None
    try:
        with transaction(db):
            att = await claims_service.upload_incident_attachment(db, caller, incident_id, file, description)
    except Exception:
        if att is not None:  # uploaded but not saved: remove the orphan object
            try:
                from src.services.document import s3_service
                await s3_service.delete_file(object_key=att.file_path)
            except Exception:  # noqa: BLE001
                logger.exception("Failed to delete orphan incident attachment from S3")
        raise
    db.refresh(att)
    return GenericCUDResponse(status=True, success_message="Attachment uploaded", result=await _attachment_response(att))


@incident_router.get(
    "/{incident_id}/attachments",
    dependencies=[Depends(party_guard)],
    response_model=IncidentAttachmentListResponse,
    summary="List an incident's attachments (with presigned URLs)",
)
async def list_incident_attachments(
    incident_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    items = claims_service.list_incident_attachments(db, caller, incident_id)
    return IncidentAttachmentListResponse(
        message="Attachments fetched successfully",
        items=[await _attachment_response(a) for a in items],
    )


@incident_router.delete(
    "/{incident_id}/attachments/{attachment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(party_guard)],
    summary="Delete an attachment (uploader's organization or CS)",
)
def delete_incident_attachment(
    incident_id: int,
    attachment_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    with transaction(db):
        claims_service.delete_incident_attachment(db, caller, incident_id, attachment_id)
    return


# ============================================================== claims

@claim_router.get(
    "",
    dependencies=[Depends(party_guard)],
    response_model=ClaimPaginatedResponse,
    summary="List claims visible to the caller",
)
def list_claims(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    ship_id: Optional[int] = Query(None),
    incident_id: Optional[int] = Query(None),
    status_: Optional[ClaimStatusEnum] = Query(None, alias="status"),
    against_party: Optional[ClaimAgainstPartyEnum] = Query(None),
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    items, total, pages = claims_service.list_claims(
        db, caller, page, per_page, ship_id=ship_id, incident_id=incident_id,
        status_=status_, against_party=against_party,
    )
    return ClaimPaginatedResponse(
        message="Claims fetched successfully",
        items=[ClaimResponse.model_validate(c) for c in items],
        total=total, page=page, per_page=per_page, pages=pages,
    )


@claim_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(claimant_guard)],
    response_model=GenericCUDResponse[ClaimResponse],
    summary="File a claim for an incident (draft, or submitted with submit=true)",
)
async def create_claim(
    payload: ClaimCreate,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    with transaction(db):
        claim, messages = claims_service.create_claim(db, caller, payload)
    db.refresh(claim)
    await _publish(sqs_client, messages)
    return GenericCUDResponse(
        status=True,
        success_message="Claim submitted" if payload.submit else "Claim saved as draft",
        result=ClaimResponse.model_validate(claim),
    )


@claim_router.get(
    "/{claim_id}",
    dependencies=[Depends(party_guard)],
    response_model=ClaimResponse,
    summary="Get one claim",
)
def get_claim(
    claim_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    return ClaimResponse.model_validate(claims_service.get_claim_for(db, caller, claim_id))


@claim_router.patch(
    "/{claim_id}",
    dependencies=[Depends(claimant_guard)],
    response_model=GenericCUDResponse[ClaimResponse],
    summary="Edit a draft claim",
)
def update_claim(
    claim_id: int,
    payload: ClaimUpdate,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    with transaction(db):
        claim = claims_service.update_claim(db, caller, claim_id, payload)
    db.refresh(claim)
    return GenericCUDResponse(status=True, success_message="Claim updated", result=ClaimResponse.model_validate(claim))


@claim_router.post(
    "/{claim_id}/submit",
    dependencies=[Depends(claimant_guard)],
    response_model=GenericCUDResponse[ClaimResponse],
    summary="Submit a draft claim (holds the transporter payable / marks the insurance claimed)",
)
async def submit_claim(
    claim_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    with transaction(db):
        claim, messages = claims_service.submit_claim(db, caller, claim_id)
    db.refresh(claim)
    await _publish(sqs_client, messages)
    return GenericCUDResponse(status=True, success_message="Claim submitted", result=ClaimResponse.model_validate(claim))


@claim_router.post(
    "/{claim_id}/review",
    dependencies=[Depends(staff_guard)],
    response_model=GenericCUDResponse[ClaimResponse],
    summary="CS: start reviewing a submitted claim",
)
def review_claim(
    claim_id: int,
    payload: Optional[ClaimReviewRequest] = None,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    with transaction(db):
        claim = claims_service.start_review(db, caller, claim_id, note=payload.note if payload else None)
    db.refresh(claim)
    return GenericCUDResponse(status=True, success_message="Claim under review", result=ClaimResponse.model_validate(claim))


@claim_router.post(
    "/{claim_id}/decide",
    dependencies=[Depends(staff_guard)],
    response_model=GenericCUDResponse[ClaimResponse],
    summary="CS: approve (with amount / deduction) or reject a claim",
)
async def decide_claim(
    claim_id: int,
    payload: ClaimDecisionRequest,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    with transaction(db):
        claim, messages = claims_service.decide_claim(db, caller, claim_id, payload)
    db.refresh(claim)
    await _publish(sqs_client, messages)
    return GenericCUDResponse(
        status=True, success_message=f"Claim {claim.status.value}", result=ClaimResponse.model_validate(claim)
    )


@claim_router.post(
    "/{claim_id}/settle",
    dependencies=[Depends(staff_guard)],
    response_model=GenericCUDResponse[ClaimResponse],
    summary="CS: mark an approved claim settled (claimant compensated)",
)
async def settle_claim(
    claim_id: int,
    payload: Optional[ClaimSettleRequest] = None,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    with transaction(db):
        claim, messages = claims_service.settle_claim(db, caller, claim_id, payload or ClaimSettleRequest())
    db.refresh(claim)
    await _publish(sqs_client, messages)
    return GenericCUDResponse(status=True, success_message="Claim settled", result=ClaimResponse.model_validate(claim))
