from fastapi import APIRouter, Depends, HTTPException, status as http_status, Query
from typing import List, Optional
from sqlalchemy.orm import Session
from src.api.schemas.ship_document import (
    ShipDocumentCreate,
    ShipDocumentResponse,
    ShipDocumentPaginatedResponse
)
from src.api.schemas.generic import GenericResponse
from src.repositories.ship_document_repository import ShipDocumentRepository
from src.repositories.ship_repository import ShipRepository
from src.repositories.dependencies import get_tenant_aware_repository
from src.core.exception.database_exceptions import DatabaseException

router = APIRouter()


@router.post("/", response_model=ShipDocumentResponse, status_code=http_status.HTTP_201_CREATED)
def create_ship_document(
    ship_id: int,
    document_data: ShipDocumentCreate,
    ship_repo: ShipRepository = Depends(get_tenant_aware_repository(ShipRepository)),
    document_repo: ShipDocumentRepository = Depends(get_tenant_aware_repository(ShipDocumentRepository))
):
    """
    Create a new document metadata for a ship.
    """
    try:
        # Verify ship exists and belongs to the tenant
        ship = ship_repo.get(ship_id)
        if not ship:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail="Ship not found"
            )
        
        # Check if document of this type already exists for the ship
        if document_repo.exists_for_ship(ship_id, document_data.document_type.value):
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail=f"Document of type '{document_data.document_type.value}' already exists for this ship"
            )
        
        # Create document data dict with ship_id from path parameter
        document_dict = document_data.model_dump()
        document_dict["ship_id"] = ship_id
        
        # Create the document
        document = document_repo.create(document_dict)
        return document
        
    except HTTPException:
        # Re-raise HTTPException so the specific error message is returned
        raise
    except DatabaseException as e:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create ship document"
        )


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
    """
    Get paginated list of documents for a specific ship.
    """
    try:
        # Verify ship exists and belongs to the tenant
        ship = ship_repo.get(ship_id)
        if not ship:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail="Ship not found"
            )
        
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
        
    except DatabaseException as e:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to list ship documents"
        )


@router.get("/{document_id}", response_model=ShipDocumentResponse)
def get_ship_document(
    ship_id: int,
    document_id: int,
    ship_repo: ShipRepository = Depends(get_tenant_aware_repository(ShipRepository)),
    document_repo: ShipDocumentRepository = Depends(get_tenant_aware_repository(ShipDocumentRepository))
):
    """
    Get a specific document for a ship.
    """
    try:
        # Verify ship exists and belongs to the tenant
        ship = ship_repo.get(ship_id)
        if not ship:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail="Ship not found"
            )
        
        # Get the document
        document = document_repo.get(document_id)
        if not document:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail="Document not found"
            )
        
        # Verify document belongs to the specified ship
        if document.ship_id != ship_id:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail="Document not found for this ship"
            )
        
        return document
        
    except DatabaseException as e:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to get ship document"
        )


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
    try:
        # Verify ship exists and belongs to the tenant
        ship = ship_repo.get(ship_id)
        if not ship:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail="Ship not found"
            )
        
        # Get the document
        document = document_repo.get(document_id)
        if not document:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail="Document not found"
            )
        
        # Verify document belongs to the specified ship
        if document.ship_id != ship_id:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail="Document not found for this ship"
            )
        
        # Soft delete the document
        success = document_repo.soft_delete(document_id)
        if not success:
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail="Failed to delete document"
            )
        
    except DatabaseException as e:
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
    except Exception as e:
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete ship document"
        )
