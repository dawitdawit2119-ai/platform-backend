"""
Telegram POD -> ShipItemDocument.

When a transporter / CS confirms a TelegramUpload, the file is downloaded from Telegram
(getFile + download; the mock provider returns a placeholder PNG so this works offline),
uploaded to S3 through DocumentService and recorded as an APPROVED ShipItemDocument, with the
same rules as the transporter upload endpoint (POST /ship-item/{id}/documents/):

- the ship item must be STARTED or PICKED_UP and the ship in an active status
- a container (optional) must belong to the ship item; an interchange document needs a
  returning container (and stops its detention clock)
- older documents of the same type at the same level are soft-deleted
  (container level: same container; ship-item level: every document of that type)
- organization_id = the ship item's transporter organization

Idempotent: the upload row is locked and `ship_item_document_id` is set once; a second confirm
returns the existing link (and removes the S3 copy it just made).
"""
from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Optional

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.core.exceptions import CustomHTTPException
from src.domain.enums.document import DocumentStatusEnum
from src.domain.enums.engagement import TelegramUploadStatusEnum
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum, ShipItemStatusEnum

DOCUMENT_ALLOWED_ITEM_STATUSES = (ShipItemStatusEnum.STARTED, ShipItemStatusEnum.PICKED_UP)

_MIME_TO_EXT = {"image/jpeg": ".jpg", "image/jpg": ".jpg", "image/png": ".png", "application/pdf": ".pdf"}
_EXT_TO_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".pdf": "application/pdf"}


def _log():
    from src.core.app_logging import logger

    return logger


@dataclass
class PodTarget:
    ship_item_id: int
    ship_id: int
    transporter_id: int
    document_type: ShipItemDocumentTypeEnum
    container_id: Optional[int]


def validate_pod_target(db: Session, upload, document_type: Optional[ShipItemDocumentTypeEnum] = None,
                        container_id: Optional[int] = None) -> PodTarget:
    """Same rules as the transporter upload endpoint. Raises CustomHTTPException."""
    from src.domain.ship_status import ACTIVE_SHIP_STATUSES
    from src.models.models import Container, Ship, ShipItem, ShipItemContainer

    item = db.get(ShipItem, upload.ship_item_id)
    if item is None or item.deleted:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Ship item not found", code="SHIP_ITEM_NOT_FOUND")
    if item.status not in DOCUMENT_ALLOWED_ITEM_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Document upload is only allowed after ship item has started. "
            f"Current ship item status: {item.status.value}. Required status: started or picked_up",
            code="SHIP_ITEM_STATUS_NOT_ALLOWED",
        )
    ship = db.get(Ship, item.ship_id)
    if ship is None or ship.deleted or ship.status not in ACTIVE_SHIP_STATUSES:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Document upload is only allowed while the shipment is active.",
            code="SHIP_NOT_ACTIVE",
        )

    doc_type = document_type or upload.document_type or ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY
    if doc_type == ShipItemDocumentTypeEnum.PROOF_OF_PAYMENT:
        # Shipper-only document with its own review flow; never created from a transporter/driver upload
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST,
                                  "Proof of payment cannot be created from a Telegram upload",
                                  code="POP_UPLOAD_NOT_ALLOWED")
    cid = container_id if container_id is not None else upload.container_id
    if cid is not None:
        link = db.scalars(select(ShipItemContainer.id).where(
            ShipItemContainer.ship_item_id == item.id,
            ShipItemContainer.container_id == cid,
            ShipItemContainer.deleted.is_(False),
        )).first()
        if link is None:
            raise CustomHTTPException(status.HTTP_400_BAD_REQUEST,
                                      f"Container {cid} does not belong to ship item {item.id}",
                                      code="CONTAINER_NOT_IN_SHIP_ITEM")
        container = db.get(Container, cid)
        if doc_type == ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT and not (container and container.is_returning):
            raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "Container is not returning",
                                      code="CONTAINER_NOT_RETURNING")
    return PodTarget(item.id, item.ship_id, item.transporter_id, doc_type, cid)


def file_extension(mime_type: Optional[str], file_path: Optional[str], upload_mime: Optional[str] = None) -> str:
    """Pick an allowed extension (.jpg / .png / .pdf). Raises CustomHTTPException if unsupported."""
    for mime in (mime_type, upload_mime):
        ext = _MIME_TO_EXT.get((mime or "").lower())
        if ext:
            return ext
    suffix = PurePosixPath(file_path or "").suffix.lower()
    if suffix in _EXT_TO_MIME:
        return ".jpg" if suffix == ".jpeg" else suffix
    raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "Unsupported file type; send a photo or a PDF",
                              code="TELEGRAM_UPLOAD_UNSUPPORTED_FILE")


async def _download(upload_id: int, file_id: str):
    from src.core.settings.notification_settings import notification_settings as cfg
    from src.notifications.providers import get_telegram_file_provider

    try:
        return await get_telegram_file_provider(cfg).download_file(file_id, max_bytes=cfg.telegram_pod_max_bytes)
    except RuntimeError as exc:
        _log().warning(f"telegram POD {upload_id}: download failed ({str(exc)[:120]})")
        raise CustomHTTPException(status.HTTP_502_BAD_GATEWAY, "Could not fetch the file from Telegram",
                                  code="TELEGRAM_FILE_UNAVAILABLE")


async def _store_on_s3(content: bytes, ext: str, filename: str) -> str:
    from fastapi import UploadFile
    from starlette.datastructures import Headers

    from src.services.document import DocumentService

    upload_file = UploadFile(file=io.BytesIO(content), filename=f"{filename}{ext}",
                             headers=Headers({"content-type": _EXT_TO_MIME[ext]}))
    return str(await DocumentService.save_on_aws(file=upload_file))


async def _discard_s3(key: str) -> None:
    from src.services.document import DocumentService

    try:
        await DocumentService.delete_file(key)
    except Exception:
        _log().warning("telegram POD: could not delete an orphan S3 object")


async def confirm_telegram_upload(db: Session, upload_id: int, *, reviewer_user_id: int, note: Optional[str] = None,
                                  document_type: Optional[ShipItemDocumentTypeEnum] = None,
                                  container_id: Optional[int] = None):
    """
    Confirm a POD upload (caller already checked tenant scope) and create its ShipItemDocument.
    Commits. Returns the TelegramUpload row (refreshed).
    """
    from src.models.engagement import TelegramUpload
    from src.models.models import ShipItemDocument

    upload = db.get(TelegramUpload, upload_id)
    if upload is None or upload.deleted:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Upload not found", code="TELEGRAM_UPLOAD_NOT_FOUND")
    if upload.ship_item_document_id is not None:
        return upload  # already turned into a document
    if upload.status == TelegramUploadStatusEnum.REJECTED:
        raise CustomHTTPException(status.HTTP_409_CONFLICT, "Upload already reviewed",
                                  code="TELEGRAM_UPLOAD_ALREADY_REVIEWED")

    target = validate_pod_target(db, upload, document_type, container_id)
    file_id, upload_mime = upload.telegram_file_id, upload.mime_type
    db.rollback()  # no open transaction across the network calls below

    tg_file = await _download(upload_id, file_id)
    ext = file_extension(tg_file.mime_type, tg_file.file_path, upload_mime)
    key = await _store_on_s3(tg_file.content, ext, f"pod_{target.ship_item_id}_{upload_id}")

    try:
        row = db.scalars(select(TelegramUpload).where(TelegramUpload.id == upload_id).with_for_update()).first()
        if row is None or row.deleted:
            raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Upload not found", code="TELEGRAM_UPLOAD_NOT_FOUND")
        if row.ship_item_document_id is not None:  # a concurrent confirm won
            db.rollback()
            await _discard_s3(key)
            db.refresh(row)
            return row
        if row.status == TelegramUploadStatusEnum.REJECTED:
            raise CustomHTTPException(status.HTTP_409_CONFLICT, "Upload already reviewed",
                                      code="TELEGRAM_UPLOAD_ALREADY_REVIEWED")
        # Re-check the item / ship state inside the transaction
        target = validate_pod_target(db, row, target.document_type, target.container_id)

        existing = db.scalars(select(ShipItemDocument).where(
            ShipItemDocument.ship_item_id == target.ship_item_id,
            ShipItemDocument.document_type == target.document_type,
            ShipItemDocument.deleted.is_(False),
        )).all()
        for doc in existing:
            if target.container_id is None or doc.container_id == target.container_id:
                doc.deleted = True

        doc = ShipItemDocument(
            ship_item_id=target.ship_item_id,
            ship_id=target.ship_id,
            container_id=target.container_id,
            document_type=target.document_type,
            status=DocumentStatusEnum.APPROVED,
            file_path=key,
            file_ext=ext,
            organization_id=target.transporter_id,
        )
        db.add(doc)
        db.flush()

        row.status = TelegramUploadStatusEnum.CONFIRMED
        row.review_note = note if note is not None else row.review_note
        row.reviewed_by_user_id = reviewer_user_id
        row.reviewed_at = datetime.now(timezone.utc)
        row.document_type = target.document_type
        row.container_id = target.container_id
        row.ship_item_document_id = doc.id

        if target.document_type == ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT:
            from src.models.models import Container, ShipItem
            from src.services import demurrage_service

            if target.container_id is not None:
                targets = [target.container_id]
            else:
                item = db.get(ShipItem, target.ship_item_id)
                targets = [c.id for c in item.containers if isinstance(c, Container) and c.is_returning]
            for cid in targets:
                demurrage_service.on_empty_container_returned(db, cid, doc.created_at or row.reviewed_at)
        db.commit()
    except Exception:
        db.rollback()
        await _discard_s3(key)
        raise
    db.refresh(row)
    return row


__all__ = ["confirm_telegram_upload", "validate_pod_target", "file_extension", "DOCUMENT_ALLOWED_ITEM_STATUSES"]
