"""
Compliance calendar: expiry dates of libre, insurance, annual inspection (bolo), licences, GPS subscriptions.

Sources:
    manual      - entered by the transporter (insurance, bolo, ...)
    document    - synced (read-only) from document.expired_at
    gps_device  - synced (read-only) from gps_device.expire_date
The sync never writes to document / gps_device.

Checks for assignment endpoints:
    is_truck_compliant(db_session, truck_id)  -> ComplianceCheckResult
    is_driver_compliant(db_session, driver_id) -> ComplianceCheckResult
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.api.schemas.compliance import (
    ComplianceCheckResult,
    ComplianceIssue,
    ComplianceItemCreateRequest,
    ComplianceItemResponse,
    ComplianceItemUpdateRequest,
)
from src.core.exceptions import CustomHTTPException
from src.core.settings.compliance_settings import compliance_settings
from src.domain.enums.compliance import (
    ComplianceEntityTypeEnum,
    ComplianceItemSourceEnum,
    ComplianceItemTypeEnum,
)
from src.domain.enums.document import DocumentEntityType, DocumentTypeEnum
from src.models.compliance import ComplianceItem
from src.models.models import Document, Driver, GPSDevice, Organization, Truck
from src.services.demurrage_service import local_today, to_local_date

EXPIRED_KEY = "expired"

DOCUMENT_TYPE_MAP = {
    DocumentTypeEnum.LIBRE: ComplianceItemTypeEnum.LIBRE,
    DocumentTypeEnum.DRIVER_LICENSE: ComplianceItemTypeEnum.DRIVER_LICENSE,
    DocumentTypeEnum.TRADE_LICENCE: ComplianceItemTypeEnum.TRADE_LICENCE,
    DocumentTypeEnum.DRIVER_ID: ComplianceItemTypeEnum.OTHER,
    DocumentTypeEnum.AUTHORISED_CONTACT_PERSON_COMPANY_ID: ComplianceItemTypeEnum.OTHER,
    DocumentTypeEnum.OTHER: ComplianceItemTypeEnum.OTHER,
}

ENTITY_MODELS = {
    ComplianceEntityTypeEnum.TRUCK: Truck,
    ComplianceEntityTypeEnum.DRIVER: Driver,
    ComplianceEntityTypeEnum.GPS_DEVICE: GPSDevice,
    ComplianceEntityTypeEnum.ORGANIZATION: Organization,
}


def _aware(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def days_left(expires_at: datetime, today: Optional[date] = None) -> int:
    return (to_local_date(expires_at) - (today or local_today())).days


# ---------------------------------------------------------------- labels / responses

def _entity_labels(db: Session, items: Iterable[ComplianceItem]) -> Dict[Tuple[ComplianceEntityTypeEnum, int], str]:
    by_type: Dict[ComplianceEntityTypeEnum, set] = {}
    for i in items:
        by_type.setdefault(i.entity_type, set()).add(i.entity_id)
    labels: Dict[Tuple[ComplianceEntityTypeEnum, int], str] = {}
    for etype, ids in by_type.items():
        model = ENTITY_MODELS[etype]
        for obj in db.scalars(select(model).where(model.id.in_(list(ids)))).all():
            if etype == ComplianceEntityTypeEnum.TRUCK:
                label = obj.plate_number
            elif etype == ComplianceEntityTypeEnum.DRIVER:
                label = " ".join(p for p in (obj.first_name, obj.last_name) if p) or obj.phone_number
            elif etype == ComplianceEntityTypeEnum.GPS_DEVICE:
                label = obj.device_name or obj.imei_number
            else:
                label = obj.name
            labels[(etype, obj.id)] = label
    return labels


def to_responses(db: Session, items: List[ComplianceItem], today: Optional[date] = None) -> List[ComplianceItemResponse]:
    labels = _entity_labels(db, items)
    out = []
    for i in items:
        r = ComplianceItemResponse.model_validate(i)
        r.entity_label = labels.get((i.entity_type, i.entity_id))
        r.days_left = days_left(i.expires_at, today)
        r.last_reminded_at = i.last_reminded_at or {}
        out.append(r)
    return out


# ---------------------------------------------------------------- calendar / CRUD (org-scoped)

def calendar(db: Session, organization_id: int, window_days: int, entity_type=None, item_type=None):
    today = local_today()
    # end of the window on the local calendar
    horizon = datetime.combine(today + timedelta(days=window_days + 1), datetime.min.time(),
                               tzinfo=timezone(timedelta(hours=compliance_settings.local_utc_offset_hours)))
    stmt = select(ComplianceItem).where(
        ComplianceItem.organization_id == organization_id,
        ComplianceItem.deleted.is_(False),
        ComplianceItem.expires_at < horizon,
    )
    if entity_type is not None:
        stmt = stmt.where(ComplianceItem.entity_type == entity_type)
    if item_type is not None:
        stmt = stmt.where(ComplianceItem.item_type == item_type)
    items = list(db.scalars(stmt.order_by(ComplianceItem.expires_at)).all())
    responses = to_responses(db, items, today)
    overdue = [r for r in responses if r.days_left is not None and r.days_left < 0]
    upcoming = [r for r in responses if r.days_left is not None and r.days_left >= 0]
    return today, overdue, upcoming


def list_items(db: Session, organization_id: int, page: int, per_page: int, entity_type=None, entity_id=None,
               item_type=None, source=None):
    stmt = select(ComplianceItem).where(
        ComplianceItem.organization_id == organization_id, ComplianceItem.deleted.is_(False)
    )
    if entity_type is not None:
        stmt = stmt.where(ComplianceItem.entity_type == entity_type)
    if entity_id is not None:
        stmt = stmt.where(ComplianceItem.entity_id == entity_id)
    if item_type is not None:
        stmt = stmt.where(ComplianceItem.item_type == item_type)
    if source is not None:
        stmt = stmt.where(ComplianceItem.source == source)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    items = list(db.scalars(stmt.order_by(ComplianceItem.expires_at).offset((page - 1) * per_page).limit(per_page)).all())
    pages = (total + per_page - 1) // per_page if total else 0
    return items, total, pages


def get_item_or_404(db: Session, organization_id: int, item_id: int) -> ComplianceItem:
    item = db.scalars(select(ComplianceItem).where(
        ComplianceItem.id == item_id,
        ComplianceItem.organization_id == organization_id,
        ComplianceItem.deleted.is_(False),
    )).first()
    if not item:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Compliance item not found", code="COMPLIANCE_ITEM_NOT_FOUND")
    return item


def _resolve_entity(db: Session, organization_id: int, entity_type: ComplianceEntityTypeEnum, entity_id: Optional[int]) -> int:
    if entity_type == ComplianceEntityTypeEnum.ORGANIZATION:
        return organization_id
    if entity_id is None:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "entity_id is required", code="COMPLIANCE_ENTITY_REQUIRED")
    model = ENTITY_MODELS[entity_type]
    obj = db.scalars(select(model).where(
        model.id == entity_id, model.organization_id == organization_id, model.deleted.is_(False)
    )).first()
    if not obj:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, f"{entity_type.value} not found",
                                  code="COMPLIANCE_ENTITY_NOT_FOUND")
    return obj.id


def _check_document(db: Session, organization_id: int, document_id: Optional[int]) -> None:
    if document_id is None:
        return
    ok = db.scalar(select(Document.id).where(
        Document.id == document_id, Document.organization_id == organization_id, Document.deleted.is_(False)
    ))
    if not ok:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Document not found", code="DOCUMENT_NOT_FOUND")


def create_item(db: Session, organization_id: int, req: ComplianceItemCreateRequest) -> ComplianceItem:
    entity_id = _resolve_entity(db, organization_id, req.entity_type, req.entity_id)
    _check_document(db, organization_id, req.document_id)
    item = ComplianceItem(
        entity_type=req.entity_type, entity_id=entity_id, organization_id=organization_id,
        item_type=req.item_type, title=req.title, reference_number=req.reference_number,
        expires_at=_aware(req.expires_at), document_id=req.document_id, notes=req.notes,
        source=ComplianceItemSourceEnum.MANUAL, last_reminded_at={},
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def _ensure_manual(item: ComplianceItem) -> None:
    if item.source != ComplianceItemSourceEnum.MANUAL:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"This item is synced from {item.source.value}; update the {item.source.value} instead",
            code="COMPLIANCE_ITEM_SYNCED",
        )


def update_item(db: Session, organization_id: int, item_id: int, req: ComplianceItemUpdateRequest) -> ComplianceItem:
    item = get_item_or_404(db, organization_id, item_id)
    _ensure_manual(item)
    data = req.model_dump(exclude_unset=True)
    if "document_id" in data:
        _check_document(db, organization_id, data["document_id"])
    for k, v in data.items():
        if v is None and k in ("item_type", "expires_at"):
            continue
        if k == "expires_at":
            v = _aware(v)
            if v != _aware(item.expires_at):
                item.last_reminded_at = {}  # renewed: remind again for the new date
        setattr(item, k, v)
    db.commit()
    db.refresh(item)
    return item


def delete_item(db: Session, organization_id: int, item_id: int) -> None:
    item = get_item_or_404(db, organization_id, item_id)
    _ensure_manual(item)
    item.deleted = True
    db.commit()


# ---------------------------------------------------------------- sync job (read-only on sources)

def _upsert_synced(db: Session, existing: Dict[str, ComplianceItem], source_ref: str, **fields) -> str:
    item = existing.get(source_ref)
    if item is None:
        db.add(ComplianceItem(source_ref=source_ref, last_reminded_at={}, **fields))
        return "created"
    changed = False
    if item.deleted:
        item.deleted = False
        changed = True
    if _aware(item.expires_at) != _aware(fields["expires_at"]):
        item.last_reminded_at = {}
        changed = True
    for k, v in fields.items():
        if getattr(item, k) != v:
            setattr(item, k, v)
            changed = True
    return "updated" if changed else "unchanged"


def sync_from_sources(db: Session) -> Dict[str, Any]:
    """Mirror document.expired_at and gps_device.expire_date into compliance_item. Commits."""
    stats = {"created": 0, "updated": 0, "unchanged": 0, "removed": 0}
    existing = {
        i.source_ref: i for i in db.scalars(
            select(ComplianceItem).where(ComplianceItem.source_ref.is_not(None))
        ).all()
    }
    seen: set = set()

    # Documents: keep only the latest (by expiry) live document per entity + type
    docs = db.scalars(select(Document).where(
        Document.deleted.is_(False), Document.expired_at.is_not(None)
    ).order_by(Document.expired_at.desc())).all()
    latest: Dict[Tuple, Document] = {}
    for d in docs:
        if d.entity_type == DocumentEntityType.TRUCK and d.truck_id:
            key = (ComplianceEntityTypeEnum.TRUCK, d.truck_id, d.document_type)
        elif d.entity_type == DocumentEntityType.DRIVER and d.driver_id:
            key = (ComplianceEntityTypeEnum.DRIVER, d.driver_id, d.document_type)
        elif d.entity_type == DocumentEntityType.ORGANIZATION:
            key = (ComplianceEntityTypeEnum.ORGANIZATION, d.organization_id, d.document_type)
        else:
            continue
        latest.setdefault(key, d)

    for (etype, eid, dtype), d in latest.items():
        ref = f"document:{d.id}"
        seen.add(ref)
        result = _upsert_synced(
            db, existing, ref,
            entity_type=etype, entity_id=eid, organization_id=d.organization_id,
            item_type=DOCUMENT_TYPE_MAP.get(dtype, ComplianceItemTypeEnum.OTHER),
            title=dtype.value.replace("_", " ").title(),
            expires_at=_aware(d.expired_at), document_id=d.id, source=ComplianceItemSourceEnum.DOCUMENT,
        )
        stats[result] += 1

    for dev in db.scalars(select(GPSDevice).where(GPSDevice.deleted.is_(False), GPSDevice.expire_date.is_not(None))).all():
        ref = f"gps_device:{dev.id}"
        seen.add(ref)
        result = _upsert_synced(
            db, existing, ref,
            entity_type=ComplianceEntityTypeEnum.GPS_DEVICE, entity_id=dev.id, organization_id=dev.organization_id,
            item_type=ComplianceItemTypeEnum.GPS_SUBSCRIPTION, title="GPS subscription",
            expires_at=_aware(dev.expire_date), document_id=None, source=ComplianceItemSourceEnum.GPS_DEVICE,
        )
        stats[result] += 1

    # Source gone (deleted, superseded by a newer document, expiry cleared) -> hide the mirrored item
    for ref, item in existing.items():
        if ref not in seen and not item.deleted:
            item.deleted = True
            stats["removed"] += 1

    db.commit()
    return stats


# ---------------------------------------------------------------- reminders

@dataclass
class ComplianceReminder:
    item: ComplianceItem
    key: str
    days_left: int


def reminder_key(left: int, last: Dict[str, Any]) -> Optional[str]:
    """Bucket for today (30/7/1 days before, or expired); None if that bucket was already sent."""
    if left <= 0:
        key = EXPIRED_KEY
    else:
        key = None
        for t in sorted(compliance_settings.compliance_reminder_days):
            if left <= t:
                key = str(t)
                break
        if key is None:
            return None
    return None if key in (last or {}) else key


def find_due_reminders(db: Session, today: Optional[date] = None) -> List[ComplianceReminder]:
    today = today or local_today()
    max_days = max(compliance_settings.compliance_reminder_days or [0])
    horizon = datetime.combine(today + timedelta(days=max_days + 1), datetime.min.time(), tzinfo=timezone.utc)
    items = db.scalars(select(ComplianceItem).where(
        ComplianceItem.deleted.is_(False), ComplianceItem.expires_at < horizon
    )).all()
    out = []
    for item in items:
        left = days_left(item.expires_at, today)
        key = reminder_key(left, item.last_reminded_at or {})
        if key:
            out.append(ComplianceReminder(item=item, key=key, days_left=left))
    return out


def mark_reminded(r: ComplianceReminder) -> None:
    """Record this bucket and every earlier (larger) bucket, so a late-created item doesn't get 30d after 7d."""
    now = datetime.now(timezone.utc).isoformat()
    last = dict(r.item.last_reminded_at or {})
    keys = [str(t) for t in compliance_settings.compliance_reminder_days]
    if r.key == EXPIRED_KEY:
        for k in keys:
            last.setdefault(k, now)
    else:
        for k in keys:
            if int(k) >= int(r.key):
                last.setdefault(k, now)
    last[r.key] = now
    r.item.last_reminded_at = last  # reassign so SQLAlchemy sees the JSONB change


def reminder_context(r: ComplianceReminder, label: Optional[str]) -> Dict[str, Any]:
    i = r.item
    return {
        "item_id": i.id,
        "item_type": i.item_type.value,
        "title": i.title,
        "entity_type": i.entity_type.value,
        "entity_id": i.entity_id,
        "entity_label": label,
        "expires_at": _aware(i.expires_at).isoformat(),
        "days_left": r.days_left,
        "reminder": r.key,
        "expired": r.key == EXPIRED_KEY,
    }


def labels_for(db: Session, items: Iterable[ComplianceItem]):
    return _entity_labels(db, list(items))


# ---------------------------------------------------------------- compliance checks

def _check(db: Session, entity_pairs: List[Tuple[ComplianceEntityTypeEnum, int]], required: List[str]) -> ComplianceCheckResult:
    now = datetime.now(timezone.utc)
    issues: List[ComplianceIssue] = []
    present: Dict[str, bool] = {}
    for etype, eid in entity_pairs:
        items = db.scalars(select(ComplianceItem).where(
            ComplianceItem.entity_type == etype,
            ComplianceItem.entity_id == eid,
            ComplianceItem.deleted.is_(False),
        )).all()
        # Latest expiry per item type wins (a renewed insurance supersedes the old row)
        latest: Dict[ComplianceItemTypeEnum, ComplianceItem] = {}
        for i in items:
            cur = latest.get(i.item_type)
            if cur is None or _aware(i.expires_at) > _aware(cur.expires_at):
                latest[i.item_type] = i
        for itype, i in latest.items():
            if _aware(i.expires_at) <= now:
                issues.append(ComplianceIssue(item_id=i.id, item_type=itype.value, entity_type=etype.value,
                                              entity_id=eid, reason="expired", expires_at=i.expires_at))
            else:
                present[itype.value] = True
    primary_type, primary_id = entity_pairs[0]
    for req in required:
        if not present.get(req) and not any(x.item_type == req for x in issues):
            issues.append(ComplianceIssue(item_type=req, entity_type=primary_type.value, entity_id=primary_id,
                                          reason="missing"))
    return ComplianceCheckResult(compliant=not issues, issues=issues)


def is_truck_compliant(db_session: Session, truck_id: int) -> ComplianceCheckResult:
    """Truck items + its GPS device subscription. Not compliant if any (latest) item is expired or a required one is missing."""
    pairs = [(ComplianceEntityTypeEnum.TRUCK, truck_id)]
    gps_id = db_session.scalar(select(Truck.gps_device_id).where(Truck.id == truck_id))
    if gps_id:
        pairs.append((ComplianceEntityTypeEnum.GPS_DEVICE, gps_id))
    return _check(db_session, pairs, list(compliance_settings.required_truck_items))


def is_driver_compliant(db_session: Session, driver_id: int) -> ComplianceCheckResult:
    return _check(db_session, [(ComplianceEntityTypeEnum.DRIVER, driver_id)],
                  list(compliance_settings.required_driver_items))
