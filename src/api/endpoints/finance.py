"""
Finance endpoints: settlement ledger, payouts, fuel advances, insurance, quotes.

Routers (mount in src/api/router.py):
    cs_router          -> prefix "/finance/cs"           (customer support only)
    transporter_router -> prefix "/finance/transporter"  (transporter only, own organization)
    shipper_router     -> prefix "/finance/shipper"      (shipper only, own organization)

Ownership: shipper / transporter routes use tenant-aware repositories (organization_id from the
token) and the services re-check ownership on every ship / ship item id. Foreign ids get 404.
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import List, Optional

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import Response

from src.api.schemas.finance import (
    BankBatchCreate,
    BankBatchMarkSent,
    BankBatchPaginatedResponse,
    BankBatchResponse,
    BankOption,
    NextPayoutEstimate,
    PayoutAccountCreate,
    PayoutAccountCsCreate,
    PayoutAccountDetailResponse,
    PayoutAccountDisable,
    PayoutAccountPaginatedResponse,
    PayoutAccountResponse,
    PayoutAccountVerify,
    PayoutSummaryResponse,
    CreditTermsResponse,
    CreditTermsUpsert,
    FuelAdvanceAllowanceResponse,
    FuelAdvanceApprove,
    FuelAdvanceCreate,
    FuelAdvanceDisburse,
    FuelAdvancePaginatedResponse,
    FuelAdvanceReject,
    FuelAdvanceResponse,
    HoldRequest,
    InsuranceProductCreate,
    InsuranceProductResponse,
    InsuranceProductUpdate,
    InsuranceQuoteResponse,
    InvoiceDetailResponse,
    InvoiceMarkPaid,
    InvoicePaginatedResponse,
    InvoiceResponse,
    PayablePaginatedResponse,
    PayableResponse,
    PayoutCreate,
    PayoutMarkFailed,
    PayoutMarkSent,
    PayoutPaginatedResponse,
    PayoutResponse,
    QuoteAcceptanceResponse,
    QuoteResponse,
    ShipInsuranceCreate,
    ShipInsurancePaginatedResponse,
    ShipInsurancePolicyUpdate,
    ShipInsuranceResponse,
    StatementResponse,
)
from src.api.schemas.generic import GenericCUDResponse
from src.aws_sqs_client.dependencies import get_sqs_client
from src.aws_sqs_client.sqs_client import SQSClient
from src.core.db.unit_of_work import unit_of_work
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import (
    cs_only,
    get_current_user,
    get_current_user_tenant,
    shipper_only,
    transporter_only,
)
from src.domain.enums.finance import (
    ETHIOPIAN_BANK_NAMES,
    PayoutAccountStatusEnum,
    PayoutMethodEnum,
    FuelAdvanceStatusEnum,
    PayableStatusEnum,
    PayoutPurposeEnum,
    PayoutStatusEnum,
    ShipInsuranceStatusEnum,
    ShipperInvoiceStatusEnum,
)
from src.models.finance import (
    FuelAdvance,
    InsuranceProduct,
    Payout,
    PayoutAccount,
    PayoutBankBatch,
    QuoteAcceptance,
    ShipInsurance,
    ShipperInvoice,
    TransporterPayable,
)
from src.models.models import Organization
from src.pdf.finance_pdf import render_invoice_pdf, render_quote_pdf, render_statement_pdf
from src.repositories.dependencies import get_tenant_aware_repository, get_user_aware_repository
from src.repositories.finance_repository import (
    FuelAdvanceRepository,
    InsuranceProductRepository,
    PayoutAccountRepository,
    PayoutBankBatchRepository,
    PayoutRepository,
    QuoteAcceptanceRepository,
    ShipInsuranceRepository,
    ShipperCreditTermsRepository,
    ShipperInvoiceRepository,
    TransporterPayableRepository,
)
from src.services import payout_account_service as payout_accounts
from src.services import payout_rails_service as rails
from src.services import quote_service as quotes
from src.services import settlement_service as ledger

cs_router = APIRouter(dependencies=[Depends(cs_only)])
transporter_router = APIRouter(dependencies=[Depends(transporter_only)])
shipper_router = APIRouter(dependencies=[Depends(shipper_only)])

# CS: no tenant filter (sees every organization), audit user recorded
cs_invoice_repo = get_user_aware_repository(ShipperInvoiceRepository)
cs_terms_repo = get_user_aware_repository(ShipperCreditTermsRepository)
cs_payable_repo = get_user_aware_repository(TransporterPayableRepository)
cs_payout_repo = get_user_aware_repository(PayoutRepository)
cs_advance_repo = get_user_aware_repository(FuelAdvanceRepository)
cs_product_repo = get_user_aware_repository(InsuranceProductRepository)
cs_ship_insurance_repo = get_user_aware_repository(ShipInsuranceRepository)
cs_acceptance_repo = get_user_aware_repository(QuoteAcceptanceRepository)
cs_account_repo = get_user_aware_repository(PayoutAccountRepository)
cs_bank_batch_repo = get_user_aware_repository(PayoutBankBatchRepository)

# Shipper / transporter: scoped to organization_id from the token
tenant_invoice_repo = get_tenant_aware_repository(ShipperInvoiceRepository)
tenant_payable_repo = get_tenant_aware_repository(TransporterPayableRepository)
tenant_payout_repo = get_tenant_aware_repository(PayoutRepository)
tenant_advance_repo = get_tenant_aware_repository(FuelAdvanceRepository)
tenant_ship_insurance_repo = get_tenant_aware_repository(ShipInsuranceRepository)
tenant_account_repo = get_tenant_aware_repository(PayoutAccountRepository)
# Products are platform-wide (no organization_id): plain read access for shippers
shipper_product_repo = get_user_aware_repository(InsuranceProductRepository)


def _user_id(user: dict) -> Optional[int]:
    try:
        return int(user.get("sub"))
    except (TypeError, ValueError):
        return None


def _not_found(what: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found", code=code)


def _pdf(content: bytes, filename: str) -> Response:
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


async def _publish(sqs_client: SQSClient, messages: List[dict]) -> None:
    for message in messages or []:
        await sqs_client.publish_message(message_body=message)


def _paginated(cls, item_schema, result):
    items, total, page, per_page, pages = result
    return cls(
        items=[item_schema.model_validate(i) for i in items],
        total=total,
        page=page,
        per_page=per_page,
        pages=pages,
    )


async def _submit_remote(db, payouts: List[Payout], user_id: Optional[int]) -> List[dict]:
    """
    After commit: hand PENDING remote payouts (telebirr / cbe_birr) to their provider. Each is moved to
    PROCESSING and committed before the HTTP call, so it can never be submitted twice. Runs in a worker
    thread (sync HTTP); the session is not used concurrently.
    """
    ids = rails.payouts_needing_submit(payouts)
    if not ids:
        return []
    _, messages = await asyncio.to_thread(rails.submit_payouts, db, ids, user_id)
    return messages


def _reload_payouts(db, ids: List[int]) -> List[Payout]:
    from sqlalchemy import select

    if not ids:
        return []
    db.expire_all()
    return list(db.scalars(select(Payout).where(Payout.id.in_(ids)).order_by(Payout.id)).all())


def _unpaid_payable_conditions(overdue: Optional[bool], due: Optional[bool]):
    now = datetime.now(timezone.utc)
    conds = []
    if overdue:
        conds += [
            TransporterPayable.status.in_(ledger.UNPAID_PAYABLE_STATUSES),
            TransporterPayable.due_at < now,
        ]
    if due:
        end_of_today = datetime.combine(now.date(), time.max, tzinfo=timezone.utc)
        conds += [
            TransporterPayable.status.in_((PayableStatusEnum.PENDING, PayableStatusEnum.APPROVED)),
            TransporterPayable.due_at <= end_of_today,
        ]
    return conds


# =============================================================================
# CS: payables
# =============================================================================
@cs_router.get("/payables", response_model=PayablePaginatedResponse)
def cs_list_payables(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    status_: Optional[PayableStatusEnum] = Query(None, alias="status"),
    transporter_id: Optional[int] = Query(None),
    ship_id: Optional[int] = Query(None),
    due: Optional[bool] = Query(None, description="pending/approved and due by end of today"),
    overdue: Optional[bool] = Query(None, description="unpaid and past due_at (SLA breached)"),
    repo: TransporterPayableRepository = Depends(cs_payable_repo),
):
    conds = _unpaid_payable_conditions(overdue, due)
    if status_ is not None:
        conds.append(TransporterPayable.status == status_)
    if transporter_id is not None:
        conds.append(TransporterPayable.organization_id == transporter_id)
    if ship_id is not None:
        conds.append(TransporterPayable.ship_id == ship_id)
    result = repo.paginated_where(page, per_page, conds, order_by=TransporterPayable.due_at.asc())
    return _paginated(PayablePaginatedResponse, PayableResponse, result)


@cs_router.get("/payables/{payable_id}", response_model=PayableResponse)
def cs_get_payable(payable_id: int, repo: TransporterPayableRepository = Depends(cs_payable_repo)):
    payable = repo.get_or_none(payable_id)
    if payable is None:
        raise _not_found("Payable", "PAYABLE_NOT_FOUND")
    return PayableResponse.model_validate(payable)


@cs_router.post("/payables/{payable_id}/approve", response_model=GenericCUDResponse)
def cs_approve_payable(
    payable_id: int,
    repo: TransporterPayableRepository = Depends(cs_payable_repo),
    user: dict = Depends(get_current_user),
):
    with unit_of_work(repo) as db:
        payable = ledger.approve_payable(db, payable_id, _user_id(user))
        result = PayableResponse.model_validate(payable)
    return GenericCUDResponse(success_message=f"Payable {payable_id} approved", result=result)


@cs_router.post("/payables/{payable_id}/hold", response_model=GenericCUDResponse)
def cs_hold_payable(
    payable_id: int, payload: HoldRequest, repo: TransporterPayableRepository = Depends(cs_payable_repo)
):
    with unit_of_work(repo) as db:
        result = PayableResponse.model_validate(ledger.hold_payable(db, payable_id, payload.reason))
    return GenericCUDResponse(success_message=f"Payable {payable_id} put on hold", result=result)


@cs_router.post("/payables/{payable_id}/release", response_model=GenericCUDResponse)
def cs_release_payable(payable_id: int, repo: TransporterPayableRepository = Depends(cs_payable_repo)):
    with unit_of_work(repo) as db:
        result = PayableResponse.model_validate(ledger.release_payable(db, payable_id))
    return GenericCUDResponse(success_message=f"Payable {payable_id} released from hold", result=result)


# =============================================================================
# CS: payouts
# =============================================================================
@cs_router.post("/payouts", response_model=GenericCUDResponse, status_code=status.HTTP_201_CREATED)
async def cs_create_payout_batch(
    payload: PayoutCreate,
    repo: PayoutRepository = Depends(cs_payout_repo),
    user: dict = Depends(get_current_user),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    """
    One payout per transporter for the given APPROVED payables, to each transporter's VERIFIED default
    payout account (or `payout_account_id`; or a CS `destination` override with `destination_note`).
    Remote providers (Telebirr / CBE Birr) are submitted right after commit; bank_file payouts wait for
    a bank batch (`POST /payout-bank-batches`); manual payouts wait for mark-sent.
    """
    with unit_of_work(repo) as db:
        payouts, messages = ledger.create_settlement_payouts(
            db,
            payable_ids=payload.payable_ids,
            method=payload.method,
            user_id=_user_id(user),
            provider_name=payload.provider,
            destination=payload.destination,
            destination_note=payload.destination_note,
            payout_account_id=payload.payout_account_id,
        )
        ids = [p.id for p in payouts]
    messages += await _submit_remote(repo.db, payouts, _user_id(user))
    result = [PayoutResponse.model_validate(p) for p in _reload_payouts(repo.db, ids)]
    await _publish(sqs_client, messages)
    return GenericCUDResponse(success_message=f"{len(result)} payout(s) created", result=result)


@cs_router.get("/payouts", response_model=PayoutPaginatedResponse)
def cs_list_payouts(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    status_: Optional[PayoutStatusEnum] = Query(None, alias="status"),
    purpose: Optional[PayoutPurposeEnum] = Query(None),
    transporter_id: Optional[int] = Query(None),
    batch_reference: Optional[str] = Query(None),
    repo: PayoutRepository = Depends(cs_payout_repo),
):
    conds = []
    if status_ is not None:
        conds.append(Payout.status == status_)
    if purpose is not None:
        conds.append(Payout.purpose == purpose)
    if transporter_id is not None:
        conds.append(Payout.organization_id == transporter_id)
    if batch_reference:
        conds.append(Payout.batch_reference == batch_reference)
    return _paginated(PayoutPaginatedResponse, PayoutResponse, repo.paginated_where(page, per_page, conds))


@cs_router.get("/payouts/{payout_id}", response_model=PayoutResponse)
def cs_get_payout(payout_id: int, repo: PayoutRepository = Depends(cs_payout_repo)):
    payout = repo.get_or_none(payout_id)
    if payout is None:
        raise _not_found("Payout", "PAYOUT_NOT_FOUND")
    return PayoutResponse.model_validate(payout)


@cs_router.post("/payouts/{payout_id}/mark-sent", response_model=GenericCUDResponse)
async def cs_mark_payout_sent(
    payout_id: int,
    payload: PayoutMarkSent,
    repo: PayoutRepository = Depends(cs_payout_repo),
    user: dict = Depends(get_current_user),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    with unit_of_work(repo) as db:
        payout, messages = ledger.mark_payout_sent(db, payout_id, payload.provider_reference, _user_id(user))
        result = PayoutResponse.model_validate(payout)
    await _publish(sqs_client, messages)
    return GenericCUDResponse(success_message=f"Payout {payout_id} marked sent", result=result)


@cs_router.post("/payouts/{payout_id}/mark-failed", response_model=GenericCUDResponse)
def cs_mark_payout_failed(
    payout_id: int,
    payload: PayoutMarkFailed,
    repo: PayoutRepository = Depends(cs_payout_repo),
    user: dict = Depends(get_current_user),
):
    with unit_of_work(repo) as db:
        payout = ledger.mark_payout_failed(db, payout_id, payload.reason, _user_id(user), payload.confirm_not_paid)
        result = PayoutResponse.model_validate(payout)
    return GenericCUDResponse(success_message=f"Payout {payout_id} marked failed", result=result)


@cs_router.post("/payouts/{payout_id}/submit", response_model=GenericCUDResponse)
async def cs_submit_payout(
    payout_id: int,
    repo: PayoutRepository = Depends(cs_payout_repo),
    user: dict = Depends(get_current_user),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    """Submit a PENDING remote payout now (normally automatic). PROCESSING / SENT payouts are never resubmitted."""
    payout = repo.get_or_none(payout_id)
    if payout is None:
        raise _not_found("Payout", "PAYOUT_NOT_FOUND")
    if not ledger.needs_remote_submit(payout):
        raise CustomHTTPException(status.HTTP_409_CONFLICT,
                                  f"Payout {payout_id} is {payout.status.value} at {payout.provider}; nothing to submit",
                                  code="PAYOUT_NOT_SUBMITTABLE")
    repo.db.rollback()
    outcome, messages = await asyncio.to_thread(rails.submit_payout, repo.db, payout_id, _user_id(user))
    await _publish(sqs_client, messages)
    result = PayoutResponse.model_validate(_reload_payouts(repo.db, [payout_id])[0])
    return GenericCUDResponse(success_message=f"Payout {payout_id} submitted: {outcome}", result=result)


@cs_router.get("/payout-summary", response_model=PayoutSummaryResponse)
def cs_payout_summary(
    day: Optional[date] = Query(None, description="Local (Africa/Addis_Ababa) day; default today"),
    repo: PayoutRepository = Depends(cs_payout_repo),
):
    """Count / amount per method and status for the day (created, sent, failed) + what is in flight now."""
    return PayoutSummaryResponse(**rails.daily_payout_summary(repo.db, day))


@cs_router.post("/payables/{payable_id}/apply-claim-deductions", response_model=GenericCUDResponse)
def cs_apply_claim_deductions(payable_id: int, repo: TransporterPayableRepository = Depends(cs_payable_repo)):
    """Apply approved claim deductions to the payable and release its claim hold when no claim blocks it."""
    with unit_of_work(repo) as db:
        payable, released = ledger.apply_claim_deductions(db, payable_id)
        result = PayableResponse.model_validate(payable)
    msg = "released from claim hold" if released else "deductions applied"
    return GenericCUDResponse(success_message=f"Payable {payable_id}: {msg}", result=result)


# =============================================================================
# CS: payout accounts (verification, four-eyes)
# =============================================================================
@cs_router.get("/payout-accounts/banks", response_model=List[BankOption])
def cs_list_banks():
    return [BankOption(code=c, name=n) for c, n in ETHIOPIAN_BANK_NAMES.items()]


@cs_router.get("/payout-accounts", response_model=PayoutAccountPaginatedResponse)
def cs_list_payout_accounts(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    status_: Optional[PayoutAccountStatusEnum] = Query(None, alias="status"),
    transporter_id: Optional[int] = Query(None),
    method: Optional[PayoutMethodEnum] = Query(None),
    repo: PayoutAccountRepository = Depends(cs_account_repo),
):
    conds = []
    if status_ is not None:
        conds.append(PayoutAccount.status == status_)
    if transporter_id is not None:
        conds.append(PayoutAccount.organization_id == transporter_id)
    if method is not None:
        conds.append(PayoutAccount.method == method)
    items, total, page, per_page, pages = repo.paginated_where(page, per_page, conds)
    return PayoutAccountPaginatedResponse(items=[PayoutAccountResponse.from_model(a) for a in items],
                                          total=total, page=page, per_page=per_page, pages=pages)


@cs_router.get("/payout-accounts/{account_id}", response_model=PayoutAccountDetailResponse)
def cs_get_payout_account(account_id: int, repo: PayoutAccountRepository = Depends(cs_account_repo)):
    """Full account number / phone, for checking against the bank letter before verifying."""
    account = repo.get_or_none(account_id)
    if account is None:
        raise _not_found("Payout account", "PAYOUT_ACCOUNT_NOT_FOUND")
    return PayoutAccountDetailResponse.from_model(account)


@cs_router.post("/payout-accounts", response_model=GenericCUDResponse, status_code=status.HTTP_201_CREATED)
def cs_create_payout_account(
    payload: PayoutAccountCsCreate,
    repo: PayoutAccountRepository = Depends(cs_account_repo),
    user: dict = Depends(get_current_user),
):
    """CS adds an account for a transporter. Another CS user must verify it (four-eyes)."""
    with unit_of_work(repo) as db:
        account = payout_accounts.create_account(
            db, payload.transporter_id, payload.method, payload.account_holder_name, payload.bank_code,
            payload.account_number, payload.phone, _user_id(user), user.get("role"),
        )
        result = PayoutAccountResponse.from_model(account)
    return GenericCUDResponse(success_message="Payout account added; awaiting verification", result=result)


@cs_router.post("/payout-accounts/{account_id}/verify", response_model=GenericCUDResponse)
def cs_verify_payout_account(
    account_id: int,
    payload: PayoutAccountVerify,
    repo: PayoutAccountRepository = Depends(cs_account_repo),
    user: dict = Depends(get_current_user),
):
    with unit_of_work(repo) as db:
        account = payout_accounts.verify_account(db, account_id, _user_id(user), payload.note)
        result = PayoutAccountResponse.from_model(account)
    return GenericCUDResponse(success_message=f"Payout account {account_id} verified", result=result)


@cs_router.post("/payout-accounts/{account_id}/disable", response_model=GenericCUDResponse)
def cs_disable_payout_account(
    account_id: int,
    payload: PayoutAccountDisable,
    repo: PayoutAccountRepository = Depends(cs_account_repo),
    user: dict = Depends(get_current_user),
):
    with unit_of_work(repo) as db:
        account = payout_accounts.disable_account(db, account_id, _user_id(user), payload.reason)
        result = PayoutAccountResponse.from_model(account)
    return GenericCUDResponse(success_message=f"Payout account {account_id} disabled", result=result)


# =============================================================================
# CS: bank batch files
# =============================================================================
@cs_router.post("/payout-bank-batches", response_model=GenericCUDResponse, status_code=status.HTTP_201_CREATED)
async def cs_create_bank_batch(
    payload: BankBatchCreate,
    repo: PayoutBankBatchRepository = Depends(cs_bank_batch_repo),
    user: dict = Depends(get_current_user),
):
    """
    Put pending bank_file payouts into one upload file; they move to PROCESSING and can never be batched
    again. Download with GET /payout-bank-batches/{id}/file, upload to the bank portal, then
    POST /payout-bank-batches/{id}/mark-sent (or mark payouts individually).
    """
    with unit_of_work(repo) as db:
        batch, failed_ids = rails.create_bank_batch(
            db, _user_id(user), payload.payout_ids, payload.file_format.value if payload.file_format else None
        )
        result = {"batch": BankBatchResponse.model_validate(batch).model_dump(mode="json"),
                  "failed_payout_ids": failed_ids}
    return GenericCUDResponse(success_message=f"Bank batch {batch.batch_reference} created", result=result)


@cs_router.get("/payout-bank-batches", response_model=BankBatchPaginatedResponse)
def cs_list_bank_batches(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    repo: PayoutBankBatchRepository = Depends(cs_bank_batch_repo),
):
    return _paginated(BankBatchPaginatedResponse, BankBatchResponse, repo.paginated_where(page, per_page))


@cs_router.get("/payout-bank-batches/{batch_id}", response_model=BankBatchResponse)
def cs_get_bank_batch(batch_id: int, repo: PayoutBankBatchRepository = Depends(cs_bank_batch_repo)):
    batch = repo.get_or_none(batch_id)
    if batch is None:
        raise _not_found("Bank batch", "BANK_BATCH_NOT_FOUND")
    return BankBatchResponse.model_validate(batch)


@cs_router.get("/payout-bank-batches/{batch_id}/file")
def cs_download_bank_batch(
    batch_id: int,
    repo: PayoutBankBatchRepository = Depends(cs_bank_batch_repo),
    user: dict = Depends(get_current_user),
):
    """The upload file (contains full account numbers: handle as confidential). Every download is recorded."""
    with unit_of_work(repo) as db:
        batch, content, media_type, ext = rails.render_batch_file(db, batch_id, _user_id(user))
        name, downloads, digest = batch.batch_reference, batch.download_count, batch.file_sha256
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f"attachment; filename={name}.{ext}",
            "Cache-Control": "no-store",
            "X-Batch-Sha256": digest,
            "X-Download-Count": str(downloads),  # > 1: make sure the bank has not received it already
        },
    )


@cs_router.post("/payout-bank-batches/{batch_id}/mark-sent", response_model=GenericCUDResponse)
async def cs_mark_bank_batch_sent(
    batch_id: int,
    payload: BankBatchMarkSent,
    repo: PayoutBankBatchRepository = Depends(cs_bank_batch_repo),
    user: dict = Depends(get_current_user),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    """Mark every processing payout of the batch sent with the bank reference (except rows the bank rejected)."""
    with unit_of_work(repo) as db:
        done, messages = rails.mark_bank_batch_sent(
            db, batch_id, payload.provider_reference, _user_id(user), payload.exclude_payout_ids
        )
    await _publish(sqs_client, messages)
    return GenericCUDResponse(success_message=f"{len(done)} payout(s) marked sent", result={"payout_ids": done})


# =============================================================================
# CS: fuel advances
# =============================================================================
@cs_router.get("/fuel-advances", response_model=FuelAdvancePaginatedResponse)
def cs_list_fuel_advances(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    status_: Optional[FuelAdvanceStatusEnum] = Query(None, alias="status"),
    transporter_id: Optional[int] = Query(None),
    ship_item_id: Optional[int] = Query(None),
    repo: FuelAdvanceRepository = Depends(cs_advance_repo),
):
    conds = []
    if status_ is not None:
        conds.append(FuelAdvance.status == status_)
    if transporter_id is not None:
        conds.append(FuelAdvance.organization_id == transporter_id)
    if ship_item_id is not None:
        conds.append(FuelAdvance.ship_item_id == ship_item_id)
    return _paginated(FuelAdvancePaginatedResponse, FuelAdvanceResponse, repo.paginated_where(page, per_page, conds))


@cs_router.post("/fuel-advances/{advance_id}/approve", response_model=GenericCUDResponse)
async def cs_approve_fuel_advance(
    advance_id: int,
    payload: FuelAdvanceApprove,
    repo: FuelAdvanceRepository = Depends(cs_advance_repo),
    user: dict = Depends(get_current_user),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    with unit_of_work(repo) as db:
        adv, messages = ledger.approve_fuel_advance(db, advance_id, _user_id(user), payload.approved_amount)
        result = FuelAdvanceResponse.model_validate(adv)
    await _publish(sqs_client, messages)
    return GenericCUDResponse(success_message=f"Fuel advance {advance_id} approved", result=result)


@cs_router.post("/fuel-advances/{advance_id}/reject", response_model=GenericCUDResponse)
def cs_reject_fuel_advance(
    advance_id: int,
    payload: FuelAdvanceReject,
    repo: FuelAdvanceRepository = Depends(cs_advance_repo),
    user: dict = Depends(get_current_user),
):
    with unit_of_work(repo) as db:
        result = FuelAdvanceResponse.model_validate(
            ledger.reject_fuel_advance(db, advance_id, _user_id(user), payload.reason)
        )
    return GenericCUDResponse(success_message=f"Fuel advance {advance_id} rejected", result=result)


@cs_router.post("/fuel-advances/{advance_id}/disburse", response_model=GenericCUDResponse)
async def cs_disburse_fuel_advance(
    advance_id: int,
    payload: FuelAdvanceDisburse,
    repo: FuelAdvanceRepository = Depends(cs_advance_repo),
    user: dict = Depends(get_current_user),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    """Creates a FUEL_ADVANCE payout. Manual provider: confirm it with /payouts/{id}/mark-sent."""
    with unit_of_work(repo) as db:
        adv, payout, messages = ledger.disburse_fuel_advance(
            db, advance_id, payload.method, _user_id(user), payload.provider, payload.destination,
            payload.destination_note, payload.payout_account_id,
        )
        payout_id, adv_id = payout.id, adv.id
    messages += await _submit_remote(repo.db, [payout], _user_id(user))
    payout = _reload_payouts(repo.db, [payout_id])[0]
    adv = repo.db.get(FuelAdvance, adv_id)
    result = {
        "fuel_advance": FuelAdvanceResponse.model_validate(adv).model_dump(mode="json"),
        "payout": PayoutResponse.model_validate(payout).model_dump(mode="json"),
    }
    await _publish(sqs_client, messages)
    return GenericCUDResponse(success_message=f"Fuel advance {advance_id} disbursement created", result=result)


# =============================================================================
# CS: shipper invoices + credit terms
# =============================================================================
@cs_router.get("/invoices", response_model=InvoicePaginatedResponse)
def cs_list_invoices(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    status_: Optional[ShipperInvoiceStatusEnum] = Query(None, alias="status"),
    shipper_id: Optional[int] = Query(None),
    ship_id: Optional[int] = Query(None),
    repo: ShipperInvoiceRepository = Depends(cs_invoice_repo),
):
    conds = []
    if status_ is not None:
        conds.append(ShipperInvoice.status == status_)
    if shipper_id is not None:
        conds.append(ShipperInvoice.organization_id == shipper_id)
    if ship_id is not None:
        conds.append(ShipperInvoice.ship_id == ship_id)
    return _paginated(InvoicePaginatedResponse, InvoiceResponse, repo.paginated_where(page, per_page, conds))


@cs_router.get("/invoices/{invoice_id}", response_model=InvoiceDetailResponse)
def cs_get_invoice(invoice_id: int, repo: ShipperInvoiceRepository = Depends(cs_invoice_repo)):
    invoice = repo.get_or_none(invoice_id)
    if invoice is None:
        raise _not_found("Invoice", "INVOICE_NOT_FOUND")
    return InvoiceDetailResponse.model_validate(invoice)


@cs_router.get("/invoices/{invoice_id}/pdf")
def cs_invoice_pdf(invoice_id: int, repo: ShipperInvoiceRepository = Depends(cs_invoice_repo)):
    invoice = repo.get_or_none(invoice_id)
    if invoice is None:
        raise _not_found("Invoice", "INVOICE_NOT_FOUND")
    shipper = repo.db.get(Organization, invoice.organization_id)
    return _pdf(render_invoice_pdf(invoice, shipper), f"invoice_{invoice.invoice_number}.pdf")


@cs_router.post("/invoices/{invoice_id}/issue", response_model=GenericCUDResponse)
async def cs_issue_invoice(
    invoice_id: int,
    repo: ShipperInvoiceRepository = Depends(cs_invoice_repo),
    sqs_client: SQSClient = Depends(get_sqs_client),
):
    with unit_of_work(repo) as db:
        invoice, messages = ledger.issue_invoice_by_id(db, invoice_id)
        result = InvoiceResponse.model_validate(invoice)
    await _publish(sqs_client, messages)
    return GenericCUDResponse(success_message=f"Invoice {result.invoice_number} issued", result=result)


@cs_router.post("/invoices/{invoice_id}/mark-paid", response_model=GenericCUDResponse)
def cs_mark_invoice_paid(
    invoice_id: int, payload: InvoiceMarkPaid, repo: ShipperInvoiceRepository = Depends(cs_invoice_repo)
):
    with unit_of_work(repo) as db:
        invoice = ledger.mark_invoice_paid(db, invoice_id, payload.reference, payload.paid_at)
        result = InvoiceResponse.model_validate(invoice)
    return GenericCUDResponse(success_message=f"Invoice {result.invoice_number} marked paid", result=result)


def _credit_terms_response(db, shipper_id: int) -> CreditTermsResponse:
    terms = ledger.get_credit_terms(db, shipper_id)
    outstanding = ledger.get_shipper_exposure(db, shipper_id)
    available = None
    if terms.credit_limit is not None:
        available = max(ledger.q2(terms.credit_limit) - outstanding, Decimal("0.00"))
    return CreditTermsResponse(
        shipper_id=shipper_id,
        credit_days=terms.credit_days,
        credit_limit=terms.credit_limit,
        billing_cycle=terms.billing_cycle,
        outstanding=outstanding,
        available_credit=available,
    )


@cs_router.get("/credit-terms/{shipper_id}", response_model=CreditTermsResponse)
def cs_get_credit_terms(shipper_id: int, repo: ShipperCreditTermsRepository = Depends(cs_terms_repo)):
    return _credit_terms_response(repo.db, shipper_id)


@cs_router.put("/credit-terms/{shipper_id}", response_model=GenericCUDResponse)
def cs_upsert_credit_terms(
    shipper_id: int, payload: CreditTermsUpsert, repo: ShipperCreditTermsRepository = Depends(cs_terms_repo)
):
    with unit_of_work(repo) as db:
        ledger.upsert_credit_terms(
            db, shipper_id, payload.credit_days, payload.credit_limit, payload.billing_cycle, payload.notes
        )
    return GenericCUDResponse(
        success_message=f"Credit terms saved for shipper {shipper_id}",
        result=_credit_terms_response(repo.db, shipper_id),
    )


# =============================================================================
# CS: insurance products, ship insurances, quote acceptances
# =============================================================================
@cs_router.get("/insurance-products", response_model=List[InsuranceProductResponse])
def cs_list_products(
    active: Optional[bool] = Query(None), repo: InsuranceProductRepository = Depends(cs_product_repo)
):
    conds = [InsuranceProduct.active.is_(active)] if active is not None else []
    return [InsuranceProductResponse.model_validate(p) for p in repo.list_where(conds)]


@cs_router.post("/insurance-products", response_model=GenericCUDResponse, status_code=status.HTTP_201_CREATED)
def cs_create_product(payload: InsuranceProductCreate, repo: InsuranceProductRepository = Depends(cs_product_repo)):
    product = repo.create(payload.model_dump())
    return GenericCUDResponse(success_message="Insurance product created", result=InsuranceProductResponse.model_validate(product))


@cs_router.patch("/insurance-products/{product_id}", response_model=GenericCUDResponse)
def cs_update_product(
    product_id: int, payload: InsuranceProductUpdate, repo: InsuranceProductRepository = Depends(cs_product_repo)
):
    if repo.get_or_none(product_id) is None:
        raise _not_found("Insurance product", "INSURANCE_PRODUCT_NOT_FOUND")
    product = repo.update(product_id, payload.model_dump(exclude_unset=True))
    return GenericCUDResponse(success_message="Insurance product updated", result=InsuranceProductResponse.model_validate(product))


@cs_router.get("/ship-insurances", response_model=ShipInsurancePaginatedResponse)
def cs_list_ship_insurances(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    status_: Optional[ShipInsuranceStatusEnum] = Query(None, alias="status"),
    ship_id: Optional[int] = Query(None),
    shipper_id: Optional[int] = Query(None),
    repo: ShipInsuranceRepository = Depends(cs_ship_insurance_repo),
):
    conds = []
    if status_ is not None:
        conds.append(ShipInsurance.status == status_)
    if ship_id is not None:
        conds.append(ShipInsurance.ship_id == ship_id)
    if shipper_id is not None:
        conds.append(ShipInsurance.organization_id == shipper_id)
    return _paginated(
        ShipInsurancePaginatedResponse, ShipInsuranceResponse, repo.paginated_where(page, per_page, conds)
    )


@cs_router.patch("/ship-insurances/{ship_insurance_id}", response_model=GenericCUDResponse)
def cs_update_ship_insurance(
    ship_insurance_id: int,
    payload: ShipInsurancePolicyUpdate,
    repo: ShipInsuranceRepository = Depends(cs_ship_insurance_repo),
):
    with unit_of_work(repo):
        ins = repo.get_for_update(ship_insurance_id)
        if ins is None:
            raise _not_found("Ship insurance", "SHIP_INSURANCE_NOT_FOUND")
        if ins.status == ShipInsuranceStatusEnum.CANCELLED:
            raise CustomHTTPException(status.HTTP_409_CONFLICT, "Insurance is cancelled", code="INSURANCE_CANCELLED")
        if payload.policy_number is not None:
            ins.policy_number = payload.policy_number
        if payload.status is not None:
            if not (ins.status == ShipInsuranceStatusEnum.ACTIVE and payload.status == ShipInsuranceStatusEnum.CLAIMED):
                raise CustomHTTPException(
                    status.HTTP_400_BAD_REQUEST, "Only ACTIVE -> CLAIMED is allowed", code="INVALID_INSURANCE_STATUS"
                )
            ins.status = payload.status
        repo.db.flush()
        result = ShipInsuranceResponse.model_validate(ins)
    return GenericCUDResponse(success_message="Ship insurance updated", result=result)


@cs_router.get("/quote-acceptances", response_model=List[QuoteAcceptanceResponse])
def cs_list_quote_acceptances(ship_id: int = Query(...), repo: QuoteAcceptanceRepository = Depends(cs_acceptance_repo)):
    rows = repo.list_where([QuoteAcceptance.ship_id == ship_id])
    return [QuoteAcceptanceResponse.model_validate(r) for r in rows]


# =============================================================================
# Transporter
# =============================================================================
def _range_dt(d_from: Optional[datetime], d_to: Optional[datetime]):
    if d_from is not None and d_from.tzinfo is None:
        d_from = d_from.replace(tzinfo=timezone.utc)
    if d_to is not None and d_to.tzinfo is None:
        d_to = d_to.replace(tzinfo=timezone.utc)
    return d_from, d_to


@transporter_router.get("/statement", response_model=StatementResponse)
def transporter_statement(
    date_from: Optional[datetime] = Query(None),
    date_to: Optional[datetime] = Query(None),
    organization_id: int = Depends(get_current_user_tenant),
    repo: TransporterPayableRepository = Depends(tenant_payable_repo),
):
    date_from, date_to = _range_dt(date_from, date_to)
    st = ledger.build_transporter_statement(repo.db, organization_id, date_from, date_to)
    return StatementResponse(
        transporter_id=organization_id,
        date_from=date_from,
        date_to=date_to,
        totals=st.totals,
        payables=[PayableResponse.model_validate(p) for p in st.payables],
        fuel_advances=[FuelAdvanceResponse.model_validate(a) for a in st.fuel_advances],
        payouts=[PayoutResponse.model_validate(p) for p in st.payouts],
        next_payout=NextPayoutEstimate(**rails.next_payout_estimate(repo.db, organization_id)),
    )


@transporter_router.get("/statement/pdf")
def transporter_statement_pdf(
    date_from: Optional[datetime] = Query(None),
    date_to: Optional[datetime] = Query(None),
    organization_id: int = Depends(get_current_user_tenant),
    repo: TransporterPayableRepository = Depends(tenant_payable_repo),
):
    date_from, date_to = _range_dt(date_from, date_to)
    st = ledger.build_transporter_statement(repo.db, organization_id, date_from, date_to)
    transporter = repo.db.get(Organization, organization_id)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return _pdf(render_statement_pdf(st, transporter, date_from, date_to), f"statement_{organization_id}_{stamp}.pdf")


@transporter_router.get("/payout-accounts/banks", response_model=List[BankOption])
def transporter_list_banks():
    return [BankOption(code=c, name=n) for c, n in ETHIOPIAN_BANK_NAMES.items()]


@transporter_router.get("/payout-accounts", response_model=List[PayoutAccountResponse])
def transporter_list_payout_accounts(
    include_disabled: bool = Query(False),
    repo: PayoutAccountRepository = Depends(tenant_account_repo),
):
    conds = [] if include_disabled else [PayoutAccount.status != PayoutAccountStatusEnum.DISABLED]
    return [PayoutAccountResponse.from_model(a)
            for a in repo.list_where(conds, order_by=PayoutAccount.id.desc())]


@transporter_router.post("/payout-accounts", response_model=GenericCUDResponse, status_code=status.HTTP_201_CREATED)
def transporter_add_payout_account(
    payload: PayoutAccountCreate,
    organization_id: int = Depends(get_current_user_tenant),
    repo: PayoutAccountRepository = Depends(tenant_account_repo),
    user: dict = Depends(get_current_user),
):
    """New accounts are pending until CS verifies them; only verified accounts receive payouts."""
    with unit_of_work(repo) as db:
        account = payout_accounts.create_account(
            db, organization_id, payload.method, payload.account_holder_name, payload.bank_code,
            payload.account_number, payload.phone, _user_id(user), user.get("role"),
        )
        result = PayoutAccountResponse.from_model(account)
    return GenericCUDResponse(success_message="Payout account added; awaiting verification", result=result)


@transporter_router.post("/payout-accounts/{account_id}/disable", response_model=GenericCUDResponse)
def transporter_disable_payout_account(
    account_id: int,
    payload: PayoutAccountDisable,
    organization_id: int = Depends(get_current_user_tenant),
    repo: PayoutAccountRepository = Depends(tenant_account_repo),
    user: dict = Depends(get_current_user),
):
    with unit_of_work(repo) as db:
        account = payout_accounts.disable_account(db, account_id, _user_id(user), payload.reason, organization_id)
        result = PayoutAccountResponse.from_model(account)
    return GenericCUDResponse(success_message=f"Payout account {account_id} disabled", result=result)


@transporter_router.post("/payout-accounts/{account_id}/set-default", response_model=GenericCUDResponse)
def transporter_set_default_payout_account(
    account_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    repo: PayoutAccountRepository = Depends(tenant_account_repo),
):
    with unit_of_work(repo) as db:
        account = payout_accounts.set_default_account(db, account_id, organization_id)
        result = PayoutAccountResponse.from_model(account)
    return GenericCUDResponse(success_message=f"Payout account {account_id} is now the default", result=result)


@transporter_router.get("/payables", response_model=PayablePaginatedResponse)
def transporter_list_payables(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    status_: Optional[PayableStatusEnum] = Query(None, alias="status"),
    repo: TransporterPayableRepository = Depends(tenant_payable_repo),
):
    conds = [TransporterPayable.status == status_] if status_ is not None else []
    return _paginated(PayablePaginatedResponse, PayableResponse, repo.paginated_where(page, per_page, conds))


@transporter_router.get("/payouts", response_model=PayoutPaginatedResponse)
def transporter_list_payouts(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    repo: PayoutRepository = Depends(tenant_payout_repo),
):
    return _paginated(PayoutPaginatedResponse, PayoutResponse, repo.paginated_where(page, per_page))


@transporter_router.get("/fuel-advances", response_model=FuelAdvancePaginatedResponse)
def transporter_list_fuel_advances(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    status_: Optional[FuelAdvanceStatusEnum] = Query(None, alias="status"),
    repo: FuelAdvanceRepository = Depends(tenant_advance_repo),
):
    conds = [FuelAdvance.status == status_] if status_ is not None else []
    return _paginated(FuelAdvancePaginatedResponse, FuelAdvanceResponse, repo.paginated_where(page, per_page, conds))


@transporter_router.get("/fuel-advances/allowance/{ship_item_id}", response_model=FuelAdvanceAllowanceResponse)
def transporter_fuel_advance_allowance(
    ship_item_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    repo: FuelAdvanceRepository = Depends(tenant_advance_repo),
):
    a = ledger.fuel_advance_allowance_for_transporter(repo.db, ship_item_id, organization_id)
    return FuelAdvanceAllowanceResponse(**a.__dict__)


@transporter_router.post("/fuel-advances", response_model=GenericCUDResponse, status_code=status.HTTP_201_CREATED)
def transporter_request_fuel_advance(
    payload: FuelAdvanceCreate,
    organization_id: int = Depends(get_current_user_tenant),
    user: dict = Depends(get_current_user),
    repo: FuelAdvanceRepository = Depends(tenant_advance_repo),
):
    with unit_of_work(repo) as db:
        adv = ledger.request_fuel_advance(
            db, organization_id, payload.ship_item_id, payload.amount, payload.reason, _user_id(user)
        )
        result = FuelAdvanceResponse.model_validate(adv)
    return GenericCUDResponse(success_message="Fuel advance requested", result=result)


# =============================================================================
# Shipper
# =============================================================================
@shipper_router.get("/invoices", response_model=InvoicePaginatedResponse)
def shipper_list_invoices(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    status_: Optional[ShipperInvoiceStatusEnum] = Query(None, alias="status"),
    repo: ShipperInvoiceRepository = Depends(tenant_invoice_repo),
):
    conds = [ShipperInvoice.status == status_] if status_ is not None else []
    return _paginated(InvoicePaginatedResponse, InvoiceResponse, repo.paginated_where(page, per_page, conds))


@shipper_router.get("/invoices/{invoice_id}", response_model=InvoiceDetailResponse)
def shipper_get_invoice(invoice_id: int, repo: ShipperInvoiceRepository = Depends(tenant_invoice_repo)):
    invoice = repo.get_or_none(invoice_id)  # tenant scoped: other shippers' invoices -> 404
    if invoice is None:
        raise _not_found("Invoice", "INVOICE_NOT_FOUND")
    return InvoiceDetailResponse.model_validate(invoice)


@shipper_router.get("/invoices/{invoice_id}/pdf")
def shipper_invoice_pdf(
    invoice_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    repo: ShipperInvoiceRepository = Depends(tenant_invoice_repo),
):
    invoice = repo.get_or_none(invoice_id)
    if invoice is None or invoice.organization_id != organization_id:
        raise _not_found("Invoice", "INVOICE_NOT_FOUND")
    shipper = repo.db.get(Organization, organization_id)
    return _pdf(render_invoice_pdf(invoice, shipper), f"invoice_{invoice.invoice_number}.pdf")


@shipper_router.get("/credit-terms", response_model=CreditTermsResponse)
def shipper_credit_terms(
    organization_id: int = Depends(get_current_user_tenant),
    repo: ShipperInvoiceRepository = Depends(tenant_invoice_repo),
):
    return _credit_terms_response(repo.db, organization_id)


@shipper_router.get("/insurance-products", response_model=List[InsuranceProductResponse])
def shipper_list_products(repo: InsuranceProductRepository = Depends(shipper_product_repo)):
    return [InsuranceProductResponse.model_validate(p) for p in repo.list_where([InsuranceProduct.active.is_(True)])]


@shipper_router.get("/ships/{ship_id}/insurance/quote", response_model=InsuranceQuoteResponse)
def shipper_insurance_quote(
    ship_id: int,
    product_id: int = Query(...),
    declared_value: Decimal = Query(..., gt=0),
    organization_id: int = Depends(get_current_user_tenant),
    repo: ShipInsuranceRepository = Depends(tenant_ship_insurance_repo),
):
    quotes.get_shipper_ship(repo.db, ship_id, organization_id)
    product = quotes.get_active_product(repo.db, product_id)
    premium = quotes.compute_premium(product, declared_value)
    return InsuranceQuoteResponse(
        ship_id=ship_id,
        product_id=product.id,
        product_name=product.name,
        insurer_name=product.insurer_name,
        declared_value=ledger.q2(declared_value),
        rate_percent=product.rate_percent,
        premium=premium,
        currency=product.currency,
    )


@shipper_router.get("/ships/{ship_id}/insurance", response_model=Optional[ShipInsuranceResponse])
def shipper_get_ship_insurance(
    ship_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    repo: ShipInsuranceRepository = Depends(tenant_ship_insurance_repo),
):
    quotes.get_shipper_ship(repo.db, ship_id, organization_id)
    ins = quotes.get_open_ship_insurance(repo.db, ship_id)
    return ShipInsuranceResponse.model_validate(ins) if ins else None


@shipper_router.post("/ships/{ship_id}/insurance", response_model=GenericCUDResponse, status_code=status.HTTP_201_CREATED)
def shipper_opt_in_insurance(
    ship_id: int,
    payload: ShipInsuranceCreate,
    organization_id: int = Depends(get_current_user_tenant),
    user: dict = Depends(get_current_user),
    repo: ShipInsuranceRepository = Depends(tenant_ship_insurance_repo),
):
    with unit_of_work(repo) as db:
        ins = quotes.opt_in_insurance(
            db, ship_id, organization_id, payload.product_id, payload.declared_value, _user_id(user)
        )
        result = ShipInsuranceResponse.model_validate(ins)
    return GenericCUDResponse(success_message="Insurance added to the quote", result=result)


@shipper_router.delete("/ships/{ship_id}/insurance", response_model=GenericCUDResponse)
def shipper_cancel_insurance(
    ship_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    repo: ShipInsuranceRepository = Depends(tenant_ship_insurance_repo),
):
    with unit_of_work(repo) as db:
        result = ShipInsuranceResponse.model_validate(quotes.cancel_insurance(db, ship_id, organization_id))
    return GenericCUDResponse(success_message="Insurance removed from the quote", result=result)


@shipper_router.get("/ships/{ship_id}/quote", response_model=QuoteResponse)
def shipper_get_quote(
    ship_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    repo: ShipInsuranceRepository = Depends(tenant_ship_insurance_repo),
):
    q = quotes.get_shipper_quote(repo.db, ship_id, organization_id)
    return QuoteResponse(
        quote_reference=q["snapshot"]["quote_reference"],
        document_hash=q["document_hash"],
        valid_until=q["valid_until"],
        snapshot=q["snapshot"],
    )


@shipper_router.get("/ships/{ship_id}/quote/pdf")
def shipper_quote_pdf(
    ship_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    repo: ShipInsuranceRepository = Depends(tenant_ship_insurance_repo),
):
    q = quotes.get_shipper_quote(repo.db, ship_id, organization_id)
    shipper = repo.db.get(Organization, organization_id)
    return _pdf(render_quote_pdf(q, shipper), f"quote_{q['ship'].tracking_number}.pdf")


@shipper_router.get("/ships/{ship_id}/quote-acceptances", response_model=List[QuoteAcceptanceResponse])
def shipper_quote_acceptances(
    ship_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    repo: QuoteAcceptanceRepository = Depends(get_tenant_aware_repository(QuoteAcceptanceRepository)),
):
    quotes.get_shipper_ship(repo.db, ship_id, organization_id)
    return [QuoteAcceptanceResponse.model_validate(r) for r in repo.list_where([QuoteAcceptance.ship_id == ship_id])]
