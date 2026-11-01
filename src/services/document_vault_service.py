"""
Document vault: every live document of a ship as one streamed ZIP.

The DB is only queried up front (build_vault_entries); streaming then reads S3 objects chunk by chunk
and writes them into a zip written to an unseekable sink, so at most ~one chunk is held in memory.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, Iterator, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.core.app_logging import logger
from src.core.settings.compliance_settings import compliance_settings
from src.models.compliance import CustomsDeclaration, CustomsDocument
from src.models.models import Container, Organization, Ship, ShipDocument, ShipItem, ShipItemDocument
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum
from src.services.document import s3_service
from src.services.s3_service import S3_BUCKET_NAME
from src.services.ship_access import ACCESS_TRANSPORTER, ShipAccess

_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe(name: Optional[str], fallback: str = "x") -> str:
    name = _SAFE.sub("_", (name or "").strip()).strip("._")
    return (name or fallback)[:80]


def _ext(file_ext: Optional[str]) -> str:
    if not file_ext:
        return ""
    return file_ext if file_ext.startswith(".") else f".{file_ext}"


def _object_key(file_path: str) -> str:
    # Public uploads store a full URL; private ones store the object key
    if file_path.startswith("http"):
        marker = ".amazonaws.com/"
        idx = file_path.find(marker)
        if idx >= 0:
            return file_path[idx + len(marker):]
    return file_path


@dataclass
class VaultEntry:
    arcname: str
    key: str
    category: str
    document_id: int
    document_type: str
    uploaded_at: Optional[datetime]
    file_ext: Optional[str] = None


def build_vault_entries(db: Session, access: ShipAccess) -> List[VaultEntry]:
    ship: Ship = access.ship
    entries: List[VaultEntry] = []
    transporter_only = access.kind == ACCESS_TRANSPORTER

    if not transporter_only:
        # 01 - shipment documents (BL, packing list, ...)
        for d in db.scalars(select(ShipDocument).where(
            ShipDocument.ship_id == ship.id, ShipDocument.deleted.is_(False)
        ).order_by(ShipDocument.id)).all():
            dtype = d.document_type.value.lower()
            entries.append(VaultEntry(
                arcname=f"01_shipment_documents/{dtype}_{d.id}{_ext(d.file_ext)}",
                key=_object_key(d.file_path), category="shipment", document_id=d.id,
                document_type=dtype, uploaded_at=d.created_at, file_ext=_ext(d.file_ext),
            ))

        # 02 - customs documents, one folder per declaration
        rows = db.execute(
            select(CustomsDocument, CustomsDeclaration)
            .join(CustomsDeclaration, CustomsDeclaration.id == CustomsDocument.declaration_id)
            .where(
                CustomsDocument.ship_id == ship.id,
                CustomsDocument.deleted.is_(False),
                CustomsDeclaration.deleted.is_(False),
            ).order_by(CustomsDeclaration.id, CustomsDocument.id)
        ).all()
        for d, decl in rows:
            folder = _safe(f"{decl.customs_office.value}_{decl.declaration_number or f'declaration-{decl.id}'}")
            entries.append(VaultEntry(
                arcname=f"02_customs/{folder}/{d.document_type.value}_{d.id}{_ext(d.file_ext)}",
                key=_object_key(d.file_path), category="customs", document_id=d.id,
                document_type=d.document_type.value, uploaded_at=d.created_at, file_ext=_ext(d.file_ext),
            ))

    # 03 - delivery documents per ship item / container
    stmt = (
        select(ShipItemDocument, ShipItem, Organization, Container)
        .join(ShipItem, ShipItem.id == ShipItemDocument.ship_item_id)
        .join(Organization, Organization.id == ShipItem.transporter_id)
        .outerjoin(Container, Container.id == ShipItemDocument.container_id)
        .where(
            ShipItemDocument.ship_id == ship.id,
            ShipItemDocument.deleted.is_(False),
            ShipItem.deleted.is_(False),
        )
        .order_by(ShipItem.id, ShipItemDocument.id)
    )
    if transporter_only:
        stmt = stmt.where(
            ShipItem.id.in_(access.transporter_ship_item_ids or [0]),
            ShipItem.transporter_id == access.caller.organization_id,
        )
    for d, item, transporter, container in db.execute(stmt).all():
        item_folder = _safe(f"item_{item.id}_{transporter.name or transporter.id}")
        sub = _safe(f"container_{container.container_number}") if container else "all_containers"
        dtype = d.document_type.value
        # Proof of payment (shipper -> transporter direct payment) gets its own folder
        is_pop = d.document_type == ShipItemDocumentTypeEnum.PROOF_OF_PAYMENT
        folder, category = ("04_payment", "payment") if is_pop else ("03_delivery", "delivery")
        entries.append(VaultEntry(
            arcname=f"{folder}/{item_folder}/{sub}/{dtype}_{d.id}{_ext(d.file_ext)}",
            key=_object_key(d.file_path), category=category, document_id=d.id,
            document_type=dtype, uploaded_at=d.created_at, file_ext=_ext(d.file_ext),
        ))

    # Prefix with the tracking number and de-duplicate names
    root = _safe(ship.tracking_number, f"ship_{ship.id}")
    seen: Dict[str, int] = {}
    for e in entries:
        name = f"{root}/{e.arcname}"
        if name in seen:
            seen[name] += 1
            stem, dot, ext = name.rpartition(".")
            name = f"{stem}_{seen[name]}.{ext}" if dot else f"{name}_{seen[name]}"
        else:
            seen[name] = 0
        e.arcname = name
    return entries[: compliance_settings.vault_max_documents]


VAULT_DOWNLOAD_URL_SECONDS = 300


def presigned_download_url(entry: VaultEntry, expiration: int = VAULT_DOWNLOAD_URL_SECONDS) -> Optional[str]:
    """Short-lived download URL for one vault entry; None if presigning fails (listing still works)."""
    try:
        return s3_service.generate_download_url(
            entry.key, entry.file_ext or "", entry.arcname.rsplit("/", 1)[-1], expiration=expiration)
    except Exception as exc:
        logger.warning(f"document_vault: presigning {entry.category} document {entry.document_id} failed: {exc}")
        return None


class _Sink(io.RawIOBase):
    """Unseekable write target; zipfile then writes data descriptors (true streaming)."""

    def __init__(self):
        super().__init__()
        self._buf = bytearray()

    def writable(self) -> bool:
        return True

    def write(self, b) -> int:
        self._buf.extend(b)
        return len(b)

    def pop(self) -> bytes:
        data = bytes(self._buf)
        self._buf.clear()
        return data


def _zip_info(name: str, when: Optional[datetime]) -> zipfile.ZipInfo:
    when = when or datetime.now(timezone.utc)
    ts = when.timetuple()[:6]
    if ts[0] < 1980:
        ts = (1980, 1, 1, 0, 0, 0)
    info = zipfile.ZipInfo(name, date_time=ts)
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


def stream_vault_zip(entries: List[VaultEntry], root: str) -> Iterator[bytes]:
    """Sync generator (Starlette runs it in a threadpool). boto3 get_object, chunked."""
    sink = _Sink()
    chunk = compliance_settings.vault_s3_chunk_bytes
    manifest_rows = []
    with zipfile.ZipFile(sink, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as zf:
        for e in entries:
            status_txt = "ok"
            try:
                obj = s3_service.s3_client.get_object(Bucket=S3_BUCKET_NAME, Key=e.key)
                body = obj["Body"]
                with zf.open(_zip_info(e.arcname, e.uploaded_at), mode="w", force_zip64=True) as dest:
                    for part in body.iter_chunks(chunk_size=chunk):
                        dest.write(part)
                        out = sink.pop()
                        if out:
                            yield out
                body.close()
            except Exception as exc:  # noqa: BLE001
                status_txt = f"missing: {type(exc).__name__}"
                logger.warning("Vault: could not add %s (%s)", e.key, exc)
            manifest_rows.append([e.arcname, e.category, e.document_type, e.document_id,
                                  e.uploaded_at.isoformat() if e.uploaded_at else "", status_txt])
            out = sink.pop()
            if out:
                yield out

        text = io.StringIO()
        writer = csv.writer(text)
        writer.writerow(["file", "category", "document_type", "document_id", "uploaded_at", "status"])
        writer.writerows(manifest_rows)
        zf.writestr(_zip_info(f"{root}/manifest.csv", None), text.getvalue())
    out = sink.pop()
    if out:
        yield out
