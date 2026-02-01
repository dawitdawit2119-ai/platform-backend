from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status as http_status, Query
from typing import List, Optional
from src.api.schemas.ship_document import (
    ShipDocumentCreate,
    ShipDocumentResponse,
    ShipDocumentPaginatedResponse
)
from src.core.file_utils import validate_extension_from_filename
from src.domain.enums.document import ShipDocumentTypeEnum,DocumentStatusEnum
from src.models.models import Ship, ShipDocument
from src.repositories.ship_document_repository import ShipDocumentRepository
from src.repositories.ship_repository import ShipRepository
from src.repositories.dependencies import get_tenant_aware_repository
from src.services.document import DocumentService

router = APIRouter()

# cs_router = 



@router.post("/", response_model=ShipDocumentResponse, status_code=http_status.HTTP_201_CREATED)
async def create_ship_document(
    ship_id: int,
    document_type: ShipDocumentTypeEnum = Form(..., description="Type of the document"),
    file: UploadFile = File(..., description="The document file to upload"),
    ship_repo: ShipRepository = Depends(get_tenant_aware_repository(ShipRepository)),
    document_repo: ShipDocumentRepository = Depends(get_tenant_aware_repository(ShipDocumentRepository))
):
   
    file_ext = validate_extension_from_filename(file.filename)

    # Verify ship exists and belongs to the tenant (raises exception if not found)
    ship: Ship = ship_repo.get(ship_id)
    
    # Check if document of this type already exists for the ship
    if document_repo.exists_for_ship(ship_id, document_type.value):
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail=f"Document of type '{document_type.value}' already exists for this ship"
        )
    
    document = {
        "document_type": document_type,
        "file_path": str(await DocumentService.save_on_aws(file=file)),
        "ship_id": ship_id,
        "file_ext": file_ext,
        "status":DocumentStatusEnum.APPROVED

        

    }
    
    # Create the document
    document = document_repo.create(document)
    return document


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
