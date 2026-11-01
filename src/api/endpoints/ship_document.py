from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status as http_status, Query
from typing import List, Optional
from src.api.schemas.ship_document import (
    ShipDocumentCreate,
    ShipDocumentCSUpdateRequest,
    ShipDocumentResponse,
    ShipDocumentPaginatedResponse
)
from src.core.security.dependencies import cs_only, get_current_user
from src.core.file_utils import validate_extension_from_filename
from src.domain.enums.document import ShipDocumentTypeEnum,DocumentStatusEnum
from src.domain.enums.ship import ShipStatusEnum
from src.models.models import Ship, ShipDocument
from src.repositories.ship_document_repository import ShipDocumentRepository
from src.repositories.ship_repository import ShipRepository
from src.repositories.dependencies import get_tenant_aware_repository, get_user_aware_repository
from src.services.document import DocumentService
from src.services.verification import service as verification_service

router = APIRouter()

cs_router = APIRouter(dependencies=[Depends(cs_only)])


@router.post("/", response_model=ShipDocumentResponse, status_code=http_status.HTTP_201_CREATED)
async def create_ship_document(
    ship_id: int,
    document_type: ShipDocumentTypeEnum = Form(..., description="Type of the document"),
    file: UploadFile = File(..., description="The document file to upload"),
    declared_fields: Optional[str] = Form(
        None, description="Optional JSON object with the key fields typed by the uploader (document verification)"
    ),
    current_user: dict = Depends(get_current_user),
    ship_repo: ShipRepository = Depends(get_tenant_aware_repository(ShipRepository)),
    document_repo: ShipDocumentRepository = Depends(get_tenant_aware_repository(ShipDocumentRepository))
):
    declared = verification_service.parse_declared_fields_form(declared_fields)
   
    file_ext = validate_extension_from_filename(file.filename)

    # Verify ship exists and belongs to the tenant (raises exception if not found)
    ship: Ship = ship_repo.get(ship_id)
    
    existing: Optional[ShipDocument] = document_repo.get_by_ship_id_and_type(ship_id, document_type.value)
    if existing and ship.status != ShipStatusEnum.CREATED:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail=f"Document of type '{document_type.value}' can no longer be replaced for this ship"
        )

    file_sha256 = await verification_service.compute_upload_sha256(file)
    file_path = str(await DocumentService.save_on_aws(file=file))

    async def _with_verification(doc: ShipDocument) -> ShipDocument:
        summary = await verification_service.record_upload(
            document_repo.db,
            subject_type=verification_service.ST.SHIP_DOCUMENT,
            subject_id=doc.id,
            doc_type=verification_service.doc_type_for_ship_document(document_type),
            organization_id=ship.organization_id,
            declared_fields=declared,
            file_sha256=file_sha256,
            uploaded_by_user_id=int(current_user["sub"]),
        )
        return verification_service.with_verification(doc, summary)

    # Re-upload of an existing type replaces the file and sends it back to CS review
    if existing:
        return await _with_verification(document_repo.update(existing.id, {
            "file_path": file_path,
            "file_ext": file_ext,
            "status": DocumentStatusEnum.PENDING,
            "rejection_reason": None,
        }))

    document = {
        "document_type": document_type,
        "file_path": file_path,
        "ship_id": ship_id,
        "file_ext": file_ext,
        # CS must review before the document counts towards the price request check
        "status": DocumentStatusEnum.PENDING,
    }

    # Create the document
    document = document_repo.create(document)
    return await _with_verification(document)


@router.get("/", response_model=ShipDocumentPaginatedResponse)
def list_ship_documents(
    ship_id: int,
    page: int = Query(1, ge=1, description="Page number"),
    per_page: int = Query(20, ge=1, le=100, description="Items per page"),
    document_type: Optional[str] = Query(None, description="Filter by document type"),
    status: Optional[str] = Query(None, description="Filter by status"),
    ship_repo: ShipRepository = Depends(get_tenant_aware_repository(ShipRepository)),
    document_repo: ShipDocumentRepository = Depends(get_tenant_aware_repository(ShipDocumentRepository))
):
   
    # Verify ship exists and belongs to the tenant (raises exception if not found)
    ship_repo.get(ship_id)
    
    # Build filters
    filters = {}
    if document_type:
        filters["document_type"] = document_type
    if status:
        filters["status"] = status
    
    # Get paginated documents
    items, total, page, per_page, pages = document_repo.paginated_list_by_ship(
        ship_id=ship_id,
        page=page,
        per_page=per_page,
        filters=filters
    )
    
    verification_service.attach_summaries(document_repo.db, verification_service.ST.SHIP_DOCUMENT, items)
    return ShipDocumentPaginatedResponse(
        items=items,
        total=total,
        page=page,
        per_page=per_page,
        pages=pages
    )


@router.get("/{document_id}", response_model=ShipDocumentResponse)
async def get_ship_document(
    ship_id: int,
    document_id: int,
    ship_repo: ShipRepository = Depends(get_tenant_aware_repository(ShipRepository)),
    document_repo: ShipDocumentRepository = Depends(get_tenant_aware_repository(ShipDocumentRepository))
):
    """
    Get a specific document for a ship.
    """
    # Verify ship exists and belongs to the tenant (raises exception if not found)
    ship_repo.get(ship_id)
    
    # Get the document (raises exception if not found)
    document: ShipDocument = document_repo.get(document_id)
    
    # Verify document belongs to the specified ship
    if document.ship_id != ship_id:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="Document not found for this ship"
        )
    
    verification_service.attach_summaries(document_repo.db, verification_service.ST.SHIP_DOCUMENT, [document])
    return await DocumentService.to_ship_document_response(doc=document)
    # return document


@router.delete("/{document_id}", status_code=http_status.HTTP_204_NO_CONTENT)
def soft_delete_ship_document(
    ship_id: int,
    document_id: int,
    ship_repo: ShipRepository = Depends(get_tenant_aware_repository(ShipRepository)),
    document_repo: ShipDocumentRepository = Depends(get_tenant_aware_repository(ShipDocumentRepository))
):
    """
    Soft delete a document for a ship.
    """
    # Verify ship exists and belongs to the tenant (raises exception if not found)
    ship_repo.get(ship_id)
    
    # Get the document (raises exception if not found)
    document = document_repo.get(document_id)
    
    # Verify document belongs to the specified ship
    if document.ship_id != ship_id:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail="Document not found for this ship"
        )
    
    # Soft delete the document
    document_repo.soft_delete(document_id)
    verification_service.supersede_for_subject(document_repo.db, verification_service.ST.SHIP_DOCUMENT, document_id)
    document_repo.db.commit()


@cs_router.patch(
    "/ship-documents/{document_id}",
    response_model=ShipDocumentResponse,
    summary="Review (approve / reject) a ship document for cs",
)
async def update_ship_document_for_cs(
    document_id: int,
    payload: ShipDocumentCSUpdateRequest,
    current_user: dict = Depends(get_current_user),
    document_repo: ShipDocumentRepository = Depends(get_user_aware_repository(ShipDocumentRepository)),
):
    document: ShipDocument = document_repo.get(id=document_id)

    # Same code path as POST /cs/verifications/{id}/approve|reject
    verification_service.review_ship_document(document, payload.status, payload.rejection_reason)
    verification = verification_service.sync_from_subject_decision(
        document_repo.db, verification_service.ST.SHIP_DOCUMENT, document.id, payload.status,
        int(current_user["sub"]), payload.rejection_reason,
    )

    document_repo.commit()
    document_repo.refresh(document)
    return await DocumentService.to_ship_document_response(
        doc=document, verification=verification_service.summary(verification))
