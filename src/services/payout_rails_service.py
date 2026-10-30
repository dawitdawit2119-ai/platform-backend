"""
Payout rails: remote submission, reconciliation, signed provider callbacks, bank batch files and
payout reporting. Builds on settlement_service (which owns payouts / payables state changes).

Never double-pay
- A remote payout is moved PENDING -> PROCESSING and COMMITTED before the provider is called. Only a
  PENDING payout is ever submitted, so a crash, retry, double click or concurrent job can never send it
  twice. Our payout reference is the provider's merchant order id (idempotency key).
- Ambiguous outcomes (timeout, 5xx, unknown status) leave the payout PROCESSING. Reconciliation
  queries the provider; signed callbacks resolve it; CS can resolve it explicitly.
- Every state change locks the payout row (SELECT ... FOR UPDATE) and re-checks its state.

Transactions: submit_payout(s) and run_payout_reconciliation COMMIT (they must, around the network
call). process_callback, create_bank_batch, mark_bank_batch_sent and the reports only flush; the caller
commits.
"""
from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from decimal import Decimal
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from src.core.exceptions import CustomHTTPException
from src.core.settings.finance_settings import finance_settings
from src.domain.enums.finance import (
    BankBatchFormatEnum,
    PayableStatusEnum,
    PayoutMethodEnum,
    PayoutStatusEnum,
    ProviderEventResultEnum,
)
from src.models.finance import (
    FuelAdvance,
    Payout,
    PayoutBankBatch,
    PayoutProviderEvent,
    TransporterPayable,
)
from src.services import payout_account_service as accounts
from src.services import settlement_service as ledger
from src.services.payout_bank_file import BankFileHeader, BankFileRow, parse_format, render_bank_file, sha256_hex
from src.services.payout_providers import (
    CallbackVerificationError,
    PayoutResult,
    ProviderConfigurationError,
    get_provider_by_name,
)

REMOTE_PROVIDER_NAMES = ("telebirr", "cbe_birr", "telebirr_sim", "cbe_birr_sim")
EVENT_PAYOUT_STUCK = "payout_stuck"
EVENT_PAYOUT_CALLBACK_CONFLICT = "payout_callback_conflict"


def _log():
    from src.core.app_logging import logger

    return logger


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class _PayoutSnapshot:
    """What a provider needs, detached from the session (safe to use after commit)."""

    id: int
    reference: str
    amount: Decimal
    currency: str
    method: PayoutMethodEnum
    provider: str


def _snapshot(p: Payout) -> _PayoutSnapshot:
    return _PayoutSnapshot(p.id, p.reference, p.amount, p.currency, p.method, p.provider)


# ---------------------------------------------------------------------------
# Remote submission
# ---------------------------------------------------------------------------
def _apply_result(db: Session, payout_id: int, result: PayoutResult, user_id: Optional[int],
                  now: datetime, from_query: bool = False) -> Tuple[str, List[Dict[str, Any]]]:
    """Lock, re-check PROCESSING, apply a provider result. Flushes only. Returns (outcome, messages)."""
    payout = ledger._lock(db, Payout, payout_id)
    if payout is None or payout.status != PayoutStatusEnum.PROCESSING:
        return "skipped", []
    if result.provider_status:
        payout.provider_status = result.provider_status[:100]
    if result.provider_reference:
        payout.provider_reference = result.provider_reference[:255]
    if from_query:
        payout.last_status_check_at = now
        payout.status_check_count = (payout.status_check_count or 0) + 1
    if result.status == PayoutStatusEnum.SENT:
        return "sent", ledger._finalize_sent(db, payout, result.provider_reference, user_id)
    if result.status == PayoutStatusEnum.FAILED:
        ledger._finalize_failed(db, payout, result.failure_reason or "Provider reported failure", user_id)
        return "failed", []
    if from_query and not result.found:
        started = ledger._as_aware(payout.processing_started_at or payout.created_at)
        if now - started >= timedelta(minutes=finance_settings.payout_reconcile_not_found_fail_minutes):
            # The provider never received the order (e.g. crash between commit and HTTP call).
            ledger._finalize_failed(db, payout, "Provider has no record of this payout", user_id)
            return "failed", []
    db.flush()
    return "processing", []


def submit_payout(db: Session, payout_id: int, user_id: Optional[int] = None,
                  now: Optional[datetime] = None) -> Tuple[str, List[Dict[str, Any]]]:
    """
    Hand one PENDING remote payout to its provider. COMMITS twice:
      1. lock, check PENDING, set PROCESSING, commit   <- after this it can never be submitted again
      2. provider call (no DB locks held)
      3. lock, check still PROCESSING, apply result, commit
    Returns (outcome, notification messages).
    """
    now = now or utcnow()
    payout = ledger._lock(db, Payout, payout_id)
    if payout is None or payout.status != PayoutStatusEnum.PENDING:
        db.rollback()
        return "skipped", []
    try:
        provider = get_provider_by_name(payout.provider)
    except ProviderConfigurationError as exc:
        db.rollback()
        _log().error(f"payout {payout.reference}: provider unavailable ({exc})")
        return "provider_unavailable", []
    if not provider.is_remote:
        db.rollback()
        return "skipped", []
    try:
        destination = accounts.destination_for_payout(db, payout)
    except accounts.DestinationUnavailable as exc:
        ledger._finalize_failed(db, payout, str(exc), user_id)
        db.commit()
        return "failed", []
    if destination is None:
        ledger._finalize_failed(db, payout, "No payout destination", user_id)
        db.commit()
        return "failed", []

    payout.status = PayoutStatusEnum.PROCESSING
    payout.processing_started_at = now
    payout.submit_attempts = (payout.submit_attempts or 0) + 1
    payout.provider_status = "submitting"
    snap = _snapshot(payout)
    db.commit()

    try:
        result = provider.send(snap, destination)
    except Exception as exc:  # never let an unexpected provider bug mark anything failed
        _log().error(f"payout {snap.reference}: provider {snap.provider} raised {type(exc).__name__}; left processing")
        result = PayoutResult(PayoutStatusEnum.PROCESSING, provider_status="send_exception")

    try:
        outcome, messages = _apply_result(db, snap.id, result, user_id, now)
        db.commit()
    except Exception:
        db.rollback()
        _log().exception(f"payout {snap.reference}: could not record provider result; reconciliation will retry")
        return "processing", []
    _log().info(f"payout {snap.reference}: submitted to {snap.provider} -> {outcome}")
    return outcome, messages


def submit_payouts(db: Session, payout_ids: Sequence[int], user_id: Optional[int] = None) -> Tuple[Dict[str, str], List[Dict[str, Any]]]:
    """Submit several payouts (each in its own transactions). One failure does not stop the rest."""
    outcomes: Dict[str, str] = {}
    messages: List[Dict[str, Any]] = []
    for pid in payout_ids:
        try:
            outcome, msgs = submit_payout(db, pid, user_id)
        except Exception:
            db.rollback()
            _log().exception(f"payout {pid}: submit failed")
            outcome, msgs = "error", []
        outcomes[str(pid)] = outcome
        messages.extend(msgs)
    return outcomes, messages


def payouts_needing_submit(payouts: Sequence[Payout]) -> List[int]:
    return [p.id for p in payouts if ledger.needs_remote_submit(p)]


# ---------------------------------------------------------------------------
# Reconciliation job (every 15 min)
# ---------------------------------------------------------------------------
def _ops_message(event: str, context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    return ledger._notify_ops(event, context)


def run_payout_reconciliation(db: Session, now: Optional[datetime] = None) -> Tuple[Dict[str, int], List[Dict[str, Any]]]:
    """
    1. Submit remote payouts still PENDING after N minutes (created but never handed over).
    2. Query providers for payouts PROCESSING longer than FINANCE_PAYOUT_RECONCILE_AFTER_MINUTES and
       apply the answer (sent / failed / still processing; "not found" for long enough -> failed).
    3. Alert ops once for payouts PROCESSING longer than FINANCE_PAYOUT_STUCK_ALERT_HOURS (any provider,
       including bank batch files).
    Commits per payout. Returns (counts, messages).
    """
    now = now or utcnow()
    cfg = finance_settings
    counts = {"submitted": 0, "checked": 0, "sent": 0, "failed": 0, "still_processing": 0, "stuck_alerts": 0}
    messages: List[Dict[str, Any]] = []

    pending_ids = list(db.scalars(
        select(Payout.id).where(
            Payout.deleted.is_(False),
            Payout.status == PayoutStatusEnum.PENDING,
            Payout.provider.in_(REMOTE_PROVIDER_NAMES),
            Payout.created_at < now - timedelta(minutes=cfg.payout_reconcile_submit_pending_after_minutes),
        ).order_by(Payout.id).limit(cfg.payout_reconcile_batch_size)
    ).all())
    db.rollback()  # end the read transaction
    for pid in pending_ids:
        try:
            outcome, msgs = submit_payout(db, pid, None, now)
        except Exception:
            db.rollback()
            _log().exception(f"reconcile_payouts: submit of payout {pid} failed")
            continue
        counts["submitted"] += 1
        if outcome in ("sent", "failed"):
            counts[outcome] += 1
        messages.extend(msgs)

    processing = list(db.scalars(
        select(Payout).where(
            Payout.deleted.is_(False),
            Payout.status == PayoutStatusEnum.PROCESSING,
            Payout.provider.in_(REMOTE_PROVIDER_NAMES),
            Payout.processing_started_at < now - timedelta(minutes=cfg.payout_reconcile_after_minutes),
            (Payout.last_status_check_at.is_(None))
            | (Payout.last_status_check_at < now - timedelta(minutes=cfg.payout_reconcile_recheck_minutes)),
        ).order_by(Payout.processing_started_at).limit(cfg.payout_reconcile_batch_size)
    ).all())
    snaps = [_snapshot(p) for p in processing]
    db.rollback()
    for snap in snaps:
        try:
            provider = get_provider_by_name(snap.provider)
        except ProviderConfigurationError as exc:
            _log().error(f"reconcile_payouts: payout {snap.reference}: {exc}")
            continue
        if not provider.supports_status_query:
            continue
        try:
            result = provider.query_status(snap)
        except Exception as exc:
            _log().error(f"reconcile_payouts: payout {snap.reference}: query raised {type(exc).__name__}")
            continue
        try:
            outcome, msgs = _apply_result(db, snap.id, result, None, now, from_query=True)
            db.commit()
        except Exception:
            db.rollback()
            _log().exception(f"reconcile_payouts: payout {snap.reference}: could not apply result")
            continue
        counts["checked"] += 1
        if outcome == "sent":
            counts["sent"] += 1
        elif outcome == "failed":
            counts["failed"] += 1
        elif outcome == "processing":
            counts["still_processing"] += 1
        messages.extend(msgs)

    stuck = list(db.scalars(
        select(Payout).where(
            Payout.deleted.is_(False),
            Payout.status == PayoutStatusEnum.PROCESSING,
            Payout.processing_started_at < now - timedelta(hours=cfg.payout_stuck_alert_hours),
            Payout.stuck_alerted_at.is_(None),
        ).with_for_update(skip_locked=True).limit(cfg.payout_reconcile_batch_size)
    ).all())
    for p in stuck:
        p.stuck_alerted_at = now
        counts["stuck_alerts"] += 1
        msg = _ops_message(EVENT_PAYOUT_STUCK, {
            "payout_id": p.id,
            "payout_reference": p.reference,
            "provider": p.provider,
            "method": p.method.value,
            "amount": f"{p.amount:.2f}",
            "currency": p.currency,
            "processing_since": ledger._as_aware(p.processing_started_at).isoformat() if p.processing_started_at else None,
            "bank_batch_id": p.bank_batch_id,
        })
        if msg:
            messages.append(msg)
    db.commit()
    return counts, messages


# ---------------------------------------------------------------------------
# Signed provider callbacks
# ---------------------------------------------------------------------------
@dataclass
class CallbackOutcome:
    http_status: int
    body: Dict[str, Any]
    messages: List[Dict[str, Any]]


def process_callback(db: Session, provider_name: str, headers: Mapping[str, str], body: bytes,
                     now: Optional[datetime] = None) -> CallbackOutcome:
    """
    Verify signature -> replay window -> nonce (unique insert) -> apply to the payout. Flushes only;
    the caller commits. Duplicates and already-applied events return 200 so the provider stops retrying.
    """
    now = now or utcnow()
    cfg = finance_settings
    name = (provider_name or "").lower()
    if name not in REMOTE_PROVIDER_NAMES:
        return CallbackOutcome(404, {"detail": "Not Found"}, [])
    if len(body) > cfg.payout_callback_max_bytes:
        return CallbackOutcome(413, {"detail": "Payload too large"}, [])
    try:
        provider = get_provider_by_name(name)
        if not provider.supports_callbacks:
            return CallbackOutcome(404, {"detail": "Not Found"}, [])
        event = provider.parse_callback(headers, body)
    except ProviderConfigurationError:
        return CallbackOutcome(404, {"detail": "Not Found"}, [])
    except CallbackVerificationError as exc:
        _log().warning(f"payout callback from {name} rejected: {exc}")
        return CallbackOutcome(401, {"detail": "Invalid signature"}, [])

    if event.timestamp is None:
        _log().warning(f"payout callback from {name} rejected: no timestamp")
        return CallbackOutcome(401, {"detail": "Missing timestamp"}, [])
    if abs((now - event.timestamp).total_seconds()) > cfg.payout_callback_max_age_minutes * 60:
        _log().warning(f"payout callback from {name} rejected: timestamp outside the replay window")
        return CallbackOutcome(401, {"detail": "Stale callback"}, [])

    record = PayoutProviderEvent(
        provider=name,
        nonce=event.nonce,
        event_timestamp=event.timestamp,
        payout_reference=(event.payout_reference or "")[:64],
        provider_reference=(event.provider_reference or None) and event.provider_reference[:255],
        reported_status=event.status.value,
        result=ProviderEventResultEnum.NO_CHANGE,
        body_sha256=hashlib.sha256(body).hexdigest(),
    )
    try:
        with db.begin_nested():
            db.add(record)
            db.flush()
    except IntegrityError:
        return CallbackOutcome(200, {"status": "duplicate"}, [])

    payout = db.scalars(
        select(Payout).where(Payout.reference == event.payout_reference, Payout.deleted.is_(False))
        .with_for_update().execution_options(populate_existing=True)
    ).one_or_none()
    if payout is None or payout.provider != name:
        record.result = ProviderEventResultEnum.UNKNOWN_PAYOUT
        record.detail = "No payout with this reference for this provider"
        db.flush()
        _log().warning(f"payout callback from {name}: unknown reference")
        return CallbackOutcome(200, {"status": record.result.value}, [])

    record.payout_id = payout.id
    messages: List[Dict[str, Any]] = []
    in_flight = payout.status in ledger.IN_FLIGHT_PAYOUT_STATUSES
    if event.provider_status:
        payout.provider_status = event.provider_status[:100]
    if event.status == PayoutStatusEnum.SENT:
        if in_flight:
            messages = ledger._finalize_sent(db, payout, event.provider_reference, None)
            record.result = ProviderEventResultEnum.APPLIED
        elif payout.status == PayoutStatusEnum.SENT:
            record.result = ProviderEventResultEnum.NO_CHANGE
        else:
            record.result = ProviderEventResultEnum.CONFLICT
            record.detail = "Provider reports success for a payout marked failed (payables were released)"
    elif event.status == PayoutStatusEnum.FAILED:
        if in_flight:
            ledger._finalize_failed(db, payout, event.failure_reason or "Provider reported failure", None)
            record.result = ProviderEventResultEnum.APPLIED
        elif payout.status == PayoutStatusEnum.FAILED:
            record.result = ProviderEventResultEnum.NO_CHANGE
        else:
            record.result = ProviderEventResultEnum.CONFLICT
            record.detail = "Provider reports failure for a payout marked sent"
    else:
        record.result = ProviderEventResultEnum.NO_CHANGE

    if record.result == ProviderEventResultEnum.CONFLICT:
        _log().error(f"payout {payout.reference}: callback conflict ({record.detail})")
        msg = _ops_message(EVENT_PAYOUT_CALLBACK_CONFLICT, {
            "payout_id": payout.id, "payout_reference": payout.reference, "provider": name,
            "payout_status": payout.status.value, "reported_status": event.status.value, "detail": record.detail,
        })
        if msg:
            messages.append(msg)
    db.flush()
    return CallbackOutcome(200, {"status": record.result.value}, messages)


# ---------------------------------------------------------------------------
# Bank batch files
# ---------------------------------------------------------------------------
def _bank_rows(db: Session, payouts: Sequence[Payout]) -> Tuple[List[BankFileRow], List[Tuple[Payout, str]]]:
    rows: List[BankFileRow] = []
    unusable: List[Tuple[Payout, str]] = []
    for p in payouts:
        try:
            dest = accounts.destination_for_payout(db, p)
        except accounts.DestinationUnavailable as exc:
            unusable.append((p, str(exc)))
            continue
        if dest is None or not dest.account_number or not dest.bank_code:
            unusable.append((p, "Payout has no bank account destination"))
            continue
        rows.append(BankFileRow(
            seq=len(rows) + 1,
            payout_reference=p.reference,
            beneficiary_name=dest.account_holder_name or "",
            beneficiary_bank_code=dest.bank_code,
            beneficiary_bank_name=dest.bank_name or "",
            beneficiary_account=dest.account_number,
            amount=ledger.q2(p.amount),
            currency=p.currency,
            narration=f"{finance_settings.bank_batch_narration} {p.reference}"[:60],
        ))
    return rows, unusable


def _header(batch: PayoutBankBatch) -> BankFileHeader:
    return BankFileHeader(
        batch_reference=batch.batch_reference,
        generated_at=ledger._as_aware(batch.generated_at),
        debit_account=finance_settings.bank_batch_debit_account.get_secret_value(),
        debit_bank=batch.debit_bank or "",
        currency=batch.currency,
    )


def create_bank_batch(
    db: Session, user_id: Optional[int], payout_ids: Optional[List[int]] = None, file_format: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Tuple[PayoutBankBatch, List[int]]:
    """
    Put PENDING bank_file payouts into one batch file and move them to PROCESSING (they can never be
    batched or submitted again). Payouts whose account was disabled meanwhile are failed (payables
    released). Returns (batch, failed_payout_ids). Flushes only.
    """
    now = now or utcnow()
    cfg = finance_settings
    stmt = (
        select(Payout)
        .where(
            Payout.deleted.is_(False),
            Payout.status == PayoutStatusEnum.PENDING,
            Payout.provider == "bank_file",
            Payout.method == PayoutMethodEnum.BANK_TRANSFER,
            Payout.bank_batch_id.is_(None),
        )
        .order_by(Payout.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if payout_ids:
        stmt = stmt.where(Payout.id.in_(sorted(set(payout_ids))))
    payouts = list(db.scalars(stmt.limit(cfg.bank_batch_max_payouts)).all())
    if payout_ids:
        missing = sorted(set(payout_ids) - {p.id for p in payouts})
        if missing:
            raise CustomHTTPException(status.HTTP_409_CONFLICT,
                                      f"Payouts not pending bank_file payouts (or already batched): {missing}",
                                      code="PAYOUT_NOT_BATCHABLE")
    if not payouts:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "No pending bank transfer payouts to batch",
                                  code="NOTHING_TO_BATCH")
    currencies = {p.currency for p in payouts}
    if len(currencies) > 1:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "A batch must be in a single currency",
                                  code="BATCH_MIXED_CURRENCY")

    rows, unusable = _bank_rows(db, payouts)
    failed_ids = []
    for p, reason in unusable:
        ledger._finalize_failed(db, p, reason, user_id)
        failed_ids.append(p.id)
    if not rows:
        db.flush()
        raise CustomHTTPException(status.HTTP_409_CONFLICT,
                                  f"No payable destination in the selected payouts (failed: {failed_ids})",
                                  code="NOTHING_TO_BATCH")
    by_ref = {p.reference: p for p in payouts}
    included = [by_ref[r.payout_reference] for r in rows]

    batch = PayoutBankBatch(
        batch_reference=f"BB-{now.strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(2).upper()}",
        file_format=parse_format(file_format or cfg.bank_batch_format),
        debit_bank=cfg.bank_batch_debit_bank,
        currency=currencies.pop(),
        payout_count=len(rows),
        total_amount=ledger.q2(sum((r.amount for r in rows), Decimal("0"))),
        payout_ids=[p.id for p in included],
        generated_at=now,
        generated_by_user_id=user_id,
        file_sha256="",
    )
    content, _, _ = render_bank_file(batch.file_format, _header(batch), rows)
    batch.file_sha256 = sha256_hex(content)
    db.add(batch)
    db.flush()
    for p in included:
        p.status = PayoutStatusEnum.PROCESSING
        p.processing_started_at = now
        p.submit_attempts = (p.submit_attempts or 0) + 1
        p.bank_batch_id = batch.id
        p.provider_status = "in_bank_file"
    db.flush()
    return batch, failed_ids


def render_batch_file(db: Session, batch_id: int, user_id: Optional[int]) -> Tuple[PayoutBankBatch, bytes, str, str]:
    """
    Re-render the batch file (byte-identical to the one generated). Refuses when any payout's account
    is no longer verified or the content changed. Records the download. Flushes only.
    """
    batch = ledger._lock(db, PayoutBankBatch, batch_id)
    if batch is None:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Bank batch not found", code="BANK_BATCH_NOT_FOUND")
    payouts = list(db.scalars(select(Payout).where(Payout.id.in_(batch.payout_ids or []))).all())
    order = {pid: i for i, pid in enumerate(batch.payout_ids or [])}
    payouts.sort(key=lambda p: order.get(p.id, 0))
    rows, unusable = _bank_rows(db, payouts)
    if unusable or len(rows) != batch.payout_count:
        raise CustomHTTPException(status.HTTP_409_CONFLICT,
                                  "A payout account in this batch is no longer verified; resolve those payouts "
                                  "(mark failed) and create a new batch", code="BANK_BATCH_STALE")
    content, media_type, ext = render_bank_file(batch.file_format, _header(batch), rows)
    if sha256_hex(content) != batch.file_sha256:
        raise CustomHTTPException(status.HTTP_409_CONFLICT, "Bank batch content changed since generation",
                                  code="BANK_BATCH_STALE")
    batch.download_count = (batch.download_count or 0) + 1
    batch.last_downloaded_at = utcnow()
    batch.last_downloaded_by_user_id = user_id
    db.flush()
    return batch, content, media_type, ext


def mark_bank_batch_sent(
    db: Session, batch_id: int, bank_reference: str, user_id: Optional[int], exclude_payout_ids: Sequence[int] = ()
) -> Tuple[List[int], List[Dict[str, Any]]]:
    """Mark every PROCESSING payout of the batch sent with the bank reference (except excluded ones)."""
    batch = ledger._lock(db, PayoutBankBatch, batch_id)
    if batch is None:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Bank batch not found", code="BANK_BATCH_NOT_FOUND")
    excluded = set(exclude_payout_ids or ())
    done: List[int] = []
    messages: List[Dict[str, Any]] = []
    for pid in sorted(batch.payout_ids or []):
        if pid in excluded:
            continue
        payout = ledger._lock(db, Payout, pid)
        if payout is None or payout.status != PayoutStatusEnum.PROCESSING or payout.bank_batch_id != batch.id:
            continue
        messages.extend(ledger._finalize_sent(db, payout, bank_reference, user_id))
        done.append(pid)
    db.flush()
    return done, messages


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------
def _report_tz() -> tzinfo:
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(finance_settings.report_timezone)
    except Exception:  # tzdata missing (Windows): Ethiopia is UTC+3 all year
        return timezone(timedelta(hours=3))


def _grouped(db: Session, col, start: datetime, end: datetime, extra=()) -> List[Dict[str, Any]]:
    rows = db.execute(
        select(Payout.method, Payout.status, func.count(Payout.id), func.coalesce(func.sum(Payout.amount), 0))
        .where(Payout.deleted.is_(False), col >= start, col < end, *extra)
        .group_by(Payout.method, Payout.status)
        .order_by(Payout.method, Payout.status)
    ).all()
    return [{"method": m.value, "status": s.value, "count": int(c), "amount": ledger.q2(a)} for m, s, c, a in rows]


def daily_payout_summary(db: Session, day: Optional[date] = None, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Counts / amounts per method and status for one local (Addis Ababa) day, plus what is in flight now."""
    now = now or utcnow()
    tz = _report_tz()
    day = day or now.astimezone(tz).date()
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = start + timedelta(days=1)

    in_flight = db.execute(
        select(Payout.status, func.count(Payout.id), func.coalesce(func.sum(Payout.amount), 0),
               func.min(Payout.processing_started_at))
        .where(Payout.deleted.is_(False), Payout.status.in_(ledger.IN_FLIGHT_PAYOUT_STATUSES))
        .group_by(Payout.status)
    ).all()
    overdue = db.execute(
        select(func.count(TransporterPayable.id), func.coalesce(func.sum(TransporterPayable.net_amount), 0))
        .where(TransporterPayable.deleted.is_(False),
               TransporterPayable.status.in_(ledger.UNPAID_PAYABLE_STATUSES),
               TransporterPayable.due_at < now)
    ).one()
    return {
        "day": day,
        "timezone": str(finance_settings.report_timezone),
        "created": _grouped(db, Payout.created_at, start, end),
        "sent": _grouped(db, Payout.sent_at, start, end, (Payout.status == PayoutStatusEnum.SENT,)),
        "failed": _grouped(db, Payout.failed_at, start, end, (Payout.status == PayoutStatusEnum.FAILED,)),
        "in_flight_now": [
            {"status": s.value, "count": int(c), "amount": ledger.q2(a),
             "oldest_processing_since": ledger._as_aware(oldest) if oldest else None}
            for s, c, a, oldest in in_flight
        ],
        "payables_past_sla": {"count": int(overdue[0]), "amount": ledger.q2(overdue[1])},
    }


def next_payout_estimate(db: Session, transporter_id: int, now: Optional[datetime] = None) -> Dict[str, Any]:
    """
    What the transporter should receive next and when: unpaid payables not yet in a payout (minus
    disbursed advances not deducted yet), due at the earliest due_at (delivery + SLA hours).
    """
    now = now or utcnow()
    open_payables = db.execute(
        select(func.count(TransporterPayable.id), func.coalesce(func.sum(TransporterPayable.net_amount), 0),
               func.min(TransporterPayable.due_at))
        .where(TransporterPayable.organization_id == transporter_id,
               TransporterPayable.deleted.is_(False),
               TransporterPayable.payout_id.is_(None),
               TransporterPayable.status.in_((PayableStatusEnum.PENDING, PayableStatusEnum.APPROVED)))
    ).one()
    on_hold = db.execute(
        select(func.count(TransporterPayable.id), func.coalesce(func.sum(TransporterPayable.net_amount), 0))
        .where(TransporterPayable.organization_id == transporter_id,
               TransporterPayable.deleted.is_(False),
               TransporterPayable.status == PayableStatusEnum.ON_HOLD)
    ).one()
    in_flight = db.execute(
        select(func.count(Payout.id), func.coalesce(func.sum(Payout.amount), 0))
        .where(Payout.organization_id == transporter_id, Payout.deleted.is_(False),
               Payout.status.in_(ledger.IN_FLIGHT_PAYOUT_STATUSES))
    ).one()
    from src.domain.enums.finance import FuelAdvanceStatusEnum

    undeducted = db.scalar(
        select(func.coalesce(func.sum(FuelAdvance.approved_amount), 0)).where(
            FuelAdvance.organization_id == transporter_id, FuelAdvance.deleted.is_(False),
            FuelAdvance.status == FuelAdvanceStatusEnum.DISBURSED, FuelAdvance.payable_id.is_(None))
    )
    count, amount, earliest_due = int(open_payables[0]), ledger.q2(open_payables[1]), open_payables[2]
    estimated = max(ledger.q2(amount - ledger.q2(undeducted)), Decimal("0.00"))
    account = accounts.default_verified_account(db, transporter_id)
    eta = None
    if count and earliest_due is not None:
        eta = max(ledger._as_aware(earliest_due), now)
    notes = []
    if account is None:
        notes.append("No verified default payout account: add one and wait for verification, "
                      "otherwise payouts cannot be sent.")
    if int(on_hold[0]):
        notes.append(f"{int(on_hold[0])} payable(s) are on hold; contact support.")
    return {
        "estimated_amount": estimated,
        "currency": finance_settings.currency,
        "payable_count": count,
        "estimated_pay_by": eta,
        "on_hold_count": int(on_hold[0]),
        "on_hold_amount": ledger.q2(on_hold[1]),
        "in_flight_count": int(in_flight[0]),
        "in_flight_amount": ledger.q2(in_flight[1]),
        "default_account": accounts.account_snapshot(account) if account else None,
        "notes": notes,
    }
