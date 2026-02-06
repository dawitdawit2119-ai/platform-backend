from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import EmailStr
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Optional,Annotated

from src.api.schemas.document import DocumentCSUpdateRequest, DocumentResponse,DocumentPaginatedResponse
from src.api.schemas.generic import GenericCUDResponse
from src.api.schemas.organization import OrganizationPaginatedResponse, OrganizationRead, OrganizationCreate, OrganizationUpdate
from src.core.api_utils import build_filters
from src.core.file_utils import validate_extension_from_filename
from src.core.security.dependencies import get_current_user_tenant,cs_only,shipper_or_transporter

from src.domain.enums.document import DocumentEntityType, DocumentTypeEnum
from src.domain.enums.organization import OrganizationTypeEnum
from src.models.models import Document, Organization
from src.repositories.dependencies import get_repository, get_tenant_aware_repository, get_user_aware_repository
from src.repositories.document_repository import DocumentRepository
from src.repositories.organization_repository import OrganizationRepository
from src.domain.enums.document import DocumentStatusEnum

from src.services.document import DocumentService


router = APIRouter()

get_organization_repo = get_user_aware_repository(OrganizationRepository)
get_document_repo = get_tenant_aware_repository(DocumentRepository)
get_user_aware_document_repo = get_user_aware_repository(DocumentRepository)


@router.post("/", dependencies=[Depends(cs_only)],
            #  response_model=GenericCUDResponse[OrganizationRead],
             status_code=status.HTTP_201_CREATED,
             summary="Create a new organization",
        )
async def create(
        req: OrganizationCreate,
        repo: OrganizationRepository = Depends(get_organization_repo)
):
    return GenericCUDResponse(
        status=True,
        success_message="Created successfully",
        result=OrganizationRead.model_validate(repo.create(req.model_dump()))
    )

@router.get(
    "/",
    dependencies=[Depends(cs_only)],
    response_model=OrganizationPaginatedResponse,
    summary="Get list of organizations",
)
async def list_organization(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    # Filters - all optional
    type: Optional[OrganizationTypeEnum] = None,
    name: Optional[str] = None,
    phone: Optional[str] = None,
    email: Optional[EmailStr] = None,
    repo: OrganizationRepository = Depends(get_organization_repo)
):
    filters = build_filters(type=type, name=name, phone=phone, email=email)
    items, total, page, per_page, pages = repo.paginated_list(page=page, per_page=per_page, filters=filters)

    return OrganizationPaginatedResponse(
        status=True,
        message="Fetched successfully",
        items=items,
        total=total,
        page=page,
        pages=pages,
        per_page=per_page
    )
    

@router.get(
    "/{id}",
    dependencies=[Depends(cs_only)],
    response_model=OrganizationRead,
    summary="Get organization by ID",
)
async def get(
    id: int,
    repo: OrganizationRepository = Depends(get_organization_repo)
):
    return repo.get(id=id)


@router.patch(
    "/{id}",
    dependencies=[Depends(cs_only)],
    # response_model=OrganizationRead,
    summary="Partially update an organization",
)
async def update(
    id: int,
    req: OrganizationUpdate,
    repo: OrganizationRepository = Depends(get_organization_repo)
):
    update_data = req.model_dump(exclude_unset=True)
    return GenericCUDResponse(
        status=True,
        success_message="Updated successfully",
        result=OrganizationRead.model_validate(repo.update(id, update_data))
    )



@router.delete(
    "/{id}",
    dependencies=[Depends(cs_only)],
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Soft delete an organization",
)
async def delete(
    id: int,
    repo: OrganizationRepository = Depends(get_organization_repo)
):
    success = repo.soft_delete(id)
    if not success:
        raise HTTPException(status_code=404, detail="Not found or already deleted")
    return None


@router.post(
    "/documents",
    dependencies=[Depends(shipper_or_transporter)],
    # response_model=DocumentResponse,  # or a pydantic response model if you prefer
    status_code=status.HTTP_201_CREATED,
    summary="Upload a single document attached to organization for transporter and shipper user type",
)
async def upload_document(
    document_type: DocumentTypeEnum = Form(..., description="Type of the document"),
    file: UploadFile = File(..., description="The document file to upload"),
    organization_id: int = Depends(get_current_user_tenant),
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: OrganizationRepository = Depends(get_organization_repo)
):
    org: Organization = repo.get(id = organization_id)

    # TODO REFACTOR
    if org.type == OrganizationTypeEnum.SHIPPER:
        if document_type not in [DocumentTypeEnum.TRADE_LICENCE,
                          DocumentTypeEnum.AUTHORISED_CONTACT_PERSON_COMPANY_ID,
                          DocumentTypeEnum.OTHER]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Bad request"
            )

    if org.type == OrganizationTypeEnum.TRANSPORTER:
        if document_type not in [DocumentTypeEnum.TRADE_LICENCE,
                          DocumentTypeEnum.OTHER]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Bad request"
            )

    if repo_document.hasApprovedDocumentType(documenr_type=document_type):
        raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Already exist"
            )
        
    file_ext = validate_extension_from_filename(file.filename)

    # Create Document record
    document = {
        "document_type": document_type,
        "file_path": str(await DocumentService.save_on_aws(file=file)),
        "entity_type": DocumentEntityType.ORGANIZATION,
        "file_ext":file_ext,
        "status":DocumentStatusEnum.APPROVED
    }
    return repo_document.create(document)

# ONLY THIS DOCUMENTS SHOULD RETURN AS ORGANIZATION DOCUMENT
ALLOWED_DOCUMENT_TYPE = [DocumentTypeEnum.TRADE_LICENCE,
                          DocumentTypeEnum.AUTHORISED_CONTACT_PERSON_COMPANY_ID,
                          DocumentTypeEnum.OTHER]
ALLOWED_ENTITY_TYPE = [DocumentEntityType.ORGANIZATION]

@router.get(
    "/documents/list",
    dependencies=[Depends(shipper_or_transporter)],
    # response_model=DocumentResponse,  # or a pydantic response model if you prefer
    summary="Get document attached to organization",
)
async def list_documents(
    organization_id: int = Depends(get_current_user_tenant),
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: OrganizationRepository = Depends(get_organization_repo)
):
    org: Organization = repo.get(id = organization_id)
    return list(
    filter(
        lambda doc: (
            not doc.deleted
            and doc.entity_type in ALLOWED_ENTITY_TYPE
            and doc.document_type in ALLOWED_DOCUMENT_TYPE
        ),
        org.documents
    )
)

@router.get(
    "/documents/{document_id}/get",
    dependencies=[Depends(shipper_or_transporter)],
    response_model=DocumentResponse,  # or a pydantic response model if you prefer
    status_code=status.HTTP_200_OK,
    summary="Get document attached to Organization",
)
async def get_document(
    document_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: OrganizationRepository = Depends(get_organization_repo)
):
    org = repo.get(id = organization_id)
    # document = repo_document.get(id = document_id)
    document = repo_document.get_allowed(id = document_id, allowed_document_types=ALLOWED_DOCUMENT_TYPE,  
                   allowed_entity_types= ALLOWED_ENTITY_TYPE)

    return await DocumentService.to_document_response(doc=document)

@router.patch(
    "/documents/{document_id}/update",
    dependencies=[Depends(shipper_or_transporter)],
    # response_model=DocumentResponse,  # or a pydantic response model if you prefer
    summary="Update document",
)
async def update_document(
    document_id: int,
    document_type: Optional[DocumentTypeEnum] = Form(None, description="Type of the document"),
    file: Optional[UploadFile] = File(None, description="The document file to upload"),
    organization_id: int = Depends(get_current_user_tenant),
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: OrganizationRepository = Depends(get_organization_repo)
):
    org = repo.get(id = organization_id)
    document: Document = repo_document.get_allowed(id = document_id, allowed_document_types=ALLOWED_DOCUMENT_TYPE,  
                allowed_entity_types= ALLOWED_ENTITY_TYPE)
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
    "/documents/{document_id}/delete",
    dependencies=[Depends(shipper_or_transporter)],
    # response_model=DocumentResponse,  # or a pydantic response model if you prefer
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Get document attached to Organization",
)
async def delete_document(
    document_id: int,
    organization_id: int = Depends(get_current_user_tenant),
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: OrganizationRepository = Depends(get_organization_repo)
):
    org = repo.get(id = organization_id)
    document: Document = repo_document.get_allowed(id = document_id, allowed_document_types=ALLOWED_DOCUMENT_TYPE,  
            allowed_entity_types= ALLOWED_ENTITY_TYPE)
    success = repo_document.soft_delete(id = document_id) 
    if not success:
        raise HTTPException(status_code=404, detail="Document not found or already deleted")
    return None



@router.get("/documents/all", dependencies=[Depends(cs_only)],response_model=DocumentPaginatedResponse)
def list_documents_for_cs(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    document_type:Optional[DocumentTypeEnum] = None,
    status: Optional[DocumentStatusEnum] = None,
    entity_type:Optional[DocumentEntityType] = None,
    organization_id: Optional[int] = None,
    repo: DocumentRepository = Depends(get_user_aware_document_repo),
):
    filters = build_filters(
        organization_id=organization_id,
        status=status.value if status else None,
        document_type=document_type.value if document_type else None,
        entity_type=entity_type.value if entity_type else None,
    )

    items, total, page, per_page, pages = repo.paginated_list(page=page, per_page=per_page, filters=filters)

    return DocumentPaginatedResponse(
        status=True,
        message="documents fetched successfully",
        items=items,
        total=total,
        page=page,
        pages=pages,
        per_page=per_page
    )


@router.get(
    "/documents/single/{document_id}",
    dependencies=[Depends(cs_only)],
    response_model=DocumentResponse,  # or a pydantic response model if you prefer
    status_code=status.HTTP_200_OK,
    summary="Get document attached to Organization for cs",
)
async def get_single_document_for_cs(
    document_id: int,
    repo_document: DocumentRepository = Depends(get_user_aware_document_repo),
):
    document = repo_document.get(id = document_id)

    return await DocumentService.to_document_response(doc=document)


@router.patch(
    "/documents/single/{document_id}",
    dependencies=[Depends(cs_only)],
    summary="Update document for cs",
)
async def update_document_for_cs(
    document_id: int,
    payload: DocumentCSUpdateRequest,
    repo_document: DocumentRepository = Depends(get_user_aware_document_repo),
):
    document: Document = repo_document.get(id=document_id)

    document.status = payload.status

    # update rejection_reason only if provided
    if payload.rejection_reason is not None:
        document.rejection_reason = payload.rejection_reason

    repo_document.commit()
    repo_document.refresh(document)
    return document



@router.post(
    "/documents/test",
    dependencies=[Depends(shipper_or_transporter)],
    status_code=status.HTTP_201_CREATED,
    summary="Upload a single document attached to organization (transporter/shipper)",
)
async def upload_document_test(
    document_type: Annotated[DocumentTypeEnum, Form(...)],
    file: Annotated[UploadFile, File(...)],
    organization_id: int = Depends(get_current_user_tenant),
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: OrganizationRepository = Depends(get_organization_repo)
):
    org: Organization = repo.get(id = organization_id)

    # TODO REFACTOR
    if org.type == OrganizationTypeEnum.SHIPPER:
        if document_type not in [DocumentTypeEnum.TRADE_LICENCE,
                          DocumentTypeEnum.AUTHORISED_CONTACT_PERSON_COMPANY_ID,
                          DocumentTypeEnum.OTHER]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Bad request"
            )

    if org.type == OrganizationTypeEnum.TRANSPORTER:
        if document_type not in [DocumentTypeEnum.TRADE_LICENCE,
                          DocumentTypeEnum.OTHER]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Bad request"
            )

    if repo_document.hasApprovedDocumentType(documenr_type=document_type):
        raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Already exist"
            )
        
    file_ext = validate_extension_from_filename(file.filename)

    # Create Document record
    document = {
        "document_type": document_type,
        "file_path": str(await DocumentService.save_on_aws(file=file)),
        "entity_type": DocumentEntityType.ORGANIZATION,
        "file_ext":file_ext,
        "status":DocumentStatusEnum.APPROVED
    }
    return repo_document.create(document)