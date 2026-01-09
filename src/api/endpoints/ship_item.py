from typing import Optional
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from src.api.schemas.ship_item import ShipItemDocumentResponse
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum
from src.models.models import ShipItem, ShipItemDocument
from src.repositories.ship_item_document_repository import ShipItemDocumentRepository
from src.repositories.ship_item_repository import ShipItemRepository
from src.repositories.dependencies import get_tenant_aware_repository
from src.core.security.dependencies import shipper_only
from src.services.document import DocumentService
from src.core.file_utils import validate_extension_from_filename
router = APIRouter(dependencies=[Depends(shipper_only)])

get_ship_item_repo = get_tenant_aware_repository(ShipItemRepository)
get_ship_item_doc_repo = get_tenant_aware_repository(ShipItemDocumentRepository)



def validate_document_belongs_to_ship_item(
    document_id: int,
    ship_item_id: int,
    repo_document: ShipItemDocumentRepository,
    repo_ship_item: ShipItemRepository
) -> ShipItemDocument:
    """
    Ensure the document belongs to the given ship item.
    Raises 404 if not found or mismatch.
    Returns the document if valid.
    """
    ship_item: ShipItem = repo_ship_item.get(ship_item_id)
    document: ShipItemDocument = repo_document.get(document_id)
    if document.ship_item_id != ship_item.id:
        raise HTTPException(
            status_code=404,
            detail="Document not found or does not belong to this ship item"
        )

    return document



@router.post(
    "/{ship_item_id}/documents/",
    response_model=ShipItemDocumentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create ship item document metadata"
)
async def upload_ship_item_document(
    ship_item_id: int,
    document_type: ShipItemDocumentTypeEnum = Form(..., description="Type of the document"),
    file: UploadFile = File(..., description="The document file to upload"),
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_ship_item_repo),
):
    ship_item = repo_ship_item.get(ship_item_id)
    file_ext = validate_extension_from_filename(file.filename)
    # Create Document record
    document = {
        "document_type": document_type,
        "file_path": str(await DocumentService.save_on_aws(file=file)),
        "ship_id": ship_item.ship_id,
        "ship_item_id": ship_item_id,
        "file_ext": file_ext,

    }
    return repo_document.create(document)

@router.get(
    "/{ship_item_id}/documents/",
    summary="List all metadata for a ship item"
)
async def list_ship_item_documents(
    ship_item_id: int,
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_ship_item_repo),
):
    ship_item: ShipItem = repo_ship_item.get(ship_item_id)
    return list(filter(lambda doc: not doc.deleted, ship_item.ship_item_documents))



@router.get(
    "/{ship_item_id}/documents/{document_id}",
    summary="Get metadata for a specific ship item document"
)
async def get_ship_item_document(
    ship_item_id: int,
    document_id: int,
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_ship_item_repo),
):
    document = validate_document_belongs_to_ship_item(
        document_id, ship_item_id, repo_document, repo_ship_item
    )

    return await DocumentService.to_document_response(doc=document)


@router.patch(
    "/{ship_item_id}/documents/{document_id}",
    summary="Update ship item document metadata"
)
async def update_ship_item_document(
    ship_item_id: int,
    document_id: int,
    document_type: Optional[ShipItemDocumentTypeEnum] = Form(None, description="Type of the document"),
    file: Optional[UploadFile] = File(None, description="The document file to upload"),
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_ship_item_repo),
):
    document = validate_document_belongs_to_ship_item(
        document_id, ship_item_id, repo_document, repo_ship_item
    )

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
    "/{ship_item_id}/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Soft delete ship item document metadata",
)
async def delete_ship_item_document(
    ship_item_id: int,
    document_id: int,
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_ship_item_repo),
):
    document = validate_document_belongs_to_ship_item(
        document_id, ship_item_id, repo_document, repo_ship_item
    )

    success = repo_document.soft_delete(document.id)
    if not success:
        raise HTTPException(status_code=404, detail="Document not found or already deleted")

    return None  # 204 No Content
