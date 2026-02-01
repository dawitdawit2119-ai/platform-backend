from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from typing import List, Optional
from src.core.api_utils import build_filters
from src.core.security.dependencies import cs_only
from src.models.models import AuditLog
from src.api.schemas.audit_log import AuditLogPaginatedResponse, AuditLogRead, AuditLogCreate, AuditLogBase
from src.repositories.audit_log_repository import AuditLogRepository
from src.repositories.dependencies import get_tenant_aware_repository


get_audit_log_repo = get_tenant_aware_repository(AuditLogRepository)

router = APIRouter(dependencies=[Depends(cs_only)])


@router.get(
    "/{id}",
    response_model=AuditLogRead,
    summary="Get audit log by ID",
)
def get_audit_log(id: int,
                   repo: AuditLogRepository = Depends(get_audit_log_repo)):
        return repo.get(id=id)


@router.get(
    "",
    response_model=AuditLogPaginatedResponse,
    summary="List audit logs",
)
def list_audit_logs(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    table_name: Optional[str] = Query(None),
    record_id: Optional[int] = Query(None),
    user_id: Optional[int] = Query(None),
    action: Optional[str] = Query(None),
    repo: AuditLogRepository = Depends(get_audit_log_repo),
):
    
    filters = build_filters(
        table_name=table_name,
        record_id=record_id,
        user_id=user_id,
        action=action
    )

    items, total, page, per_page, pages = repo.paginated_list(
        page=page, per_page=per_page, filters=filters
    )

    return AuditLogPaginatedResponse(
        status=True,
        message="Drivers fetched successfully",
        items=items,
        total=total,
        page=page,
        pages=pages,
        per_page=per_page
    )