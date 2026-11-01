"""
Proof of payment (PoP) endpoints, mounted under /ship-item BEFORE the ship_item router so the
static paths (/{id}/documents/status-summary, /documents/search, ...) win over
/{ship_item_id}/documents/{document_id}.

Roles:
  shipper     -> upload PoP for items of its own ships (item accepted or later)
  transporter -> list / review PoP of its own ship items (approve / reject with reason)
  cs / admin  -> read-only (pop.md)

Ownership is checked explicitly on every endpoint (src.services.proof_of_payment_service
.resolve_item_access): 404 for other tenants' ids.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from src.api.schemas.generic import GenericCUDResponse
from src.api.schemas.ship_item_document import (
    DocumentHistoryResponse,
    DocumentRequiredCheckResponse,
    DocumentStatusSummaryResponse,
    PaymentSummaryResponse,
    PopDocumentListResponse,
    PopDocumentStatsResponse,
    PopStatusUpdateRequest,
    ShipItemDocument_Response,
)
from src.aws_sqs_client.dependencies import get_sqs_client
from src.aws_sqs_client.sqs_client import SQSClient
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import require_roles
from src.domain.enums.document import DocumentStatusEnum
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum
from src.domain.enums.user import UserTypeEnum
from src.services import proof_of_payment_service as pop
from src.services.document import DocumentService
from src.services.ship_access import Caller, get_audited_db, get_caller

router = APIRouter()

shipper_guard = require_roles(UserTypeEnum.SHIPPER.value)
transporter_guard = require_roles(UserTypeEnum.TRANSPORTER.value)
staff_guard = require_roles(UserTypeEnum.CUSTOMER_SUPPORT.value, UserTypeEnum.ADMIN.value)
any_party_guard = require_roles(
    UserTypeEnum.CUSTOMER_SUPPORT.value,
    UserTypeEnum.ADMIN.value,
    UserTypeEnum.SHIPPER.value,
    UserTypeEnum.TRANSPORTER.value,
)


def _require_pop_type(document_type: str) -> None:
    if pop.parse_document_type(document_type) != ShipItemDocumentTypeEnum.PROOF_OF_PAYMENT:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Shippers can only upload documents of type proof_of_payment",
            code="INVALID_DOCUMENT_TYPE",
        )


async def _upload_response(outcome: pop.PopUploadOutcome) -> ShipItemDocument_Response:
    docs = [await DocumentService.to_ship_item_document_response(doc=d) for d in outcome.documents]
    first = docs[0].model_dump()
    # The shipper app expects one document back; every created document is listed in `documents`
    first["documents"] = [d.model_dump() for d in docs]
    return ShipItemDocument_Response(**first)


# ============================================================================ shipper upload

@router.post(
    "/documents/",
    dependencies=[Depends(shipper_guard)],
    response_model=ShipItemDocument_Response,
    status_code=status.HTTP_201_CREATED,
    summary="Shipper: upload one proof of payment covering one or more of your ship items",
)
async def upload_proof_of_payment_bulk(
    ship_item_ids: List[int] = Form(..., description="Ship item ids (repeat the field for several)"),
    document_type: str = Form("proof_of_payment", description="Must be proof_of_payment"),
    file: UploadFile = File(...),
    container_id: Optional[int] = Form(None, description="Only with a single ship item"),
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    _require_pop_type(document_type)
    outcome = await pop.upload_proof_of_payment(
        db, caller, ship_item_ids=ship_item_ids, file=file, container_id=container_id)
    await pop.publish_messages(outcome.messages, sqs_client)
    return await _upload_response(outcome)


@router.post(
    "/{ship_item_id}/documents/shipper",
    dependencies=[Depends(shipper_guard)],
    response_model=ShipItemDocument_Response,
    status_code=status.HTTP_201_CREATED,
    summary="Shipper: upload a proof of payment for one of your ship items (optionally per container)",
)
async def upload_proof_of_payment_single(
    ship_item_id: int,
    document_type: str = Form("proof_of_payment", description="Must be proof_of_payment"),
    file: UploadFile = File(...),
    container_id: Optional[int] = Form(None),
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    _require_pop_type(document_type)
    outcome = await pop.upload_proof_of_payment(
        db, caller, ship_item_ids=[ship_item_id], file=file, container_id=container_id)
    await pop.publish_messages(outcome.messages, sqs_client)
    return await _upload_response(outcome)


# ============================================================================ CS (read-only)

@router.get(
    "/documents/search",
    dependencies=[Depends(staff_guard)],
    response_model=PopDocumentListResponse,
    summary="CS: search ship item documents across ship items",
)
async def cs_search_documents(
    search_term: Optional[str] = Query(None, description="Ship item / ship / document id, tracking number, shipper or transporter name"),
    document_type: Optional[str] = Query(None, description="e.g. proof_of_payment (case-insensitive)"),
    status_: Optional[str] = Query(None, alias="status", description="pending | approved | rejected (case-insensitive)"),
    limit: int = Query(50, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_audited_db),
):
    term = (search_term or "").strip()
    if term and not term.isdigit() and len(term) < 2:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "Search term too short", code="INVALID_SEARCH_TERM")
    rows, total = pop.search_documents(
        db, search_term=term, document_type=pop.parse_document_type(document_type),
        status_=pop.parse_document_status(status_), limit=limit, offset=offset)
    documents = [await pop.to_document_with_item(*r) for r in rows]
    return PopDocumentListResponse(documents=documents, total=total, limit=limit, offset=offset)


@router.get(
    "/documents/export",
    dependencies=[Depends(staff_guard)],
    summary="CS: export ship item documents (csv or json)",
)
def cs_export_documents(
    document_type: Optional[str] = Query(None),
    status_: Optional[str] = Query(None, alias="status"),
    date_from: Optional[date] = Query(None, description="YYYY-MM-DD (upload date, inclusive)"),
    date_to: Optional[date] = Query(None, description="YYYY-MM-DD (upload date, inclusive)"),
    format: str = Query("csv", pattern="^(csv|json)$"),
    db: Session = Depends(get_audited_db),
):
    if date_from and date_to and date_from > date_to:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "date_from must be before date_to",
                                  code="INVALID_DATE_RANGE")
    rows, total = pop.search_documents(
        db, document_type=pop.parse_document_type(document_type), status_=pop.parse_document_status(status_),
        date_from=date_from, date_to=date_to, limit=pop.EXPORT_MAX_ROWS, offset=0)
    data = pop.export_rows(rows)
    if format == "json":
        body = {"documents": data, "export_date": datetime.now(timezone.utc).isoformat(),
                "total_records": len(data)}
        return Response(content=json.dumps(body, default=str), media_type="application/json")
    return Response(
        content=pop.rows_to_csv(data),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="documents_export.csv"', "Cache-Control": "no-store"},
    )


# ============================================================================ transporter

@router.get(
    "/documents/batch",
    dependencies=[Depends(transporter_guard)],
    response_model=PopDocumentListResponse,
    summary="Transporter: documents (default proof of payment) across your own ship items",
)
async def transporter_batch_documents(
    status_: Optional[str] = Query(None, alias="status", description="pending | approved | rejected (case-insensitive)"),
    document_type: Optional[str] = Query("proof_of_payment", description="'all' for every type"),
    ship_id: Optional[int] = Query(None),
    ship_item_id: Optional[int] = Query(None),
    search_term: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    rows, total = pop.search_documents(
        db, search_term=search_term, document_type=pop.parse_document_type(document_type),
        status_=pop.parse_document_status(status_), transporter_org_id=caller.organization_id or -1,
        ship_id=ship_id, ship_item_id=ship_item_id, limit=limit, offset=offset)
    documents = [await pop.to_document_with_item(*r) for r in rows]
    return PopDocumentListResponse(documents=documents, total=total, limit=limit, offset=offset)


@router.get(
    "/documents/stats",
    dependencies=[Depends(transporter_guard)],
    response_model=PopDocumentStatsResponse,
    summary="Transporter: proof-of-payment counts by status on your own ship items",
)
def transporter_document_stats(
    document_type: Optional[str] = Query("proof_of_payment"),
    ship_id: Optional[int] = Query(None),
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    return PopDocumentStatsResponse(**pop.document_stats(
        db, transporter_org_id=caller.organization_id or -1,
        document_type=pop.parse_document_type(document_type), ship_id=ship_id))


@router.patch(
    "/{ship_item_id}/documents/{document_id}/status",
    dependencies=[Depends(transporter_guard)],
    response_model=GenericCUDResponse,
    summary="Transporter: approve or reject a proof of payment on your own ship item",
)
async def transporter_review_pop(
    ship_item_id: int,
    document_id: int,
    payload: PopStatusUpdateRequest,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    access = pop.resolve_item_access(db, caller, ship_item_id, allow=(pop.KIND_TRANSPORTER,))
    doc = pop.get_item_document(db, access, document_id)
    outcome = pop.review_proof_of_payment(
        db, access, doc, new_status=payload.status, rejection_reason=payload.rejection_reason)
    await pop.publish_messages(outcome.messages, sqs_client)
    verb = "approved" if outcome.document.status == DocumentStatusEnum.APPROVED else "rejected"
    return GenericCUDResponse(
        status=True,
        success_message=f"Proof of payment {verb}" if outcome.changed else "Proof of payment unchanged",
        result=await DocumentService.to_ship_item_document_response(doc=outcome.document),
    )


# ============================================================================ per item (CS + owners)

@router.get(
    "/{ship_item_id}/documents/status-summary",
    dependencies=[Depends(any_party_guard)],
    response_model=DocumentStatusSummaryResponse,
    summary="Document counts by status for a ship item (default: proof of payment)",
)
def documents_status_summary(
    ship_item_id: int,
    document_type: Optional[str] = Query("proof_of_payment", description="'all' for every type"),
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    access = pop.resolve_item_access(db, caller, ship_item_id)
    return pop.status_summary(db, access.ship_item.id, pop.parse_document_type(document_type))


@router.get(
    "/{ship_item_id}/documents/required-check",
    dependencies=[Depends(any_party_guard)],
    response_model=DocumentRequiredCheckResponse,
    summary="Whether a ship item has every required document type in an allowed status",
)
def documents_required_check(
    ship_item_id: int,
    document_types: str = Query(..., description="Comma-separated, e.g. proof_of_payment"),
    allowed_statuses: Optional[str] = Query(None, description="Comma-separated; default approved"),
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    access = pop.resolve_item_access(db, caller, ship_item_id)
    types = [t for t in (pop.parse_document_type(v) for v in pop.split_csv(document_types)) if t]
    if not types:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "document_types is required",
                                  code="INVALID_DOCUMENT_TYPE")
    statuses = [s for s in (pop.parse_document_status(v) for v in pop.split_csv(allowed_statuses)) if s] \
        or [DocumentStatusEnum.APPROVED]
    return pop.required_check(db, access.ship_item.id, list(dict.fromkeys(types)), list(dict.fromkeys(statuses)))


@router.get(
    "/{ship_item_id}/documents/{document_id}/history",
    dependencies=[Depends(any_party_guard)],
    response_model=DocumentHistoryResponse,
    summary="Upload / review / deletion history of a ship item document",
)
def document_history(
    ship_item_id: int,
    document_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    access = pop.resolve_item_access(db, caller, ship_item_id)
    doc = pop.get_item_document(db, access, document_id)
    return pop.document_history(db, access, doc)


@router.get(
    "/{ship_item_id}/payment-summary",
    dependencies=[Depends(any_party_guard)],
    response_model=PaymentSummaryResponse,
    summary="Proof-of-payment status of a ship item (direct shipper -> transporter payment)",
)
async def ship_item_payment_summary(
    ship_item_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    access = pop.resolve_item_access(db, caller, ship_item_id)
    return await pop.payment_summary(db, access)
