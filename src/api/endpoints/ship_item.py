from fastapi import APIRouter, Depends, HTTPException, status
from src.api.schemas.ship_item_document import ShipItemDocumentCreate, ShipItemDocumentResponse, ShipItemDocumentUpdate
from src.models.models import ShipItem, ShipItemDocument
from src.repositories.ship_item_document_repository import ShipItemDocumentRepository
from src.repositories.ship_item_repository import ShipItemRepository
from src.repositories.dependencies import get_tenant_aware_repository
from src.core.security.dependencies import shipper_only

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
async def create_ship_item_document_metadata(
    ship_item_id: int,
    document_data: ShipItemDocumentCreate,
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_ship_item_repo),
):
    ship_item = repo_ship_item.get(ship_item_id)
    document_dict = document_data.model_dump()
    document_dict["ship_id"] = ship_item.ship_id
    document_dict["ship_item_id"] = ship_item_id
    document = repo_document.create(document_dict)
    return document


@router.get(
    "/{ship_item_id}/documents/",
    summary="List all metadata for a ship item"
)
async def list_ship_item_documents_metadata(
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
async def get_ship_item_document_metadata(
    ship_item_id: int,
    document_id: int,
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_ship_item_repo),
):
    document = validate_document_belongs_to_ship_item(
        document_id, ship_item_id, repo_document, repo_ship_item
    )
    return document


@router.patch(
    "/{ship_item_id}/documents/{document_id}",
    summary="Update ship item document metadata"
)
async def update_ship_item_document_metadata(
    ship_item_id: int,
    document_id: int,
    payload: ShipItemDocumentUpdate,
    repo_document: ShipItemDocumentRepository = Depends(get_ship_item_doc_repo),
    repo_ship_item: ShipItemRepository = Depends(get_ship_item_repo),
):
    document = validate_document_belongs_to_ship_item(
        document_id, ship_item_id, repo_document, repo_ship_item
    )

    # Update only provided fields
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(document, field, value)

    repo_document.commit()
    repo_document.refresh(document)
    return document



@router.delete(
    "/{ship_item_id}/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Soft delete ship item document metadata",
)
async def delete_ship_item_document_metadata(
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
