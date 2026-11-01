"""
Document verification service (docs/document-verification.md).

Flow
    upload / re-upload  -> record_upload(): create (supersede the old record), local checks inline,
                           commit, enqueue `run_document_checks` (external lookups + rules)
    run_document_checks -> run_full_checks(): local + external checks, rules; auto-approve in "auto" mode
    CS                  -> approve / reject / reverse / recheck / claim (src/api/endpoints/verification.py)
    old CS endpoints    -> apply the decision with the same review_* helpers, then
                           sync_from_subject_decision() updates the verification record

Session handling: functions take the caller's SQLAlchemy Session. Functions named decide_* commit;
everything else leaves the commit to the caller unless documented otherwise.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from fastapi import UploadFile, status as http_status
from sqlalchemy import and_, case, func, not_, or_, select
from sqlalchemy.orm import Session

from src.core.app_logging import logger
from src.core.exceptions import CustomHTTPException
from src.core.settings.verification_settings import verification_settings as cfg
from src.domain.enums.document import DocumentEntityType, DocumentStatusEnum, DocumentTypeEnum
from src.domain.enums.organization import OrganizationTypeEnum
from src.domain.enums.ship import ShipStatusEnum
from src.domain.enums.ship_item import ShipItemStatusEnum
from src.domain.enums.verification import (
    REJECTION_REASON_LABELS_EN,
    AssignedFilterEnum,
    DecisionSourceEnum,
    RuleModeEnum,
    VerificationDocTypeEnum,
    VerificationQueueTabEnum,
    VerificationRejectionReasonEnum,
    VerificationStatusEnum,
    VerificationSubjectTypeEnum,
)
from src.models.models import (
    AuditLog,
    Container,
    Document,
    Driver,
    Organization,
    Payment,
    PaymentShip,
    Ship,
    ShipDocument,
    ShipItem,
    Truck,
    User,
)
from src.models.onboarding import OrganizationOnboarding
from src.models.verification import DocumentVerification as DV
from src.models.verification import VerificationSetting
from src.services.verification import checks as C
from src.services.verification import rules as R
from src.services.verification.providers import pending_placeholder

RUN_DOCUMENT_CHECKS_JOB = "run_document_checks"
VERIFICATION_FAILED_CHECKS_EVENT = "verification_failed_checks"
VERIFICATION_DECIDED_EVENT = "verification_decided"

S = VerificationStatusEnum
ST = VerificationSubjectTypeEnum

ADDIS_TZ = timezone(timedelta(hours=3))  # Ethiopia, no DST

# Org/truck/driver document types that get a verification record (others are approved on upload)
VERIFIED_ORG_DOC_TYPES = {
    DocumentTypeEnum.TRADE_LICENCE,
    DocumentTypeEnum.AUTHORISED_CONTACT_PERSON_COMPANY_ID,
    DocumentTypeEnum.LIBRE,
    DocumentTypeEnum.DRIVER_ID,
    DocumentTypeEnum.DRIVER_LICENSE,
}
TRUCK_DRIVER_DOC_TYPES = {DocumentTypeEnum.LIBRE, DocumentTypeEnum.DRIVER_ID, DocumentTypeEnum.DRIVER_LICENSE}
COMMISSION_RECEIPT = VerificationDocTypeEnum.COMMISSION_RECEIPT.value
ALL_DOC_TYPES = [d.value for d in VerificationDocTypeEnum]
DECIDED_STATUSES = (S.APPROVED, S.REJECTED, S.AUTO_APPROVED)
# Records that count as "in use" for uniqueness checks (licence / BL / reference numbers)
IN_USE_STATUSES = (S.PENDING_REVIEW, S.AUTO_APPROVED, S.APPROVED)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def local_today() -> date:
    return datetime.now(ADDIS_TZ).date()


def _val(x: Any) -> Any:
    return getattr(x, "value", x)


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _error(status_code: int, message: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(status_code, message, code=code)


def _user_name(user: Optional[User]) -> Optional[str]:
    if user is None:
        return None
    return " ".join(p for p in (user.first_name, user.last_name) if p) or user.username


# ===========================================================================================
# Doc type mapping
# ===========================================================================================
def doc_type_for_document(document_type: Any) -> str:
    return str(_val(document_type)).lower()


def doc_type_for_ship_document(document_type: Any) -> str:
    # ShipDocumentTypeEnum values are upper-case (BILL_OF_LADING) -> contract uses bill_of_lading
    return str(_val(document_type)).lower()


def org_document_needs_review(document_type: Any) -> bool:
    """True when an org / truck / driver document upload goes to CS review (and gets a record)."""
    try:
        dt = document_type if isinstance(document_type, DocumentTypeEnum) else DocumentTypeEnum(str(_val(document_type)))
    except ValueError:
        return False
    if dt not in VERIFIED_ORG_DOC_TYPES:
        return False
    if dt in TRUCK_DRIVER_DOC_TYPES and not cfg.truck_driver_docs_require_review:
        return False
    return True


# ===========================================================================================
# Settings (verification_setting rows + defaults)
# ===========================================================================================
@dataclass
class EffectiveSetting:
    doc_type: str
    mode: str
    spot_check_rate: float
    min_completed_shipments: int
    sla_hours: int
    is_default: bool = True
    updated_at: Optional[datetime] = None
    updated_by_user_id: Optional[int] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "doc_type": self.doc_type, "mode": self.mode, "spot_check_rate": self.spot_check_rate,
            "min_completed_shipments": self.min_completed_shipments, "sla_hours": self.sla_hours,
            "is_default": self.is_default, "updated_at": self.updated_at, "updated_by_user_id": self.updated_by_user_id,
        }


def default_setting(doc_type: str) -> EffectiveSetting:
    mode = cfg.default_mode if cfg.default_mode in R.MODES else R.MODE_SHADOW
    return EffectiveSetting(
        doc_type=doc_type,
        mode=mode,
        spot_check_rate=float(cfg.default_spot_check_rate),
        min_completed_shipments=int(cfg.default_min_completed_shipments),
        sla_hours=int(cfg.sla_hours_by_doc_type.get(doc_type, cfg.default_sla_hours)),
    )


def _from_row(row: VerificationSetting) -> EffectiveSetting:
    return EffectiveSetting(
        doc_type=row.doc_type, mode=_val(row.mode), spot_check_rate=float(row.spot_check_rate),
        min_completed_shipments=int(row.min_completed_shipments), sla_hours=int(row.sla_hours),
        is_default=False, updated_at=row.updated_at, updated_by_user_id=row.updated_by_user_id,
    )


def get_setting(db: Session, doc_type: str) -> EffectiveSetting:
    row = db.scalar(select(VerificationSetting).where(
        VerificationSetting.doc_type == doc_type, VerificationSetting.deleted.is_(False)))
    return _from_row(row) if row else default_setting(doc_type)


def list_settings(db: Session) -> List[EffectiveSetting]:
    rows = {r.doc_type: r for r in db.scalars(select(VerificationSetting).where(VerificationSetting.deleted.is_(False)))}
    return [_from_row(rows[d]) if d in rows else default_setting(d) for d in ALL_DOC_TYPES]


def update_settings(db: Session, updates: Sequence[Any], actor_user_id: Optional[int]) -> List[EffectiveSetting]:
    """Upsert rows (no commit). `updates` items: VerificationSettingUpdate-like objects."""
    for upd in updates:
        if upd.doc_type not in ALL_DOC_TYPES:
            raise _error(http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                         f"Unknown doc_type '{upd.doc_type}'. Allowed: {', '.join(ALL_DOC_TYPES)}", "INVALID_DOC_TYPE")
        row = db.scalar(select(VerificationSetting).where(VerificationSetting.doc_type == upd.doc_type))
        if row is None:
            d = default_setting(upd.doc_type)
            row = VerificationSetting(doc_type=upd.doc_type, mode=RuleModeEnum(d.mode),
                                      spot_check_rate=Decimal(str(d.spot_check_rate)),
                                      min_completed_shipments=d.min_completed_shipments, sla_hours=d.sla_hours)
            db.add(row)
        row.deleted = False
        if upd.mode is not None:
            row.mode = RuleModeEnum(_val(upd.mode))
        if upd.spot_check_rate is not None:
            row.spot_check_rate = Decimal(str(round(float(upd.spot_check_rate), 4)))
        if upd.min_completed_shipments is not None:
            row.min_completed_shipments = int(upd.min_completed_shipments)
        if upd.sla_hours is not None:
            row.sla_hours = int(upd.sla_hours)
        row.updated_by_user_id = actor_user_id
    db.flush()
    return list_settings(db)


# ===========================================================================================
# Upload helpers
# ===========================================================================================
def parse_declared_fields_form(raw: Optional[str]) -> Optional[Dict[str, Any]]:
    """The multipart form field `declared_fields` (a JSON object string). Empty -> None."""
    if raw is None or not str(raw).strip():
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        raise _error(http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                     "declared_fields must be a JSON object string", "INVALID_DECLARED_FIELDS")
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _error(http_status.HTTP_422_UNPROCESSABLE_ENTITY,
                     "declared_fields must be a JSON object", "INVALID_DECLARED_FIELDS")
    if len(json.dumps(value, default=str)) > 20000:
        raise _error(http_status.HTTP_422_UNPROCESSABLE_ENTITY, "declared_fields is too large", "INVALID_DECLARED_FIELDS")
    return value


async def compute_upload_sha256(file: Optional[UploadFile]) -> Optional[str]:
    """SHA-256 of an UploadFile; rewinds it so the S3 upload still reads the whole file."""
    if file is None:
        return None
    try:
        h = hashlib.sha256()
        await file.seek(0)
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
        await file.seek(0)
        return h.hexdigest()
    except Exception:  # noqa: BLE001 - a missing fingerprint only skips file_duplicate
        logger.exception("verification: could not hash the uploaded file")
        try:
            await file.seek(0)
        except Exception:  # noqa: BLE001
            pass
        return None


def job_message(verification_id: int, notify: bool = True, allow_auto_approve: bool = True) -> Dict[str, Any]:
    return {
        "job_type": RUN_DOCUMENT_CHECKS_JOB,
        "payload": {"verification_id": int(verification_id), "notify": bool(notify),
                    "allow_auto_approve": bool(allow_auto_approve)},
    }


async def record_upload(
    db: Session,
    *,
    subject_type: ST,
    subject_id: int,
    doc_type: str,
    organization_id: int,
    declared_fields: Optional[Dict[str, Any]],
    file_sha256: Optional[str],
    uploaded_by_user_id: Optional[int] = None,
    sqs_client=None,
) -> Optional[Dict[str, Any]]:
    """
    Called by upload endpoints AFTER the document itself is committed. Creates / supersedes the
    verification record, runs local checks, commits and enqueues run_document_checks.
    Returns the summary (§5) or None when something went wrong (logged; the upload still succeeds).
    """
    try:
        v = create_or_supersede(
            db, subject_type=subject_type, subject_id=subject_id, doc_type=doc_type,
            organization_id=organization_id, declared_fields=declared_fields, file_sha256=file_sha256,
            uploaded_by_user_id=uploaded_by_user_id,
        )
        db.commit()
        db.refresh(v)
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.exception(f"verification: could not record upload {subject_type}:{subject_id}")
        return None
    try:
        from src.notifications.outbox import publish_or_enqueue

        await publish_or_enqueue(sqs_client, db, job_message(v.id))
    except Exception:  # noqa: BLE001 - publish_or_enqueue never raises; belt and braces
        logger.exception(f"verification: could not enqueue checks for verification {v.id}")
    return summary(v)


def supersede_for_subject(db: Session, subject_type: ST, subject_id: int) -> None:
    """The subject was deleted: take its active record out of the queue (no commit)."""
    v = get_active(db, subject_type, subject_id)
    if v is not None and v.status in (S.PENDING_REVIEW,):
        v.status = S.SUPERSEDED


# ===========================================================================================
# Subjects
# ===========================================================================================
@dataclass
class SubjectInfo:
    subject_type: ST
    subject_id: int
    doc_type: str
    organization_id: int
    obj: Any
    file_path: Optional[str] = None
    file_ext: Optional[str] = None
    ship_id: Optional[int] = None
    truck_id: Optional[int] = None
    driver_id: Optional[int] = None
    link: Dict[str, Any] = field(default_factory=dict)
    deleted: bool = False


def _payment_ship(db: Session, payment_id: int) -> Optional[PaymentShip]:
    return db.scalar(select(PaymentShip).where(PaymentShip.payment_id == payment_id, PaymentShip.deleted.is_(False))
                     .order_by(PaymentShip.id))


def subject_from_document(doc: Document) -> SubjectInfo:
    if doc.truck_id:
        link = {"kind": "truck", "id": doc.truck_id}
    elif doc.driver_id:
        link = {"kind": "driver", "id": doc.driver_id}
    else:
        link = {"kind": "organization", "id": doc.organization_id}
    return SubjectInfo(ST.ORG_DOCUMENT, doc.id, doc_type_for_document(doc.document_type), doc.organization_id, doc,
                       file_path=doc.file_path, file_ext=doc.file_ext, truck_id=doc.truck_id, driver_id=doc.driver_id,
                       link=link, deleted=bool(doc.deleted))


def subject_from_ship_document(doc: ShipDocument, ship: Ship) -> SubjectInfo:
    return SubjectInfo(ST.SHIP_DOCUMENT, doc.id, doc_type_for_ship_document(doc.document_type), ship.organization_id,
                       doc, file_path=doc.file_path, file_ext=doc.file_ext, ship_id=ship.id,
                       link={"kind": "ship", "id": ship.id}, deleted=bool(doc.deleted))


def subject_from_payment(payment: Payment, ps: Optional[PaymentShip]) -> SubjectInfo:
    details = payment.manual_payment_details or {}
    org_id = ps.transporter_id if ps else payment.organization_id
    link: Dict[str, Any] = {"kind": "payment", "id": payment.id}
    if ps:
        link["ship_id"] = ps.ship_id
    return SubjectInfo(ST.MANUAL_PAYMENT, payment.id, COMMISSION_RECEIPT, org_id, payment,
                       file_path=details.get("reference_doc"), file_ext=details.get("reference_doc_ext"),
                       ship_id=ps.ship_id if ps else None, link=link, deleted=bool(payment.deleted))


def load_subject(db: Session, subject_type: Any, subject_id: int) -> Optional[SubjectInfo]:
    st = ST(_val(subject_type))
    if st == ST.ORG_DOCUMENT:
        doc = db.get(Document, subject_id)
        return subject_from_document(doc) if doc else None
    if st == ST.SHIP_DOCUMENT:
        doc = db.get(ShipDocument, subject_id)
        if not doc:
            return None
        ship = db.get(Ship, doc.ship_id)
        return subject_from_ship_document(doc, ship) if ship else None
    payment = db.get(Payment, subject_id)
    return subject_from_payment(payment, _payment_ship(db, payment.id)) if payment else None


# ===========================================================================================
# Records
# ===========================================================================================
def get_active(db: Session, subject_type: Any, subject_id: int, for_update: bool = False) -> Optional[DV]:
    stmt = select(DV).where(
        DV.subject_type == ST(_val(subject_type)), DV.subject_id == subject_id,
        DV.status != S.SUPERSEDED, DV.deleted.is_(False),
    ).order_by(DV.id.desc())
    if for_update:
        stmt = stmt.with_for_update()
    return db.scalars(stmt).first()


def get_or_404(db: Session, verification_id: int, for_update: bool = False) -> DV:
    stmt = select(DV).where(DV.id == verification_id, DV.deleted.is_(False))
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    v = db.scalars(stmt).first()
    if v is None:
        raise _error(http_status.HTTP_404_NOT_FOUND, "Verification not found", "VERIFICATION_NOT_FOUND")
    return v


def active_map(db: Session, subject_type: Any, ids: Iterable[int]) -> Dict[int, DV]:
    ids = sorted({int(i) for i in ids if i is not None})
    if not ids:
        return {}
    rows = db.scalars(select(DV).where(
        DV.subject_type == ST(_val(subject_type)), DV.subject_id.in_(ids),
        DV.status != S.SUPERSEDED, DV.deleted.is_(False),
    ).order_by(DV.id)).all()
    return {r.subject_id: r for r in rows}  # latest id wins


def effective_fields(v: DV) -> Dict[str, Any]:
    merged = dict(v.declared_fields or {})
    merged.update({k: val for k, val in (v.confirmed_fields or {}).items()})
    return merged


def create_or_supersede(
    db: Session,
    *,
    subject_type: ST,
    subject_id: int,
    doc_type: str,
    organization_id: int,
    declared_fields: Optional[Dict[str, Any]],
    file_sha256: Optional[str],
    uploaded_by_user_id: Optional[int] = None,
    run_checks: bool = True,
) -> DV:
    """Supersede the active record of the subject, create a new pending one, run local checks (flush, no commit)."""
    old = get_active(db, subject_type, subject_id, for_update=True)
    if old is not None:
        old.status = S.SUPERSEDED
        db.flush()  # free the one-active-per-subject unique index before the insert
    setting = get_setting(db, doc_type)
    v = DV(
        subject_type=subject_type,
        subject_id=subject_id,
        doc_type=doc_type,
        organization_id=organization_id,
        uploaded_by_user_id=uploaded_by_user_id,
        status=S.PENDING_REVIEW,
        declared_fields=declared_fields or None,
        file_sha256=file_sha256,
        extraction_provider=cfg.extraction_provider or "none",
        checks=[],
        spot_check=False,
        due_at=_now() + timedelta(hours=setting.sla_hours),
    )
    db.add(v)
    db.flush()
    if run_checks:
        set_checks(v, run_local_checks(db, v))
        db.flush()
    return v


# ===========================================================================================
# Checks (local = DB lookups, run inline)
# ===========================================================================================
def _norm_sql(col):
    return func.upper(func.regexp_replace(col, "[^A-Za-z0-9]", "", "g"))


def _dv_field(key: str):
    return func.coalesce(DV.confirmed_fields[key].astext, DV.declared_fields[key].astext)


def _trade_licence_conflicts(db: Session, org_id: int, number: str) -> int:
    n = C.normalize_code(number)
    if not n:
        return 0
    c1 = db.scalar(select(func.count(OrganizationOnboarding.id)).where(
        OrganizationOnboarding.organization_id != org_id, OrganizationOnboarding.deleted.is_(False),
        _norm_sql(OrganizationOnboarding.trade_licence_number) == n)) or 0
    c2 = db.scalar(select(func.count(DV.id)).where(
        DV.doc_type == VerificationDocTypeEnum.TRADE_LICENCE.value, DV.organization_id != org_id,
        DV.status.in_(IN_USE_STATUSES), DV.deleted.is_(False), _norm_sql(_dv_field("licence_number")) == n)) or 0
    return int(c1) + int(c2)


def _driver_licence_conflicts(db: Session, driver_id: Optional[int], document_id: int, number: str) -> int:
    n = C.normalize_code(number)
    if not n:
        return 0
    stmt = select(func.count(Driver.id)).where(Driver.deleted.is_(False), _norm_sql(Driver.driver_license_number) == n)
    if driver_id:
        stmt = stmt.where(Driver.id != driver_id)
    c1 = db.scalar(stmt) or 0
    stmt2 = (select(func.count(DV.id)).select_from(DV).join(Document, Document.id == DV.subject_id).where(
        DV.subject_type == ST.ORG_DOCUMENT, DV.doc_type == VerificationDocTypeEnum.DRIVER_LICENSE.value,
        DV.subject_id != document_id, DV.status.in_(IN_USE_STATUSES), DV.deleted.is_(False),
        _norm_sql(_dv_field("licence_number")) == n))
    if driver_id:
        stmt2 = stmt2.where(or_(Document.driver_id.is_(None), Document.driver_id != driver_id))
    c2 = db.scalar(stmt2) or 0
    return int(c1) + int(c2)


def _bl_conflicts(db: Session, org_id: int, ship_id: Optional[int], bl_number: str) -> Tuple[List[int], int]:
    n = C.normalize_code(bl_number)
    if not n:
        return [], 0
    stmt = (select(ShipDocument.ship_id, Ship.organization_id).select_from(DV)
            .join(ShipDocument, ShipDocument.id == DV.subject_id)
            .join(Ship, Ship.id == ShipDocument.ship_id)
            .where(DV.subject_type == ST.SHIP_DOCUMENT, DV.doc_type == VerificationDocTypeEnum.BILL_OF_LADING.value,
                   DV.status.in_(IN_USE_STATUSES), DV.deleted.is_(False), ShipDocument.deleted.is_(False),
                   _norm_sql(_dv_field("bl_number")) == n))
    if ship_id:
        stmt = stmt.where(ShipDocument.ship_id != ship_id)
    same, other = [], 0
    for sid, oid in db.execute(stmt).all():
        if oid == org_id:
            same.append(int(sid))
        else:
            other += 1
    return same, other


def _reference_conflicts(db: Session, payment_id: int, reference: str) -> int:
    n = C.normalize_code(reference)
    if not n:
        return 0
    c1 = db.scalar(select(func.count(Payment.id)).where(
        Payment.id != payment_id, Payment.deleted.is_(False),
        _norm_sql(Payment.manual_payment_details["reference_id"].astext) == n)) or 0
    c2 = db.scalar(select(func.count(DV.id)).where(
        DV.subject_type == ST.MANUAL_PAYMENT, DV.subject_id != payment_id,
        DV.status.in_(IN_USE_STATUSES), DV.deleted.is_(False), _norm_sql(_dv_field("reference_id")) == n)) or 0
    return int(c1) + int(c2)


def _file_duplicates(db: Session, v: DV) -> Tuple[int, int]:
    if not v.file_sha256:
        return 0, 0
    rows = db.execute(select(DV.organization_id, func.count(DV.id)).where(
        DV.file_sha256 == v.file_sha256, DV.deleted.is_(False), DV.id != v.id,
        not_(and_(DV.subject_type == v.subject_type, DV.subject_id == v.subject_id)),
    ).group_by(DV.organization_id)).all()
    other = sum(int(c) for oid, c in rows if oid != v.organization_id)
    same = sum(int(c) for oid, c in rows if oid == v.organization_id)
    return other, same


def _org_user_names(db: Session, org_id: int) -> List[Tuple[str, Optional[str]]]:
    users = db.scalars(select(User).where(User.organization_id == org_id, User.deleted.is_(False))).all()
    return [("user", " ".join(p for p in (u.first_name, u.last_name) if p) or None) for u in users]


def _driver_name(driver: Optional[Driver]) -> Optional[str]:
    if driver is None:
        return None
    return " ".join(p for p in (driver.first_name, driver.last_name) if p) or None


def _ship_containers(db: Session, ship_id: Optional[int]) -> List[Container]:
    if not ship_id:
        return []
    return list(db.scalars(select(Container).where(Container.ship_id == ship_id, Container.deleted.is_(False))
                           .order_by(Container.id)).all())


def _payment_fallback_fields(payment: Payment) -> Dict[str, Any]:
    d = payment.manual_payment_details or {}
    out: Dict[str, Any] = {}
    if d.get("reference_id"):
        out["reference_id"] = d["reference_id"]
    if d.get("date"):
        out["paid_on"] = str(d["date"])[:10]
    for k in ("amount", "bank", "account_suffix"):
        if d.get(k) not in (None, ""):
            out[k] = d[k]
    return out


def _previous_external(v: DV) -> Dict[str, Dict[str, Any]]:
    return {c.get("code"): c for c in (v.checks or [])
            if c.get("code") in C.EXTERNAL_CHECKS and not (c.get("details") or {}).get("pending")}


def run_local_checks(db: Session, v: DV, fields: Optional[Dict[str, Any]] = None,
                     subject: Optional[SubjectInfo] = None) -> List[Dict[str, Any]]:
    """All non-external checks; external checks keep their last real result or a pending placeholder."""
    subject = subject or load_subject(db, v.subject_type, v.subject_id)
    fields = effective_fields(v) if fields is None else fields
    dt = v.doc_type
    today = local_today()
    values, _, _ = C.parse_fields(dt, fields)
    org = db.get(Organization, v.organization_id)
    org_ref = [("organization", org.name if org else None)]
    pass_r, warn_r = cfg.name_match_pass_ratio, cfg.name_match_warn_ratio
    out: List[Dict[str, Any]] = []
    external: List[str] = []

    if dt != VerificationDocTypeEnum.OTHER.value:
        out.append(C.check_required_fields(dt, fields))

    doc = subject.obj if subject and subject.subject_type == ST.ORG_DOCUMENT else None

    if dt == "trade_licence":
        ob = db.scalar(select(OrganizationOnboarding).where(
            OrganizationOnboarding.organization_id == v.organization_id, OrganizationOnboarding.deleted.is_(False)))
        out.append(C.check_expiry(values.get("expiry_date"), today, cfg.expiry_warn_days))
        out.append(C.check_tin_format(values.get("tin")))
        out.append(C.check_tin_matches_org(values.get("tin"), ob.tin if ob else None))
        out.append(C.check_name_match(C.NAME_MATCHES_ORG, values.get("registered_name"), org_ref, pass_r, warn_r,
                                      label="registered name"))
        lic = values.get("licence_number")
        out.append(C.check_licence_unique(lic, _trade_licence_conflicts(db, v.organization_id, lic) if lic else 0))

    elif dt in ("authorised_contact_person_company_id", "driver_id"):
        out.append(C.check_expiry(values.get("expiry_date"), today, cfg.expiry_warn_days, optional=True))
        if dt == "driver_id":
            driver = db.get(Driver, doc.driver_id) if doc is not None and doc.driver_id else None
            refs = [("driver", _driver_name(driver))]
        else:
            refs = _org_user_names(db, v.organization_id)
        out.append(C.check_name_match(C.NAME_MATCHES_PERSON, values.get("full_name"), refs, pass_r, warn_r,
                                      label="full name"))

    elif dt == "driver_license":
        driver = db.get(Driver, doc.driver_id) if doc is not None and doc.driver_id else None
        out.append(C.check_expiry(values.get("expiry_date"), today, cfg.expiry_warn_days))
        # The contract has no name field for driving licences; an optional `full_name` is compared
        # with the driver record when sent (otherwise skipped - not a required check for this type)
        out.append(C.check_name_match(C.NAME_MATCHES_PERSON, fields.get("full_name"),
                                      [("driver", _driver_name(driver))], pass_r, warn_r, label="full name"))
        lic = values.get("licence_number")
        conflicts = _driver_licence_conflicts(db, driver.id if driver else None, v.subject_id, lic) if lic else 0
        out.append(C.check_licence_unique(lic, 0, conflicts, driver.driver_license_number if driver else None))

    elif dt == "libre":
        truck = db.get(Truck, doc.truck_id) if doc is not None and doc.truck_id else None
        out.append(C.check_plate_vin(values.get("plate_number"), values.get("vin"),
                                     truck.plate_number if truck else None, truck.vin if truck else None))
        out.append(C.check_name_match(C.NAME_MATCHES_ORG, values.get("owner_name"), org_ref, pass_r, warn_r,
                                      label="owner name"))

    elif dt in ("bill_of_lading", "packing_list"):
        containers = _ship_containers(db, subject.ship_id if subject else None)
        declared = values.get("container_numbers")
        out.append(C.check_container_digits(declared))
        out.append(C.check_containers_match(declared, [c.container_number for c in containers]))
        if dt == "bill_of_lading":
            bl = values.get("bl_number")
            same, other = _bl_conflicts(db, v.organization_id, subject.ship_id if subject else None, bl) if bl else ([], 0)
            out.append(C.check_bl_unique(bl, same, other))
            out.append(C.check_name_match(C.NAME_MATCHES_ORG, values.get("consignee_name"), org_ref, pass_r, warn_r,
                                          label="consignee name"))
            external.append(C.EXTERNAL_CARRIER_LOOKUP)
        else:
            total = sum((Decimal(str(c.gross_weight or 0)) for c in containers), Decimal("0"))
            out.append(C.check_weights(values.get("total_gross_weight_kg"), total, cfg.weight_tolerance_ratio))

    elif dt == COMMISSION_RECEIPT:
        payment = subject.obj if subject else None
        # Old clients send only reference_id / date: use them from manual_payment_details
        fallback = _payment_fallback_fields(payment) if payment is not None else {}
        merged = {**fallback, **{k: val for k, val in fields.items() if val not in (None, "")}}
        pvalues, _, _ = C.parse_fields(dt, merged)
        out.append(C.check_amount(pvalues.get("amount"), Decimal(str(payment.total)) if payment is not None else None,
                                  cfg.amount_tolerance_etb))
        ref = pvalues.get("reference_id")
        out.append(C.check_reference_unique(ref, _reference_conflicts(db, v.subject_id, ref) if ref else 0))
        created = _aware(payment.created_at).astimezone(ADDIS_TZ).date() if payment is not None and payment.created_at else None
        out.append(C.check_payment_date(pvalues.get("paid_on"), today, created))
        external.append(C.EXTERNAL_BANK_LOOKUP)

    other_org, same_org = _file_duplicates(db, v)
    out.append(C.check_file_duplicate(v.file_sha256, other_org, same_org))

    previous = _previous_external(v)
    for code in external:
        out.append(previous.get(code) or pending_placeholder(code))
    return out


def set_checks(v: DV, checks_list: List[Dict[str, Any]]) -> None:
    v.checks = checks_list
    v.risk_level = C.compute_risk_level(checks_list, C.required_checks_for(v.doc_type))


def external_inputs(db: Session, v: DV) -> Dict[str, Any]:
    """Plain values the job needs for the external lookups (read while the session is open)."""
    fields = effective_fields(v)
    out: Dict[str, Any] = {"doc_type": v.doc_type}
    if v.doc_type == COMMISSION_RECEIPT:
        payment = db.get(Payment, v.subject_id)
        merged = {**(_payment_fallback_fields(payment) if payment else {}),
                  **{k: val for k, val in fields.items() if val not in (None, "")}}
        values, _, _ = C.parse_fields(v.doc_type, merged)
        out["fields"] = values
        out["expected_total"] = Decimal(str(payment.total)) if payment else None
    elif v.doc_type == "bill_of_lading":
        values, _, _ = C.parse_fields(v.doc_type, fields)
        out["fields"] = values
    return out


async def run_external_lookups(inputs: Dict[str, Any]) -> List[Dict[str, Any]]:
    from src.services.verification import providers

    dt = inputs.get("doc_type")
    if dt == COMMISSION_RECEIPT:
        return [await providers.bank_lookup(inputs.get("fields") or {}, inputs.get("expected_total"))]
    if dt == "bill_of_lading":
        return [await providers.carrier_lookup(inputs.get("fields") or {})]
    return []


def merge_external(checks_list: List[Dict[str, Any]], external_results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_code = {r["code"]: r for r in external_results}
    merged = [by_code.pop(c.get("code"), c) for c in checks_list]
    merged.extend(by_code.values())
    return merged


# ===========================================================================================
# Trust + rules
# ===========================================================================================
def completed_shipments(db: Session, org_id: int) -> int:
    org = db.get(Organization, org_id)
    if org is not None and org.type == OrganizationTypeEnum.TRANSPORTER:
        return int(db.scalar(select(func.count(ShipItem.id)).where(
            ShipItem.transporter_id == org_id, ShipItem.status == ShipItemStatusEnum.DELIVERED,
            ShipItem.deleted.is_(False))) or 0)
    return int(db.scalar(select(func.count(Ship.id)).where(
        or_(Ship.shipper_id == org_id, Ship.organization_id == org_id),
        Ship.status == ShipStatusEnum.COMPLETED, Ship.deleted.is_(False))) or 0)


def recent_rejections(db: Session, org_id: int, days: Optional[int] = None) -> int:
    since = _now() - timedelta(days=days if days is not None else cfg.trust_rejection_lookback_days)
    rejected = (DocumentStatusEnum.IN_ACTIVE, DocumentStatusEnum.REJECTED)
    c1 = db.scalar(select(func.count(DV.id)).where(
        DV.organization_id == org_id, DV.deleted.is_(False), DV.rejection_reason_code.is_not(None),
        DV.status.in_((S.REJECTED, S.SUPERSEDED)), DV.decided_at >= since)) or 0
    c2 = db.scalar(select(func.count(Document.id)).where(
        Document.organization_id == org_id, Document.deleted.is_(False), Document.status.in_(rejected),
        Document.rejection_reason.is_not(None), Document.updated_at >= since)) or 0
    c3 = db.scalar(select(func.count(ShipDocument.id)).select_from(ShipDocument)
                   .join(Ship, Ship.id == ShipDocument.ship_id).where(
        Ship.organization_id == org_id, ShipDocument.deleted.is_(False), ShipDocument.status.in_(rejected),
        ShipDocument.rejection_reason.is_not(None), ShipDocument.updated_at >= since)) or 0
    return int(c1) + int(c2) + int(c3)


def trust_facts(db: Session, org_id: int) -> R.TrustFacts:
    from src.services.onboarding_service import is_organization_approved

    return R.TrustFacts(
        organization_approved=is_organization_approved(db, org_id),
        completed_shipments=completed_shipments(db, org_id),
        recent_rejections=recent_rejections(db, org_id),
    )


def apply_rules(db: Session, v: DV, allow_auto_approve: bool = True) -> R.RuleOutcome:
    """Set proposed_decision / proposal_reasons / rule_mode_at_decision (no commit)."""
    setting = get_setting(db, v.doc_type)
    outcome = R.evaluate(
        setting.mode, v.doc_type, v.checks or [], C.required_checks_for(v.doc_type),
        trust_facts(db, v.organization_id), setting.min_completed_shipments, setting.spot_check_rate,
    )
    v.proposed_decision = outcome.proposed_decision
    v.proposal_reasons = outcome.reasons
    v.rule_mode_at_decision = RuleModeEnum(setting.mode)
    if not allow_auto_approve or v.status != S.PENDING_REVIEW:
        outcome.auto_approve = False
        outcome.spot_check = False
    return outcome


# ===========================================================================================
# Underlying decisions (shared with the existing CS endpoints)
# ===========================================================================================
def review_org_document(document: Document, new_status: DocumentStatusEnum, rejection_reason: Optional[str] = None,
                        expiry: Optional[date] = None, clear_reason_on_approve: bool = False) -> Document:
    """CS review of an organization / truck / driver document (no commit)."""
    document.status = new_status
    if rejection_reason is not None:
        document.rejection_reason = rejection_reason[:500]
    elif new_status == DocumentStatusEnum.APPROVED and clear_reason_on_approve:
        document.rejection_reason = None
    if new_status == DocumentStatusEnum.APPROVED and expiry is not None:
        document.expired_at = datetime.combine(expiry, time(23, 59, 59), tzinfo=ADDIS_TZ)
    return document


def review_ship_document(document: ShipDocument, new_status: DocumentStatusEnum,
                         rejection_reason: Optional[str] = None) -> ShipDocument:
    """CS review of a bill of lading / packing list (no commit)."""
    document.status = new_status
    if rejection_reason is not None:
        document.rejection_reason = rejection_reason[:500]
    elif new_status == DocumentStatusEnum.APPROVED:
        document.rejection_reason = None
    return document


def _status_kind(new_status: Any) -> Optional[str]:
    value = str(_val(new_status)).lower()
    if value == DocumentStatusEnum.APPROVED.value:
        return "approved"
    if value in (DocumentStatusEnum.IN_ACTIVE.value, DocumentStatusEnum.REJECTED.value):
        return "rejected"
    if value == DocumentStatusEnum.PENDING.value:
        return "pending"
    return None


def _mark_decided(v: DV, new_status: S, actor_user_id: Optional[int], source: DecisionSourceEnum,
                  reason_code: Optional[str] = None, note: Optional[str] = None) -> None:
    v.status = new_status
    v.decision_source = source
    v.decided_by_user_id = actor_user_id if source == DecisionSourceEnum.HUMAN else None
    v.decided_at = _now()
    v.rejection_reason_code = reason_code
    v.decision_note = (note or None) and note[:1000]


def sync_from_subject_decision(db: Session, subject_type: Any, subject_id: int, new_status: Any,
                               actor_user_id: Optional[int], reason_text: Optional[str] = None) -> Optional[DV]:
    """
    An existing CS endpoint changed the underlying record: mirror it on the active verification
    record (decision_source human). No commit. No-op for subjects without a record.
    """
    kind = _status_kind(new_status)
    if kind is None:
        return None
    v = get_active(db, subject_type, subject_id)
    if v is None:
        return None
    if kind == "approved":
        _mark_decided(v, S.APPROVED, actor_user_id, DecisionSourceEnum.HUMAN, None, None)
    elif kind == "rejected":
        _mark_decided(v, S.REJECTED, actor_user_id, DecisionSourceEnum.HUMAN,
                      VerificationRejectionReasonEnum.OTHER.value, reason_text)
    else:  # back to pending
        v.status = S.PENDING_REVIEW
        v.decision_source = None
        v.decided_by_user_id = None
        v.decided_at = None
        v.rejection_reason_code = None
        v.decision_note = None
    return v


def reason_text(reason_code: Any, note: Optional[str]) -> str:
    try:
        label = REJECTION_REASON_LABELS_EN[VerificationRejectionReasonEnum(_val(reason_code))]
    except (ValueError, KeyError):
        label = str(_val(reason_code))
    return f"{label}: {note.strip()}" if note and note.strip() else label


# ===========================================================================================
# Decisions through the verification endpoints / rules
# ===========================================================================================
@dataclass
class PostCommit:
    """Side effects to run after the commit."""
    messages: List[Dict[str, Any]] = field(default_factory=list)
    manual_outcome: Any = None  # ManualConfirmationOutcome
    underlying_reverted: bool = True


async def run_post_commit(db: Session, post: Optional[PostCommit], sqs_client=None) -> None:
    """Never raises."""
    if post is None:
        return
    try:
        if post.manual_outcome is not None:
            from src.services.payment_fulfillment_service import publish_manual_confirmation_side_effects

            await publish_manual_confirmation_side_effects(sqs_client, db, post.manual_outcome)
        if post.messages:
            from src.notifications.outbox import publish_many_or_enqueue

            await publish_many_or_enqueue(sqs_client, db, post.messages)
    except Exception:  # noqa: BLE001
        logger.exception("verification: post-commit side effects failed")


def _payment_repos(db: Session, actor_user_id: Optional[int]):
    from src.repositories.payment_repository import PaymentRepository
    from src.repositories.ship_item_repository import ShipItemRepository
    from src.repositories.ship_repository import ShipRepository

    org_ctx = db.info.get("organization_id")
    kw = dict(db=db, organization_id=None, tenant_enabled=False, current_user_id=actor_user_id)
    repos = PaymentRepository(**kw), ShipRepository(**kw), ShipItemRepository(**kw)
    db.info["organization_id"] = org_ctx
    return repos


def _expiry_from(v: DV) -> Optional[date]:
    return C.parse_date(effective_fields(v).get("expiry_date"))


def _require_subject(db: Session, v: DV) -> SubjectInfo:
    subject = load_subject(db, v.subject_type, v.subject_id)
    if subject is None:
        raise _error(http_status.HTTP_404_NOT_FOUND, "The verified record no longer exists", "SUBJECT_NOT_FOUND")
    return subject


def _approve_underlying(db: Session, v: DV, subject: SubjectInfo, actor_user_id: Optional[int],
                        already_applied: bool = False) -> Optional[Any]:
    """Apply approval to the underlying record. Manual payments commit here (unit of work)."""
    if subject.subject_type == ST.ORG_DOCUMENT:
        review_org_document(subject.obj, DocumentStatusEnum.APPROVED, None, expiry=_expiry_from(v),
                            clear_reason_on_approve=True)
        return None
    if subject.subject_type == ST.SHIP_DOCUMENT:
        review_ship_document(subject.obj, DocumentStatusEnum.APPROVED, None)
        return None
    if already_applied:
        return None
    from src.services.payment_fulfillment_service import confirm_manual_payment

    payment_repo, ship_repo, ship_item_repo = _payment_repos(db, actor_user_id)
    return confirm_manual_payment(payment_repo, ship_repo, ship_item_repo, subject.subject_id)


def _reject_underlying(subject: SubjectInfo, text: str) -> None:
    if subject.subject_type == ST.ORG_DOCUMENT:
        review_org_document(subject.obj, DocumentStatusEnum.IN_ACTIVE, text)
    elif subject.subject_type == ST.SHIP_DOCUMENT:
        review_ship_document(subject.obj, DocumentStatusEnum.IN_ACTIVE, text)
    else:
        from src.services.payment_fulfillment_service import reject_manual_payment

        reject_manual_payment(subject.obj, text)


def _clean_confirmed(doc_type: str, confirmed: Dict[str, Any]) -> Dict[str, Any]:
    spec = C.FIELD_SPECS.get(doc_type, {})
    cleaned = {k: val for k, val in confirmed.items() if k in spec or not spec}
    return json.loads(json.dumps(cleaned, default=str))


def decide_approve(db: Session, v: DV, actor_user_id: int, confirmed_fields: Optional[Dict[str, Any]] = None,
                   note: Optional[str] = None, override: bool = False) -> PostCommit:
    """Commits. 409 CHECKS_FAILING when hard checks still fail and override is false."""
    if v.status not in (S.PENDING_REVIEW, S.AUTO_APPROVED):
        raise _error(http_status.HTTP_409_CONFLICT, f"Verification is {_val(v.status)}, not pending review",
                     "VERIFICATION_NOT_PENDING")
    subject = _require_subject(db, v)
    spot_confirm = v.status == S.AUTO_APPROVED

    if confirmed_fields is not None:
        v.confirmed_fields = _clean_confirmed(v.doc_type, confirmed_fields) or None
        set_checks(v, run_local_checks(db, v, subject=subject))

    hard = C.hard_failed_codes(v.checks)
    if hard and not override:
        db.commit()  # keep the re-run checks / confirmed values for the next attempt
        raise _error(http_status.HTTP_409_CONFLICT,
                     "Checks still failing: " + ", ".join(hard) + ". Fix the values or approve with override and a note.",
                     "CHECKS_FAILING")

    _mark_decided(v, S.APPROVED, actor_user_id, DecisionSourceEnum.HUMAN, None, note)
    post = PostCommit()
    if subject.subject_type == ST.MANUAL_PAYMENT:
        # confirm_manual_payment commits (with the verification changes) or rolls everything back
        post.manual_outcome = _approve_underlying(db, v, subject, actor_user_id, already_applied=spot_confirm)
        if post.manual_outcome is None:
            db.commit()
    else:
        _approve_underlying(db, v, subject, actor_user_id)
        db.commit()
        if not spot_confirm:
            msg = decided_message(db, v)
            if msg:
                post.messages.append(msg)
    db.refresh(v)
    return post


def decide_reject(db: Session, v: DV, actor_user_id: int, reason_code: Any, note: Optional[str] = None) -> PostCommit:
    if v.status != S.PENDING_REVIEW:
        raise _error(http_status.HTTP_409_CONFLICT, f"Verification is {_val(v.status)}, not pending review",
                     "VERIFICATION_NOT_PENDING")
    subject = _require_subject(db, v)
    _reject_underlying(subject, reason_text(reason_code, note))
    _mark_decided(v, S.REJECTED, actor_user_id, DecisionSourceEnum.HUMAN, _val(reason_code), note)
    db.commit()
    db.refresh(v)
    post = PostCommit()
    msg = decided_message(db, v)
    if msg:
        post.messages.append(msg)
    return post


def decide_reverse(db: Session, v: DV, actor_user_id: int, reason_code: Any, note: Optional[str] = None) -> PostCommit:
    """Reverse an auto-approval (spot check). Manual payments stay paid (cannot be un-paid here)."""
    if v.status != S.AUTO_APPROVED:
        raise _error(http_status.HTTP_409_CONFLICT, "Only auto-approved verifications can be reversed",
                     "VERIFICATION_NOT_AUTO_APPROVED")
    subject = _require_subject(db, v)
    post = PostCommit()
    if subject.subject_type == ST.MANUAL_PAYMENT:
        post.underlying_reverted = False
    else:
        _reject_underlying(subject, reason_text(reason_code, note))
    _mark_decided(v, S.REJECTED, actor_user_id, DecisionSourceEnum.HUMAN, _val(reason_code), note)
    db.commit()
    db.refresh(v)
    msg = decided_message(db, v)
    if msg and post.underlying_reverted:
        post.messages.append(msg)
    return post


def auto_approve(db: Session, v: DV, spot_check: bool) -> PostCommit:
    """Rule auto-approval inside the job. Commits (manual payments: via the unit of work)."""
    subject = _require_subject(db, v)
    _mark_decided(v, S.AUTO_APPROVED, None, DecisionSourceEnum.RULE)
    v.spot_check = bool(spot_check)
    post = PostCommit()
    if subject.subject_type == ST.MANUAL_PAYMENT:
        post.manual_outcome = _approve_underlying(db, v, subject, None)
    else:
        _approve_underlying(db, v, subject, None)
        db.commit()
        msg = decided_message(db, v)
        if msg:
            post.messages.append(msg)
    return post


def claim(db: Session, v: DV, actor_user_id: int) -> DV:
    if v.status not in (S.PENDING_REVIEW, S.AUTO_APPROVED):
        raise _error(http_status.HTTP_409_CONFLICT, f"Verification is {_val(v.status)}", "VERIFICATION_NOT_PENDING")
    if v.assigned_to_user_id and v.assigned_to_user_id != actor_user_id:
        raise _error(http_status.HTTP_409_CONFLICT, "Already claimed by another CS agent", "ALREADY_CLAIMED")
    v.assigned_to_user_id = actor_user_id
    db.commit()
    db.refresh(v)
    return v


def unclaim(db: Session, v: DV) -> DV:
    v.assigned_to_user_id = None
    db.commit()
    db.refresh(v)
    return v


def recheck_inline(db: Session, v: DV) -> DV:
    """Re-run local checks + rules now (no auto-approval); the caller enqueues the lookups. Commits."""
    if v.status == S.SUPERSEDED:
        raise _error(http_status.HTTP_409_CONFLICT, "Verification was superseded by a newer upload",
                     "VERIFICATION_SUPERSEDED")
    set_checks(v, run_local_checks(db, v))
    if v.status == S.PENDING_REVIEW:
        apply_rules(db, v, allow_auto_approve=False)
    db.commit()
    db.refresh(v)
    return v


# ===========================================================================================
# Full run (run_document_checks job)
# ===========================================================================================
@dataclass
class FullRunResult:
    verification_id: int
    post: PostCommit = field(default_factory=PostCommit)
    skipped: bool = False


def run_full_checks_finish(db: Session, verification_id: int, external_results: List[Dict[str, Any]],
                           notify: bool, allow_auto_approve: bool) -> FullRunResult:
    """Second half of the job (after the async lookups): checks, rules, maybe auto-approve. Commits."""
    v = db.scalars(select(DV).where(DV.id == verification_id).with_for_update()
                   .execution_options(populate_existing=True)).first()
    if v is None or v.status == S.SUPERSEDED or v.deleted:
        db.rollback()
        return FullRunResult(verification_id, skipped=True)
    first_run = v.checks_ran_at is None
    checks_list = merge_external(run_local_checks(db, v), external_results)
    set_checks(v, checks_list)
    v.checks_ran_at = _now()
    result = FullRunResult(verification_id)
    outcome = apply_rules(db, v, allow_auto_approve=allow_auto_approve) if v.status == S.PENDING_REVIEW else None

    if notify and first_run and cfg.notify_failed_checks and v.status == S.PENDING_REVIEW:
        msg = failed_checks_message(db, v)
        if msg:
            result.post.messages.append(msg)

    if outcome is not None and outcome.auto_approve:
        try:
            post = auto_approve(db, v, outcome.spot_check)
            result.post.messages.extend(post.messages)
            result.post.manual_outcome = post.manual_outcome
            return result
        except Exception as exc:  # noqa: BLE001 - fall back to human review
            logger.exception(f"verification {verification_id}: auto-approval failed")
            db.rollback()
            v = db.get(DV, verification_id)
            set_checks(v, checks_list)
            v.checks_ran_at = _now()
            v.proposed_decision = R.AUTO_APPROVE
            v.proposal_reasons = [f"Auto-approval failed: {getattr(exc, 'message', None) or type(exc).__name__}"]
            v.rule_mode_at_decision = RuleModeEnum.AUTO
    db.commit()
    return result


# ===========================================================================================
# Summaries
# ===========================================================================================
def summary(v: Optional[DV]) -> Optional[Dict[str, Any]]:
    if v is None:
        return None
    status_value = _val(v.status)
    return {
        "id": v.id,
        "status": status_value,
        "risk_level": _val(v.risk_level),
        "checks": list(v.checks or []),
        "failed_checks": C.failed_codes(v.checks),
        "due_at": v.due_at,
        "checks_ran_at": v.checks_ran_at,
        "checks_complete": v.checks_ran_at is not None,
        "rejection_reason_code": v.rejection_reason_code if status_value == S.REJECTED.value else None,
        "decision_note": v.decision_note if status_value == S.REJECTED.value else None,
    }


def summaries_for(db: Session, subject_type: Any, ids: Iterable[int]) -> Dict[int, Dict[str, Any]]:
    try:
        return {sid: summary(v) for sid, v in active_map(db, subject_type, ids).items()}
    except Exception:  # noqa: BLE001 - never break a document listing because of verification
        logger.exception("verification: could not load summaries")
        db.rollback()
        return {}


def attach_summaries(db: Session, subject_type: Any, objs: Sequence[Any]) -> Sequence[Any]:
    """Set a transient `verification` attribute on each ORM object (picked up by response models
    and by FastAPI's default encoder). Returns objs."""
    objs = [o for o in objs if o is not None]
    found = summaries_for(db, subject_type, [o.id for o in objs])
    for o in objs:
        try:
            o.verification = found.get(o.id)
        except Exception:  # noqa: BLE001
            pass
    return objs


def with_verification(obj: Any, verification: Optional[Dict[str, Any]]) -> Any:
    """Attach a summary to one ORM object (see attach_summaries) and return it."""
    try:
        obj.verification = verification
    except Exception:  # noqa: BLE001
        pass
    return obj


# ===========================================================================================
# Notifications
# ===========================================================================================
def _recipients(v: DV) -> List[Dict[str, Any]]:
    return [{"user_id": v.uploaded_by_user_id}] if v.uploaded_by_user_id else [{"organization_id": v.organization_id}]


def _ship_context(db: Session, v: DV) -> Dict[str, Any]:
    ship_id = None
    if v.subject_type == ST.SHIP_DOCUMENT:
        doc = db.get(ShipDocument, v.subject_id)
        ship_id = doc.ship_id if doc else None
    elif v.subject_type == ST.MANUAL_PAYMENT:
        ps = _payment_ship(db, v.subject_id)
        ship_id = ps.ship_id if ps else None
    if not ship_id:
        return {}
    ship = db.get(Ship, ship_id)
    return {"ship_id": ship_id, "tracking_number": ship.tracking_number if ship else None}


def failed_checks_message(db: Session, v: DV) -> Optional[Dict[str, Any]]:
    from src.services.notifications import build_notification_message

    hard = C.hard_failed_codes(v.checks)
    if not hard:
        return None
    problems = [c.get("message") for c in v.checks if c.get("code") in hard and c.get("status") == C.FAIL]
    ctx = {
        "verification_id": v.id,
        "subject_type": _val(v.subject_type),
        "subject_id": v.subject_id,
        "document_type": v.doc_type,
        "failed_checks": hard,
        "failed_count": len(hard),
        "first_problem": problems[0] if problems else None,
        "problems": problems[:3],
        "dedupe_key": f"verification_failed_checks:{v.id}",
        **_ship_context(db, v),
    }
    return build_notification_message(VERIFICATION_FAILED_CHECKS_EVENT, _recipients(v), ctx)


def decided_message(db: Session, v: DV) -> Optional[Dict[str, Any]]:
    from src.services.notifications import build_notification_message

    status_value = _val(v.status)
    if status_value not in (S.APPROVED.value, S.AUTO_APPROVED.value, S.REJECTED.value):
        return None
    approved = status_value != S.REJECTED.value
    ctx = {
        "verification_id": v.id,
        "subject_type": _val(v.subject_type),
        "subject_id": v.subject_id,
        "document_type": v.doc_type,
        "approved": approved,
        "decision": status_value,
        "reason": None if approved else reason_text(v.rejection_reason_code, None),
        "note": None if approved else v.decision_note,
        "dedupe_key": f"verification_decided:{v.id}:{status_value}",
        **_ship_context(db, v),
    }
    return build_notification_message(VERIFICATION_DECIDED_EVENT, _recipients(v), ctx)


# ===========================================================================================
# CS queue / detail / stats
# ===========================================================================================
def _overdue_expr(now: datetime):
    return and_(DV.status == S.PENDING_REVIEW, DV.due_at.is_not(None), DV.due_at < now)


def list_verifications(
    db: Session,
    *,
    actor_user_id: int,
    status: Optional[S] = None,
    tab: Optional[VerificationQueueTabEnum] = None,
    doc_type: Optional[str] = None,
    subject_type: Optional[ST] = None,
    risk_level: Optional[str] = None,
    assigned: AssignedFilterEnum = AssignedFilterEnum.ANY,
    organization_id: Optional[int] = None,
    overdue: Optional[bool] = None,
    search: Optional[str] = None,
    page: int = 1,
    per_page: int = 20,
) -> Tuple[List[Tuple[DV, Optional[str]]], int]:
    now = _now()
    stmt = (select(DV, Organization.name).join(Organization, Organization.id == DV.organization_id)
            .where(DV.deleted.is_(False)))
    if tab == VerificationQueueTabEnum.QUEUE:
        stmt = stmt.where(DV.status == S.PENDING_REVIEW)
    elif tab == VerificationQueueTabEnum.SPOT_CHECKS:
        stmt = stmt.where(DV.status == S.AUTO_APPROVED, DV.spot_check.is_(True))
    elif tab == VerificationQueueTabEnum.DECIDED:
        stmt = stmt.where(DV.status.in_(DECIDED_STATUSES))
    if status is not None:
        stmt = stmt.where(DV.status == status)
    elif tab is None:
        stmt = stmt.where(DV.status == S.PENDING_REVIEW)
    if doc_type:
        stmt = stmt.where(DV.doc_type == doc_type)
    if subject_type is not None:
        stmt = stmt.where(DV.subject_type == subject_type)
    if risk_level:
        stmt = stmt.where(DV.risk_level == _val(risk_level))
    if assigned == AssignedFilterEnum.ME:
        stmt = stmt.where(DV.assigned_to_user_id == actor_user_id)
    elif assigned == AssignedFilterEnum.UNASSIGNED:
        stmt = stmt.where(DV.assigned_to_user_id.is_(None))
    if organization_id is not None:
        stmt = stmt.where(DV.organization_id == organization_id)
    if overdue is True:
        stmt = stmt.where(_overdue_expr(now))
    elif overdue is False:
        stmt = stmt.where(not_(_overdue_expr(now)))
    if search and search.strip():
        term = f"%{search.strip()}%"
        conds = [Organization.name.ilike(term)]
        for key in ("bl_number", "reference_id", "licence_number", "plate_number"):
            conds.append(_dv_field(key).ilike(term))
        stmt = stmt.where(or_(*conds))

    total = int(db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
    overdue_rank = case((_overdue_expr(now), 0), else_=1)
    risk_rank = case((DV.risk_level == "high", 0), (DV.risk_level == "medium", 1), (DV.risk_level == "low", 2), else_=3)
    if tab == VerificationQueueTabEnum.DECIDED:
        order = (DV.decided_at.desc().nullslast(), DV.id.desc())
    else:
        order = (overdue_rank, risk_rank, DV.due_at.asc().nullslast(), DV.id)
    rows = db.execute(stmt.order_by(*order).offset((page - 1) * per_page).limit(per_page)).all()
    return [(r[0], r[1]) for r in rows], total


def _load_subjects(db: Session, records: Sequence[DV]) -> Dict[Tuple[str, int], SubjectInfo]:
    out: Dict[Tuple[str, int], SubjectInfo] = {}
    by_type: Dict[str, List[int]] = {}
    for v in records:
        by_type.setdefault(_val(v.subject_type), []).append(v.subject_id)
    if by_type.get(ST.ORG_DOCUMENT.value):
        for d in db.scalars(select(Document).where(Document.id.in_(by_type[ST.ORG_DOCUMENT.value]))):
            out[(ST.ORG_DOCUMENT.value, d.id)] = subject_from_document(d)
    if by_type.get(ST.SHIP_DOCUMENT.value):
        rows = db.execute(select(ShipDocument, Ship).join(Ship, Ship.id == ShipDocument.ship_id)
                          .where(ShipDocument.id.in_(by_type[ST.SHIP_DOCUMENT.value]))).all()
        for d, ship in rows:
            out[(ST.SHIP_DOCUMENT.value, d.id)] = subject_from_ship_document(d, ship)
    if by_type.get(ST.MANUAL_PAYMENT.value):
        ids = by_type[ST.MANUAL_PAYMENT.value]
        ps_by_payment: Dict[int, PaymentShip] = {}
        for ps in db.scalars(select(PaymentShip).where(PaymentShip.payment_id.in_(ids), PaymentShip.deleted.is_(False))
                             .order_by(PaymentShip.id)):
            ps_by_payment.setdefault(ps.payment_id, ps)
        for p in db.scalars(select(Payment).where(Payment.id.in_(ids))):
            out[(ST.MANUAL_PAYMENT.value, p.id)] = subject_from_payment(p, ps_by_payment.get(p.id))
    return out


def _users(db: Session, ids: Iterable[Optional[int]]) -> Dict[int, User]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: u for u in db.scalars(select(User).where(User.id.in_(ids)))}


async def _presigned(file_path: Optional[str], file_ext: Optional[str]) -> Optional[str]:
    if not file_path or not file_ext:
        return None
    try:
        from src.services.document import s3_service

        return await s3_service.generate_presigned_url(file_path, file_ext)
    except Exception:  # noqa: BLE001
        return None


async def build_list_items(db: Session, rows: Sequence[Tuple[DV, Optional[str]]]) -> List[Dict[str, Any]]:
    records = [v for v, _ in rows]
    subjects = _load_subjects(db, records)
    users = _users(db, [u for v in records for u in (v.assigned_to_user_id, v.decided_by_user_id)])
    now = _now()
    items = []
    for v, org_name in rows:
        items.append(await _item(v, org_name, subjects.get((_val(v.subject_type), v.subject_id)), users, now))
    return items


async def _item(v: DV, org_name: Optional[str], subject: Optional[SubjectInfo], users: Dict[int, User],
                now: datetime) -> Dict[str, Any]:
    due = _aware(v.due_at)
    return {
        "id": v.id,
        "subject_type": _val(v.subject_type),
        "subject_id": v.subject_id,
        "doc_type": v.doc_type,
        "organization_id": v.organization_id,
        "organization_name": org_name,
        "status": _val(v.status),
        "risk_level": _val(v.risk_level),
        "checks": list(v.checks or []),
        "failed_checks": C.failed_codes(v.checks),
        "declared_fields": v.declared_fields,
        "confirmed_fields": v.confirmed_fields,
        "proposed_decision": _val(v.proposed_decision),
        "proposal_reasons": v.proposal_reasons,
        "rule_mode_at_decision": _val(v.rule_mode_at_decision),
        "spot_check": bool(v.spot_check),
        "due_at": v.due_at,
        "overdue": bool(_val(v.status) == S.PENDING_REVIEW.value and due is not None and due < now),
        "assigned_to_user_id": v.assigned_to_user_id,
        "assignee_name": _user_name(users.get(v.assigned_to_user_id)),
        "decided_by_user_id": v.decided_by_user_id,
        "decided_by_name": _user_name(users.get(v.decided_by_user_id)),
        "decided_at": v.decided_at,
        "decision_source": _val(v.decision_source),
        "rejection_reason_code": v.rejection_reason_code,
        "decision_note": v.decision_note,
        "checks_ran_at": v.checks_ran_at,
        "document_url": await _presigned(subject.file_path, subject.file_ext) if subject else None,
        "file_ext": subject.file_ext if subject else None,
        "subject_link": subject.link if subject else None,
        "created_at": v.created_at,
        "updated_at": v.updated_at,
    }


HISTORY_FIELDS = ("status", "assigned_to_user_id", "risk_level", "proposed_decision", "decision_source",
                  "rejection_reason_code", "decision_note", "confirmed_fields", "spot_check", "checks_ran_at")


def _history(db: Session, v: DV, users: Dict[int, User]) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = [{
        "at": v.created_at, "action": "uploaded", "user_id": v.uploaded_by_user_id,
        "user_name": _user_name(users.get(v.uploaded_by_user_id)), "changes": {},
    }]
    try:
        logs = db.scalars(select(AuditLog).where(
            AuditLog.table_name == DV.__tablename__, AuditLog.record_id == v.id, AuditLog.action != "CREATE",
        ).order_by(AuditLog.created_at, AuditLog.id)).all()
    except Exception:  # noqa: BLE001
        logs = []
    extra_users = _users(db, [log.user_id for log in logs if log.user_id not in users])
    for log in logs:
        changes = {k: val for k, val in (log.changes or {}).items() if k in HISTORY_FIELDS}
        if not changes:
            continue
        action = "updated"
        if "status" in changes and isinstance(changes["status"], (list, tuple)) and len(changes["status"]) == 2:
            action = f"status:{changes['status'][1]}"
        elif "assigned_to_user_id" in changes:
            action = "assignment"
        elif "checks_ran_at" in changes:
            action = "checks_ran"
        u = users.get(log.user_id) or extra_users.get(log.user_id)
        events.append({"at": log.created_at, "action": action, "user_id": log.user_id,
                       "user_name": _user_name(u), "changes": changes})
    return events


def _related(db: Session, v: DV, subject: Optional[SubjectInfo]) -> Dict[str, Any]:
    related: Dict[str, Any] = {}
    org = db.get(Organization, v.organization_id)
    if org:
        related["organization"] = {"id": org.id, "name": org.name, "type": _val(org.type)}
    if subject is None:
        return related
    if subject.subject_type == ST.ORG_DOCUMENT:
        doc: Document = subject.obj
        related["document"] = {"id": doc.id, "document_type": _val(doc.document_type), "status": _val(doc.status),
                               "rejection_reason": doc.rejection_reason, "expired_at": doc.expired_at,
                               "entity_type": _val(doc.entity_type), "deleted": doc.deleted}
        ob = db.scalar(select(OrganizationOnboarding).where(OrganizationOnboarding.organization_id == v.organization_id))
        if ob:
            related["onboarding"] = {"tin": ob.tin, "trade_licence_number": ob.trade_licence_number,
                                     "status": _val(ob.status)}
        if doc.truck_id:
            t = db.get(Truck, doc.truck_id)
            if t:
                related["truck"] = {"id": t.id, "plate_number": t.plate_number, "vin": t.vin, "make": t.make,
                                    "model": t.model, "year": t.year}
        if doc.driver_id:
            d = db.get(Driver, doc.driver_id)
            if d:
                related["driver"] = {"id": d.id, "first_name": d.first_name, "last_name": d.last_name,
                                     "driver_license_number": d.driver_license_number}
        if v.doc_type == "authorised_contact_person_company_id":
            related["users"] = [{"id": u.id, "name": _user_name(u)} for u in
                                db.scalars(select(User).where(User.organization_id == v.organization_id,
                                                              User.deleted.is_(False)))]
    elif subject.subject_type == ST.SHIP_DOCUMENT:
        doc: ShipDocument = subject.obj
        ship = db.get(Ship, subject.ship_id)
        containers = _ship_containers(db, subject.ship_id)
        related["document"] = {"id": doc.id, "document_type": _val(doc.document_type), "status": _val(doc.status),
                               "rejection_reason": doc.rejection_reason, "deleted": doc.deleted}
        if ship:
            related["ship"] = {"id": ship.id, "tracking_number": ship.tracking_number, "status": _val(ship.status),
                               "origin": _val(ship.origin), "destination": _val(ship.destination)}
        related["containers"] = [{
            "id": c.id, "container_number": c.container_number, "container_size": _val(c.container_size),
            "gross_weight": float(c.gross_weight) if c.gross_weight is not None else None,
            "gross_weight_unit": _val(c.gross_weight_unit),
            "check_digit_valid": C.is_valid_container_number(c.container_number),
        } for c in containers]
        related["containers_total_gross_weight_kg"] = float(sum(
            (Decimal(str(c.gross_weight or 0)) for c in containers), Decimal("0")))
        others = db.execute(select(ShipDocument, DV).outerjoin(DV, and_(
            DV.subject_type == ST.SHIP_DOCUMENT, DV.subject_id == ShipDocument.id, DV.status != S.SUPERSEDED,
            DV.deleted.is_(False))).where(ShipDocument.ship_id == subject.ship_id, ShipDocument.id != doc.id,
                                          ShipDocument.deleted.is_(False))).all()
        related["other_documents"] = [{
            "document_id": d.id, "document_type": _val(d.document_type), "status": _val(d.status),
            "verification_id": ov.id if ov else None,
            "verification_status": _val(ov.status) if ov else None,
            "fields": effective_fields(ov) if ov else None,
        } for d, ov in others]
    else:
        p: Payment = subject.obj
        details = dict(p.manual_payment_details or {})
        details.pop("presigned_url", None)
        related["payment"] = {"id": p.id, "total": float(p.total), "vat": float(p.vat), "paid": p.paid,
                              "confirmation_method": _val(p.confirmation_method), "created_at": p.created_at,
                              "manual_payment_details": details}
        ship_ids = db.scalars(select(PaymentShip.ship_id).where(PaymentShip.payment_id == p.id,
                                                                PaymentShip.deleted.is_(False))).all()
        related["ship_ids"] = sorted(set(ship_ids))
        if ship_ids:
            ships = db.scalars(select(Ship).where(Ship.id.in_(ship_ids))).all()
            related["ships"] = [{"id": s.id, "tracking_number": s.tracking_number, "status": _val(s.status)} for s in ships]
    return related


async def build_detail(db: Session, v: DV) -> Dict[str, Any]:
    subject = load_subject(db, v.subject_type, v.subject_id)
    org = db.get(Organization, v.organization_id)
    users = _users(db, [v.assigned_to_user_id, v.decided_by_user_id, v.uploaded_by_user_id])
    item = await _item(v, org.name if org else None, subject, users, _now())
    previous = db.scalars(select(DV).where(
        DV.subject_type == v.subject_type, DV.subject_id == v.subject_id, DV.id != v.id, DV.deleted.is_(False),
    ).order_by(DV.id.desc()).limit(20)).all()
    item.update({
        "extracted_fields": v.extracted_fields,
        "extraction_provider": v.extraction_provider,
        "file_sha256": v.file_sha256,
        "uploaded_by_user_id": v.uploaded_by_user_id,
        "uploaded_by_name": _user_name(users.get(v.uploaded_by_user_id)),
        "history": _history(db, v, users),
        "related": _related(db, v, subject),
        "previous_versions": [{
            "id": p.id, "status": _val(p.status), "risk_level": _val(p.risk_level),
            "failed_checks": C.failed_codes(p.checks), "declared_fields": p.declared_fields,
            "confirmed_fields": p.confirmed_fields, "decision_source": _val(p.decision_source),
            "rejection_reason_code": p.rejection_reason_code, "decision_note": p.decision_note,
            "decided_at": p.decided_at, "created_at": p.created_at,
        } for p in previous],
    })
    return item


def stats(db: Session, window_days: int = 30) -> Dict[str, Any]:
    now = _now()
    since = now - timedelta(days=window_days)
    counts = {s.value: 0 for s in S}
    for st, n in db.execute(select(DV.status, func.count(DV.id)).where(DV.deleted.is_(False)).group_by(DV.status)).all():
        counts[_val(st)] = int(n)
    spot = int(db.scalar(select(func.count(DV.id)).where(
        DV.deleted.is_(False), DV.status == S.AUTO_APPROVED, DV.spot_check.is_(True))) or 0)
    overdue = int(db.scalar(select(func.count(DV.id)).where(DV.deleted.is_(False), _overdue_expr(now))) or 0)
    decided_q = select(DV).where(DV.deleted.is_(False), DV.decided_at.is_not(None), DV.decided_at >= since,
                                 DV.status.in_(DECIDED_STATUSES + (S.SUPERSEDED,)))
    decided = db.scalars(decided_q).all()
    durations = [(_aware(v.decided_at) - _aware(v.created_at)).total_seconds() / 3600.0
                 for v in decided if v.decided_at and v.created_at]
    auto = [v for v in decided if _val(v.decision_source) == DecisionSourceEnum.RULE.value]
    agreement: Dict[str, Dict[str, int]] = {}
    for v in decided:
        if _val(v.decision_source) != DecisionSourceEnum.HUMAN.value or _val(v.proposed_decision) != R.AUTO_APPROVE:
            continue
        a = agreement.setdefault(v.doc_type, {"total": 0, "approved": 0})
        a["total"] += 1
        if v.rejection_reason_code is None:
            a["approved"] += 1
    pending_by_type = {dt: int(n) for dt, n in db.execute(
        select(DV.doc_type, func.count(DV.id)).where(DV.deleted.is_(False), DV.status == S.PENDING_REVIEW)
        .group_by(DV.doc_type)).all()}
    return {
        "counts_by_status": counts,
        "counts_by_tab": {
            "queue": counts.get(S.PENDING_REVIEW.value, 0),
            "spot_checks": spot,
            "decided": counts.get(S.APPROVED.value, 0) + counts.get(S.REJECTED.value, 0) + counts.get(S.AUTO_APPROVED.value, 0),
        },
        "overdue": overdue,
        "window_days": window_days,
        "decided_in_window": len(decided),
        "avg_time_to_decision_hours": round(sum(durations) / len(durations), 2) if durations else None,
        "auto_approval_rate": round(len(auto) / len(decided), 4) if decided else None,
        "shadow_agreement": [{
            "doc_type": dt, "human_decided_with_auto_proposal": a["total"], "human_approved": a["approved"],
            "agreement_rate": round(a["approved"] / a["total"], 4) if a["total"] else None,
        } for dt, a in sorted(agreement.items())],
        "pending_by_doc_type": pending_by_type,
    }
