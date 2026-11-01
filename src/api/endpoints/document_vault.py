"""
Document vault: "download all" for a ship.

Suggested mount: api_router.include_router(document_vault.router, prefix="/document-vault", tags=["DocumentVault"])

Access: shipper owner, assigned clearing agent, CS/admin -> all documents;
        transporter -> only the ship item documents of their own items.
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from src.core.security.dependencies import require_roles
from src.domain.enums.user import UserTypeEnum
from src.services.document_vault_service import (
    VAULT_DOWNLOAD_URL_SECONDS,
    _safe,
    build_vault_entries,
    presigned_download_url,
    stream_vault_zip,
)
from src.services.ship_access import Caller, authorize_ship, get_audited_db, get_caller

vault_guard = require_roles(
    UserTypeEnum.SHIPPER.value,
    UserTypeEnum.CLEARING_AGENT.value,
    UserTypeEnum.TRANSPORTER.value,
    UserTypeEnum.CUSTOMER_SUPPORT.value,
    UserTypeEnum.ADMIN.value,
)

router = APIRouter(dependencies=[Depends(vault_guard)])


class VaultEntryResponse(BaseModel):
    file: str
    category: str
    document_type: str
    document_id: int
    # Short-lived presigned download URL (expires after download_url_expires_in seconds)
    download_url: Optional[str] = None
    download_url_expires_in: Optional[int] = None
    uploaded_at: Optional[datetime] = None


class VaultListResponse(BaseModel):
    status: bool = True
    ship_id: int
    tracking_number: Optional[str] = None
    total: int
    items: List[VaultEntryResponse]


@router.get("/ships/{ship_id}", response_model=VaultListResponse, summary="What the ZIP download would contain")
def list_ship_vault(
    ship_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    access = authorize_ship(db, caller, ship_id)
    entries = build_vault_entries(db, access)
    return VaultListResponse(
        ship_id=ship_id, tracking_number=access.ship.tracking_number, total=len(entries),
        items=[VaultEntryResponse(file=e.arcname, category=e.category, document_type=e.document_type,
                                  document_id=e.document_id, download_url=presigned_download_url(e),
                                  download_url_expires_in=VAULT_DOWNLOAD_URL_SECONDS,
                                  uploaded_at=e.uploaded_at) for e in entries],
    )


@router.get(
    "/ships/{ship_id}/download",
    response_class=StreamingResponse,
    summary="Download every document of a ship as a ZIP (streamed)",
)
def download_ship_vault(
    ship_id: int,
    caller: Caller = Depends(get_caller),
    db: Session = Depends(get_audited_db),
):
    access = authorize_ship(db, caller, ship_id)
    entries = build_vault_entries(db, access)  # all DB work happens before streaming starts
    root = _safe(access.ship.tracking_number, f"ship_{ship_id}")
    return StreamingResponse(
        stream_vault_zip(entries, root),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{root}_documents.zip"',
            "Cache-Control": "no-store",
        },
    )
