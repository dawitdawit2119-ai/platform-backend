"""
Proof of payment (PoP) for shipments where the shipper pays the transporter the freight directly
(off-platform). The shipper uploads a receipt per ship item (or container); the transporter of that
item reviews it (pending -> approved / rejected with a reason); CS / admin have read-only access.

PoP is independent of the platform settlement flow (src/services/settlement_service.py): it never
creates payables, payouts or invoice lines and is not a delivery requirement.

Every function receives an already-authorized caller; access is resolved with `resolve_item_access`
which compares the caller's organization from the JWT against the ship owner / item transporter.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from fastapi import UploadFile, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased

from src.core.app_logging import logger
from src.core.exceptions import CustomHTTPException
from src.core.file_utils import validate_extension_from_filename
from src.domain.enums.document import DocumentStatusEnum
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum, ShipItemStatusEnum
from src.domain.enums.user import UserTypeEnum
from src.models.models import Organization, Ship, ShipItem, ShipItemContainer, ShipItemDocument, User
from src.services.document import (
    DocumentService,
    ship_item_document_extras,
    ship_item_document_file_name,
    ship_item_document_uploader,
)
from src.services.notifications import NotificationEvent, build_notification_message
from src.services.ship_access import Caller, is_ship_owner

POP = ShipItemDocumentTypeEnum.PROOF_OF_PAYMENT

# The shipper may upload a PoP once the item is accepted (and any time after, incl. delivered)
POP_UPLOAD_ITEM_STATUSES = (
    ShipItemStatusEnum.ACCEPTED_BY_SHIPPER,
    ShipItemStatusEnum.STARTED,
    ShipItemStatusEnum.PICKED_UP,
    ShipItemStatusEnum.DELIVERED,
)
POP_MAX_ITEMS_PER_UPLOAD = 50
REVIEW_STATUSES = (DocumentStatusEnum.PENDING, DocumentStatusEnum.APPROVED, DocumentStatusEnum.REJECTED)
EXPORT_MAX_ROWS = 10000

KIND_STAFF = "staff"
KIND_SHIPPER = "shipper"
KIND_TRANSPORTER = "transporter"
STAFF_ROLES = (UserTypeEnum.CUSTOMER_SUPPORT.value, UserTypeEnum.ADMIN.value)


# --------------------------------------------------------------------------- parsing

def _err(code_status: int, message: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(code_status, message, code=code)


def parse_document_status(value: Optional[str]) -> Optional[DocumentStatusEnum]:
    """Case-insensitive: 'PENDING', 'pending', 'Rejected' ... ; None / '' / 'all' -> None."""
    if value is None:
        return None
    v = str(value).strip()
    if not v or v.lower() == "all":
        return None
    for member in DocumentStatusEnum:
        if v.lower() in (member.value, member.name.lower()):
            return member
    raise _err(status.HTTP_400_BAD_REQUEST,
               f"Invalid document status '{value}'. Allowed: {', '.join(m.value for m in DocumentStatusEnum)}",
               "INVALID_DOCUMENT_STATUS")


def parse_document_type(value: Optional[str]) -> Optional[ShipItemDocumentTypeEnum]:
    """Case-insensitive: 'PROOF_OF_PAYMENT', 'proof_of_payment' ... ; None / '' / 'all' -> None."""
    if value is None:
        return None
    v = str(value).strip()
    if not v or v.lower() == "all":
        return None
    for member in ShipItemDocumentTypeEnum:
        if v.lower() in (member.value, member.name.lower()):
            return member
    raise _err(status.HTTP_400_BAD_REQUEST,
               f"Invalid document type '{value}'. Allowed: {', '.join(m.value for m in ShipItemDocumentTypeEnum)}",
               "INVALID_DOCUMENT_TYPE")


def split_csv(value: Optional[str]) -> List[str]:
    return [p.strip() for p in (value or "").split(",") if p.strip()]


# --------------------------------------------------------------------------- access

@dataclass
class ItemAccess:
    ship_item: ShipItem
    ship: Ship
    kind: str
    caller: Caller


def _item_not_found() -> CustomHTTPException:
    # Same 404 for "missing" and "not yours" so other tenants' ids are not revealed
    return _err(status.HTTP_404_NOT_FOUND, "Ship item not found", "SHIP_ITEM_NOT_FOUND")


def _doc_not_found() -> CustomHTTPException:
    return _err(status.HTTP_404_NOT_FOUND, "Document not found", "DOCUMENT_NOT_FOUND")


def resolve_item_access(db: Session, caller: Caller, ship_item_id: int,
                        allow: Sequence[str] = (KIND_STAFF, KIND_SHIPPER, KIND_TRANSPORTER)) -> ItemAccess:
    item = db.get(ShipItem, ship_item_id)
    if item is None or item.deleted:
        raise _item_not_found()
    ship = db.get(Ship, item.ship_id)
    if ship is None or ship.deleted:
        raise _item_not_found()

    if caller.role in STAFF_ROLES:
        if KIND_STAFF in allow:
            return ItemAccess(item, ship, KIND_STAFF, caller)
        raise _item_not_found()
    if caller.organization_id is None:
        raise _item_not_found()
    if caller.role == UserTypeEnum.SHIPPER.value:
        if KIND_SHIPPER in allow and is_ship_owner(ship, caller.organization_id):
            return ItemAccess(item, ship, KIND_SHIPPER, caller)
        raise _item_not_found()
    if caller.role == UserTypeEnum.TRANSPORTER.value:
        if KIND_TRANSPORTER in allow and item.transporter_id == caller.organization_id:
            return ItemAccess(item, ship, KIND_TRANSPORTER, caller)
        raise _item_not_found()
    raise _item_not_found()


def get_item_document(db: Session, access: ItemAccess, document_id: int) -> ShipItemDocument:
    """Document of the (already authorized) ship item. Deleted documents: staff only."""
    doc = db.get(ShipItemDocument, document_id)
    if doc is None or doc.ship_item_id != access.ship_item.id:
        raise _doc_not_found()
    if doc.deleted and access.kind != KIND_STAFF:
        raise _doc_not_found()
    return doc


def filter_item_documents(
    docs: Iterable[ShipItemDocument],
    *,
    status_: Optional[DocumentStatusEnum] = None,
    document_type: Optional[ShipItemDocumentTypeEnum] = None,
    container_id: Optional[int] = None,
) -> List[ShipItemDocument]:
    out = [d for d in docs if not d.deleted]
    if container_id is not None:
        out = [d for d in out if d.container_id == container_id]
    if status_ is not None:
        out = [d for d in out if d.status == status_]
    if document_type is not None:
        out = [d for d in out if d.document_type == document_type]
    return sorted(out, key=lambda d: d.id)


# --------------------------------------------------------------------------- upload (shipper)

@dataclass
class PopUploadOutcome:
    documents: List[ShipItemDocument]
    messages: List[Dict[str, Any]]


async def upload_proof_of_payment(
    db: Session,
    caller: Caller,
    *,
    ship_item_ids: Sequence[int],
    file: UploadFile,
    container_id: Optional[int] = None,
) -> PopUploadOutcome:
    """
    One receipt covering one or more ship items of the caller's own ships: the file is stored once
    and one PENDING proof-of-payment document is created per ship item. Earlier PoP documents are
    kept (several receipts per item are allowed; rejected ones stay visible for support). Commits.
    """
    if caller.role != UserTypeEnum.SHIPPER.value or caller.organization_id is None:
        raise _err(status.HTTP_403_FORBIDDEN, "Only shippers can upload proof of payment", "ACCESS_DENIED")

    ids: List[int] = []
    for i in ship_item_ids or []:
        if i not in ids:
            ids.append(int(i))
    if not ids:
        raise _err(status.HTTP_400_BAD_REQUEST, "At least one ship item is required", "SHIP_ITEM_IDS_REQUIRED")
    if len(ids) > POP_MAX_ITEMS_PER_UPLOAD:
        raise _err(status.HTTP_400_BAD_REQUEST,
                   f"At most {POP_MAX_ITEMS_PER_UPLOAD} ship items per upload", "TOO_MANY_SHIP_ITEMS")
    if container_id is not None and len(ids) != 1:
        raise _err(status.HTTP_400_BAD_REQUEST,
                   "container_id can only be used when uploading for a single ship item", "CONTAINER_REQUIRES_SINGLE_ITEM")

    accesses = [resolve_item_access(db, caller, i, allow=(KIND_SHIPPER,)) for i in ids]
    for a in accesses:
        if a.ship_item.status not in POP_UPLOAD_ITEM_STATUSES:
            raise _err(
                status.HTTP_400_BAD_REQUEST,
                f"Proof of payment can only be uploaded for accepted ship items. Ship item {a.ship_item.id} "
                f"status: {a.ship_item.status.value}. Allowed: {', '.join(s.value for s in POP_UPLOAD_ITEM_STATUSES)}",
                "SHIP_ITEM_STATUS_NOT_ALLOWED",
            )

    if container_id is not None:
        link = db.scalars(select(ShipItemContainer.id).where(
            ShipItemContainer.ship_item_id == ids[0],
            ShipItemContainer.container_id == container_id,
            ShipItemContainer.deleted.is_(False),
        )).first()
        if link is None:
            raise _err(status.HTTP_400_BAD_REQUEST,
                       f"Container {container_id} does not belong to ship item {ids[0]}", "CONTAINER_NOT_IN_SHIP_ITEM")

    if not file or not file.filename:
        raise _err(status.HTTP_400_BAD_REQUEST, "No file selected", "FILE_REQUIRED")
    file_ext = validate_extension_from_filename(file.filename)
    file_name = file.filename.replace("\\", "/").split("/")[-1][:255]

    # Upload first (once); a failed upload creates nothing
    file_path = str(await DocumentService.save_on_aws(file=file))

    docs: List[ShipItemDocument] = []
    try:
        for a in accesses:
            doc = ShipItemDocument(
                ship_item_id=a.ship_item.id,
                ship_id=a.ship.id,
                container_id=container_id,
                document_type=POP,
                status=DocumentStatusEnum.PENDING,
                file_path=file_path,
                file_ext=file_ext,
                file_name=file_name,
                uploaded_by_user_id=caller.user_id,
                # stamped with the shipper organization (the uploader)
                organization_id=caller.organization_id,
            )
            db.add(doc)
            docs.append(doc)
        db.flush()
        db.commit()
    except Exception:
        db.rollback()
        raise
    for d in docs:
        db.refresh(d)

    return PopUploadOutcome(documents=docs, messages=_uploaded_messages(db, accesses, docs))


def _org_name(db: Session, org_id: Optional[int]) -> Optional[str]:
    if org_id is None:
        return None
    org = db.get(Organization, org_id)
    return org.name if org else None


def _uploaded_messages(db: Session, accesses: List[ItemAccess], docs: List[ShipItemDocument]) -> List[Dict[str, Any]]:
    """One pop_uploaded notification per (transporter organization, ship)."""
    groups: Dict[Tuple[int, int], List[Tuple[ItemAccess, ShipItemDocument]]] = {}
    for a, d in zip(accesses, docs):
        groups.setdefault((a.ship_item.transporter_id, a.ship.id), []).append((a, d))
    messages = []
    for (transporter_id, _ship_id), pairs in groups.items():
        ship = pairs[0][0].ship
        item_ids = [a.ship_item.id for a, _ in pairs]
        ctx = {
            "ship_id": ship.id,
            "tracking_number": ship.tracking_number,
            "ship_item_id": item_ids[0],
            "ship_item_ids": item_ids,
            "item_count": len(item_ids),
            "document_ids": [d.id for _, d in pairs],
            "shipper_name": _org_name(db, ship.shipper_id),
            "dedupe_key": "pop_uploaded:" + ",".join(str(d.id) for _, d in pairs),
        }
        messages.append(build_notification_message(
            NotificationEvent.POP_UPLOADED, [{"organization_id": transporter_id}], ctx))
    return messages


# --------------------------------------------------------------------------- review (transporter)

@dataclass
class PopReviewOutcome:
    document: ShipItemDocument
    changed: bool
    messages: List[Dict[str, Any]]


def review_proof_of_payment(
    db: Session,
    access: ItemAccess,
    doc: ShipItemDocument,
    *,
    new_status: DocumentStatusEnum,
    rejection_reason: Optional[str],
) -> PopReviewOutcome:
    """Transporter approves / rejects a PoP on its own ship item. Re-review is allowed. Commits."""
    if access.kind != KIND_TRANSPORTER or access.ship_item.transporter_id != access.caller.organization_id:
        raise _item_not_found()
    if doc.deleted:
        raise _doc_not_found()
    if doc.document_type != POP:
        raise _err(status.HTTP_400_BAD_REQUEST,
                   "Only proof of payment documents can be reviewed", "NOT_PROOF_OF_PAYMENT")
    if new_status not in (DocumentStatusEnum.APPROVED, DocumentStatusEnum.REJECTED):
        raise _err(status.HTTP_400_BAD_REQUEST, "status must be 'approved' or 'rejected'", "INVALID_DOCUMENT_STATUS")
    reason = (rejection_reason or "").strip() or None
    if new_status == DocumentStatusEnum.REJECTED and not reason:
        raise _err(status.HTTP_400_BAD_REQUEST, "rejection_reason is required when rejecting", "REJECTION_REASON_REQUIRED")
    if new_status == DocumentStatusEnum.APPROVED:
        reason = None

    if doc.status == new_status and (doc.rejection_reason or None) == reason:
        return PopReviewOutcome(doc, False, [])

    try:
        doc.status = new_status
        doc.rejection_reason = reason[:500] if reason else None
        doc.reviewed_by_user_id = access.caller.user_id
        doc.reviewed_at = datetime.now(timezone.utc)
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(doc)

    ship = access.ship
    ctx = {
        "ship_id": ship.id,
        "tracking_number": ship.tracking_number,
        "ship_item_id": access.ship_item.id,
        "document_id": doc.id,
        "review_status": new_status.value,
        "approved": new_status == DocumentStatusEnum.APPROVED,
        "reason": doc.rejection_reason,
        "transporter_name": _org_name(db, access.ship_item.transporter_id),
        "dedupe_key": f"pop_reviewed:{doc.id}:{new_status.value}:{doc.reviewed_at.isoformat()}",
    }
    message = build_notification_message(NotificationEvent.POP_REVIEWED, [{"organization_id": ship.shipper_id}], ctx)
    return PopReviewOutcome(doc, True, [message])


async def publish_messages(messages: List[Dict[str, Any]], sqs_client=None) -> None:
    """After commit. Never raises (a notification problem must not fail the request)."""
    if not messages:
        return
    try:
        from src.notifications.outbox import publish_many_or_enqueue

        await publish_many_or_enqueue(sqs_client, None, messages)
    except Exception as exc:  # pragma: no cover - defensive
        logger.error(f"proof_of_payment: publishing notifications failed: {exc}")


# --------------------------------------------------------------------------- read models

def status_summary(db: Session, ship_item_id: int, document_type: Optional[ShipItemDocumentTypeEnum]) -> Dict[str, Any]:
    stmt = select(ShipItemDocument.status, func.count(ShipItemDocument.id)).where(
        ShipItemDocument.ship_item_id == ship_item_id,
        ShipItemDocument.deleted.is_(False),
    ).group_by(ShipItemDocument.status)
    if document_type is not None:
        stmt = stmt.where(ShipItemDocument.document_type == document_type)
    counts: Dict[str, int] = {s.name: 0 for s in REVIEW_STATUSES}
    for st, n in db.execute(stmt).all():
        counts[st.name] = counts.get(st.name, 0) + int(n)
    return {
        "ship_item_id": ship_item_id,
        "document_type": document_type.value if document_type else None,
        "status_counts": counts,
        "total_documents": sum(counts.values()),
    }


def required_check(db: Session, ship_item_id: int, types: List[ShipItemDocumentTypeEnum],
                   statuses: List[DocumentStatusEnum]) -> Dict[str, Any]:
    found = set(db.scalars(select(ShipItemDocument.document_type).where(
        ShipItemDocument.ship_item_id == ship_item_id,
        ShipItemDocument.deleted.is_(False),
        ShipItemDocument.document_type.in_(types),
        ShipItemDocument.status.in_(statuses),
    ).distinct()).all())
    required = [t.value for t in types]
    found_v = [t.value for t in types if t in found]
    missing = [t.value for t in types if t not in found]
    return {
        "ship_item_id": ship_item_id,
        "has_required_documents": not missing,
        "required_document_types": required,
        "allowed_statuses": [s.value for s in statuses],
        "found_document_types": found_v,
        "missing_document_types": missing,
    }


def _user_labels(db: Session, user_ids: Iterable[Optional[int]]) -> Dict[int, Tuple[str, str]]:
    ids = {i for i in user_ids if i}
    if not ids:
        return {}
    rows = db.execute(select(User.id, User.username, User.user_type).where(User.id.in_(ids))).all()
    return {uid: (uname, getattr(utype, "value", str(utype)).upper()) for uid, uname, utype in rows}


def document_history(db: Session, access: ItemAccess, doc: ShipItemDocument) -> Dict[str, Any]:
    """Lifecycle of one document, from its own upload / review / deletion fields."""
    users = _user_labels(db, [doc.uploaded_by_user_id, doc.reviewed_by_user_id])
    uploader = ship_item_document_uploader(doc)
    up_user, up_role = users.get(doc.uploaded_by_user_id, (uploader, uploader.upper()))
    history = [{
        "action": "UPLOAD",
        "timestamp": doc.created_at,
        "user": up_user,
        "user_role": up_role,
        "details": f"Document uploaded: {ship_item_document_file_name(doc)}",
        "document_id": doc.id,
    }]
    if doc.reviewed_at is not None:
        rv_user, rv_role = users.get(doc.reviewed_by_user_id, ("Transporter", "TRANSPORTER"))
        details = f"Status changed from PENDING to {doc.status.name}"
        if doc.status == DocumentStatusEnum.REJECTED and doc.rejection_reason:
            details += f". Reason: {doc.rejection_reason}"
        history.append({
            "action": "STATUS_CHANGE", "timestamp": doc.reviewed_at, "user": rv_user,
            "user_role": rv_role, "details": details, "document_id": doc.id,
        })
    if doc.deleted:
        history.append({
            "action": "DELETE", "timestamp": doc.updated_at, "user": None, "user_role": None,
            "details": "Document deleted or replaced", "document_id": doc.id,
        })
    return {"document_id": doc.id, "history": history}


async def payment_summary(db: Session, access: ItemAccess) -> Dict[str, Any]:
    item, ship = access.ship_item, access.ship
    docs = [d for d in item.ship_item_documents if d.document_type == POP and not d.deleted]
    docs.sort(key=lambda d: d.created_at or datetime.min.replace(tzinfo=timezone.utc))
    transporter_name = _org_name(db, item.transporter_id)
    users = _user_labels(db, [d.reviewed_by_user_id for d in docs])

    statuses = {d.status for d in docs}
    if DocumentStatusEnum.APPROVED in statuses:
        payment_status = "VERIFIED"
    elif DocumentStatusEnum.PENDING in statuses:
        payment_status = "PENDING"
    elif DocumentStatusEnum.REJECTED in statuses:
        payment_status = "REJECTED"
    else:
        payment_status = "NOT_UPLOADED"

    documents, timeline = [], []
    for d in docs:
        reviewed = d.reviewed_at is not None and d.status in (DocumentStatusEnum.APPROVED, DocumentStatusEnum.REJECTED)
        verified_by = None
        if reviewed:
            verified_by = users.get(d.reviewed_by_user_id, (transporter_name or "Transporter", ""))[0]
        try:
            url = await DocumentService.to_ship_item_document_response(doc=d)
            presigned = url.presigned_url
        except Exception:
            presigned = None
        documents.append({
            "id": d.id,
            "document_type": d.document_type.value,
            "file_name": ship_item_document_file_name(d),
            "status": d.status.value,
            "upload_date": d.created_at,
            "uploader": ship_item_document_uploader(d),
            "container_id": d.container_id,
            "rejection_reason": d.rejection_reason,
            "verified_by": verified_by,
            "verified_date": d.reviewed_at if reviewed else None,
            "presigned_url": presigned,
        })
        timeline.append({"event": "PROOF_UPLOADED", "timestamp": d.created_at, "document_id": d.id,
                         "uploader": ship_item_document_uploader(d)})
        if reviewed:
            ev = "PAYMENT_VERIFIED" if d.status == DocumentStatusEnum.APPROVED else "PROOF_REJECTED"
            entry = {"event": ev, "timestamp": d.reviewed_at, "document_id": d.id, "verified_by": verified_by}
            if d.rejection_reason:
                entry["reason"] = d.rejection_reason
            timeline.append(entry)
    timeline.sort(key=lambda e: e["timestamp"] or datetime.min.replace(tzinfo=timezone.utc))

    return {
        "ship_item_id": item.id,
        "shipment_id": ship.id,
        "tracking_number": ship.tracking_number,
        "customer_name": _org_name(db, ship.shipper_id),
        "transporter_name": transporter_name,
        "total_amount": item.computed_price,
        "currency": item.currency or "ETB",
        "payment_status": payment_status,
        "payment_documents": documents,
        "payment_timeline": timeline,
    }


# --------------------------------------------------------------------------- cross-item listings

def _like(term: str) -> str:
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def search_documents(
    db: Session,
    *,
    search_term: Optional[str] = None,
    document_type: Optional[ShipItemDocumentTypeEnum] = None,
    status_: Optional[DocumentStatusEnum] = None,
    transporter_org_id: Optional[int] = None,
    ship_id: Optional[int] = None,
    ship_item_id: Optional[int] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    limit: int = 50,
    offset: int = 0,
) -> Tuple[List[Tuple[ShipItemDocument, ShipItem, Ship, Organization, Organization]], int]:
    """
    Documents joined with their item / ship / shipper / transporter. `transporter_org_id` scopes the
    result to one transporter's items (transporter batch view); CS passes None (all tenants).
    """
    Shipper = aliased(Organization)
    Transporter = aliased(Organization)
    base = (
        select(ShipItemDocument, ShipItem, Ship, Shipper, Transporter)
        .join(ShipItem, ShipItem.id == ShipItemDocument.ship_item_id)
        .join(Ship, Ship.id == ShipItemDocument.ship_id)
        .outerjoin(Shipper, Shipper.id == Ship.shipper_id)
        .outerjoin(Transporter, Transporter.id == ShipItem.transporter_id)
        .where(ShipItemDocument.deleted.is_(False), ShipItem.deleted.is_(False), Ship.deleted.is_(False))
    )
    if transporter_org_id is not None:
        base = base.where(ShipItem.transporter_id == transporter_org_id)
    if document_type is not None:
        base = base.where(ShipItemDocument.document_type == document_type)
    if status_ is not None:
        base = base.where(ShipItemDocument.status == status_)
    if ship_id is not None:
        base = base.where(ShipItemDocument.ship_id == ship_id)
    if ship_item_id is not None:
        base = base.where(ShipItemDocument.ship_item_id == ship_item_id)
    if date_from is not None:
        base = base.where(ShipItemDocument.created_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to is not None:
        base = base.where(ShipItemDocument.created_at < datetime.combine(date_to + timedelta(days=1), time.min,
                                                                         tzinfo=timezone.utc))
    term = (search_term or "").strip()
    if term:
        conds = [Ship.tracking_number.ilike(_like(term), escape="\\"),
                 Shipper.name.ilike(_like(term), escape="\\"),
                 Transporter.name.ilike(_like(term), escape="\\"),
                 ShipItemDocument.file_name.ilike(_like(term), escape="\\")]
        if term.isdigit():
            n = int(term)
            conds += [ShipItemDocument.ship_item_id == n, ShipItemDocument.ship_id == n, ShipItemDocument.id == n]
        base = base.where(or_(*conds))

    total = db.scalar(select(func.count()).select_from(base.order_by(None).subquery())) or 0
    rows = db.execute(
        base.order_by(ShipItemDocument.created_at.desc(), ShipItemDocument.id.desc()).limit(limit).offset(offset)
    ).all()
    return [tuple(r) for r in rows], int(total)


async def to_document_with_item(doc: ShipItemDocument, item: ShipItem, ship: Ship,
                                shipper: Optional[Organization], transporter: Optional[Organization]) -> Dict[str, Any]:
    base = (await DocumentService.to_ship_item_document_response(doc=doc)).model_dump()
    base["ship_item"] = {
        "id": item.id,
        "shipment_id": ship.id,
        "ship_id": ship.id,
        "tracking_number": ship.tracking_number,
        "customer_name": shipper.name if shipper else None,
        "transporter_id": item.transporter_id,
        "transporter_name": transporter.name if transporter else None,
        "price": item.computed_price,
        "currency": item.currency,
        "status": item.status.value if item.status else None,
    }
    return base


def document_stats(db: Session, *, transporter_org_id: int, document_type: Optional[ShipItemDocumentTypeEnum] = POP,
                   ship_id: Optional[int] = None) -> Dict[str, int]:
    stmt = (
        select(ShipItemDocument.status, func.count(ShipItemDocument.id))
        .join(ShipItem, ShipItem.id == ShipItemDocument.ship_item_id)
        .where(ShipItemDocument.deleted.is_(False), ShipItem.deleted.is_(False),
               ShipItem.transporter_id == transporter_org_id)
        .group_by(ShipItemDocument.status)
    )
    if document_type is not None:
        stmt = stmt.where(ShipItemDocument.document_type == document_type)
    if ship_id is not None:
        stmt = stmt.where(ShipItemDocument.ship_id == ship_id)
    out = {"pending": 0, "approved": 0, "rejected": 0}
    for st, n in db.execute(stmt).all():
        if st.value in out:
            out[st.value] += int(n)
    out["total"] = sum(out.values())
    return out


EXPORT_COLUMNS = ["id", "ship_item_id", "ship_id", "tracking_number", "customer_name", "transporter_name",
                  "document_type", "status", "file_name", "upload_date", "uploader", "container_id",
                  "rejection_reason", "reviewed_at"]


def export_rows(rows) -> List[Dict[str, Any]]:
    out = []
    for doc, item, ship, shipper, transporter in rows:
        out.append({
            "id": doc.id,
            "ship_item_id": doc.ship_item_id,
            "ship_id": doc.ship_id,
            "tracking_number": ship.tracking_number,
            "customer_name": shipper.name if shipper else None,
            "transporter_name": transporter.name if transporter else None,
            "document_type": doc.document_type.value,
            "status": doc.status.value,
            "file_name": ship_item_document_file_name(doc),
            "upload_date": doc.created_at.isoformat() if doc.created_at else None,
            "uploader": ship_item_document_uploader(doc),
            "container_id": doc.container_id,
            "rejection_reason": doc.rejection_reason,
            "reviewed_at": doc.reviewed_at.isoformat() if doc.reviewed_at else None,
        })
    return out


def rows_to_csv(rows: List[Dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=EXPORT_COLUMNS, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    for r in rows:
        # Neutralise spreadsheet formula injection in free-text cells
        safe = {k: (("'" + v) if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v) for k, v in r.items()}
        writer.writerow(safe)
    return buf.getvalue()
