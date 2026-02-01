# api/truck_router.py
from datetime import date
from pathlib import Path
import uuid
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status, Query
from typing import Dict, Any, List, Optional
# from sqlalchemy.orm import Session
from src.api.schemas.document import DocumentResponse
from src.api.schemas.generic import GenericCUDResponse, GenericResponse
from src.api.schemas.truck import TruckCreate, TruckPaginatedResponse, TruckStatusEnum, TruckTypeEnum, TruckUpdate, TruckRead
# from src.models.models import Truck
from src.core.api_utils import build_filters
from src.core.file_utils import validate_extension_from_filename
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import transporter_only
from src.domain.enums.document import DocumentEntityType, DocumentTypeEnum,DocumentStatusEnum
from src.models.models import Document, Truck
from src.repositories.dependencies import get_tenant_aware_repository
from src.repositories.document_repository import DocumentRepository
from src.repositories.truck_repository import TruckRepository
from src.services.document import DocumentService
# from dependencies import get_db, get_current_organization_id  # your auth/tenant dependency

router = APIRouter(dependencies=[Depends(transporter_only)])

get_truck_repo = get_tenant_aware_repository(TruckRepository)
get_document_repo = get_tenant_aware_repository(DocumentRepository)

# Allowed document types
valid_docs = [
     DocumentTypeEnum.LIBRE,
     DocumentTypeEnum.OTHER,
]

@router.post("/", status_code=status.HTTP_201_CREATED)
def create_truck(
    req: TruckCreate,
    repo: TruckRepository = Depends(get_truck_repo)
):
    return GenericCUDResponse(
        status=True,
        success_message="Truck created successfully",
        result=TruckRead.model_validate(repo.create(req.model_dump())).model_dump()
    )

@router.get("/{id}", response_model=TruckRead)
def get_truck(
    id: int,
    repo: TruckRepository = Depends(get_truck_repo)
):
    truck = repo.get(id)
    if not truck:
        raise HTTPException(status_code=404, detail="Truck not found")
    return truck

@router.patch("/{id}")
def update(
    id: int,
    req: TruckUpdate,
    repo: TruckRepository = Depends(get_truck_repo)
):
    update_data = req.model_dump(exclude_unset=True)
    return GenericCUDResponse(
        status=True,
        success_message="Updated successfully",
        result=TruckRead.model_validate(repo.update(id, update_data))
    )

@router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_truck(
    id: int,
    repo: TruckRepository = Depends(get_truck_repo)
):
    success = repo.soft_delete(id)
    if not success:
        raise HTTPException(status_code=404, detail="Truck not found or already deleted")
    return None

@router.get("/", response_model=TruckPaginatedResponse)
def list_trucks(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    # Filters - all optional
    status: Optional[TruckStatusEnum] = None,
    truck_type: Optional[TruckTypeEnum] = None,
    vin: Optional[str] = None,
    plate_number: Optional[str] = None,
    make: Optional[str] = None,
    model: Optional[str] = None,
    year: Optional[int] = None,
    color: Optional[str] = None,
    capacity_quintal: Optional[int] = None,
    registration_date: Optional[date] = None,
    gov_id: Optional[str] = None,
    gps_device_id: Optional[int] = None,
    assigend: Optional[bool] = None,
    repo: TruckRepository = Depends(get_truck_repo),
):
    filters = build_filters(
        status=status,
        truck_type=truck_type,
        vin=vin,
        plate_number=plate_number,
        make=make,
        model=model,
        year=year,
        color=color,
        capacity_quintal=capacity_quintal,
        registration_date=registration_date,
        gov_id=gov_id,
        gps_device_id=gps_device_id,
        assigend=assigend
    )

    items, total, page, per_page, pages = repo.paginated_list(page=page, per_page=per_page, filters=filters)

    return TruckPaginatedResponse(
        status=True,
        message="Trucks fetched successfully",
        items=items,
        total=total,
        page=page,
        pages=pages,
        per_page=per_page
    )



@router.post(
    "/{id}/documents",
    # response_model=DocumentResponse,  # or a pydantic response model if you prefer
    status_code=status.HTTP_201_CREATED,
    summary="Upload a single document attached to truck",
)
async def upload_document(
    id: int,
    document_type: DocumentTypeEnum = Form(..., description="Type of the document"),
    file: UploadFile = File(..., description="The document file to upload"),
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: TruckRepository = Depends(get_truck_repo)
):

    # Validate document type
    if document_type not in valid_docs:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Document type '{document_type.value}' is not allowed. Allowed types are: {[d.value for d in valid_docs]}",
            code="INVALID_DOCUMENT_TYPE"
        )

    truck = repo.get(id = id)
    file_ext = validate_extension_from_filename(file.filename)

    # Create Document record
    document = {
        "document_type": document_type,
        "file_path": str(await DocumentService.save_on_aws(file=file)),
        "truck_id": id,
        "entity_type": DocumentEntityType.TRUCK,
        "file_ext":file_ext,
        "status":DocumentStatusEnum.APPROVED

    }
    return repo_document.create(document)

@router.get(
    "/{id}/documents",
    # response_model=DocumentResponse,  # or a pydantic response model if you prefer
    status_code=status.HTTP_201_CREATED,
    summary="Get document attached to truck",
)
async def get_documents(
    id: int,
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: TruckRepository = Depends(get_truck_repo)
):
    truck: Truck = repo.get(id = id)
    return list(filter(lambda doc: not doc.deleted, truck.documents))

@router.get(
    "/{id}/documents/{document_id}",
    response_model=DocumentResponse,  # or a pydantic response model if you prefer
    status_code=status.HTTP_200_OK,
    summary="Get document attached to truck",
)
async def get_document(
    id: int,
    document_id: int,
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: TruckRepository = Depends(get_truck_repo)
):
    truck = repo.get(id = id)
    document = repo_document.get(id = document_id)

    return await DocumentService.to_document_response(doc=document)

@router.patch(
    "{id}/documents/{document_id}",
    # response_model=DocumentResponse,  # or a pydantic response model if you prefer
    summary="Update document",
)
async def update_document(
    id: int,
    document_id: int,
    document_type: Optional[DocumentTypeEnum] = Form(None, description="Type of the document"),
    file: Optional[UploadFile] = File(None, description="The document file to upload"),
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: TruckRepository = Depends(get_truck_repo)
):
    # --- FAIL FAST: Validate document_type first ---
    if document_type and document_type not in valid_docs:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Document type '{document_type.value}' is not allowed. Allowed types are: {[d.value for d in valid_docs]}",
            code="INVALID_DOCUMENT_TYPE"
        )

    truck = repo.get(id = id)
    document: Document = repo_document.get(id= document_id)
    if document.truck_id != truck.id: 
        raise HTTPException(status_code=403, detail="Forbidden: Document does not belong to the specified truck.")
    if file:
        file_ext = validate_extension_from_filename(file.filename)
        document.file_path = str(await DocumentService.save_on_aws(file=file))
        document.file_ext = file_ext

    if document_type:
        document.document_type = document_type
    
    repo_document.commit()
    repo_document.refresh(document)
    return document


@router.delete(
    "/{id}/documents/{document_id}",
    # response_model=DocumentResponse,  # or a pydantic response model if you prefer
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Get document attached to truck",
)
async def delete_document(
    id: int,
    document_id: int,
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: TruckRepository = Depends(get_truck_repo)
):
    truck = repo.get(id = id)
    success = repo_document.soft_delete(id = document_id) 
    if not success:
        raise HTTPException(status_code=404, detail="Document not found or already deleted")
    return None
