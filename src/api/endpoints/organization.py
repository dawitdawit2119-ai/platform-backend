from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import EmailStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Optional,Annotated

from src.api.schemas.document import DocumentCSUpdateRequest, DocumentResponse,DocumentPaginatedResponse
from src.api.schemas.generic import GenericCUDResponse
from src.api.schemas.organization import OrganizationPaginatedResponse, OrganizationRead, OrganizationCreate, OrganizationUpdate
from src.core.api_utils import build_filters
from src.core.file_utils import validate_extension_from_filename
from src.core.security.dependencies import get_current_user, get_current_user_tenant,cs_only,shipper_or_transporter

from src.domain.enums.document import DocumentEntityType, DocumentTypeEnum
from src.domain.enums.organization import OrganizationTypeEnum
from src.models.models import Document, Organization
from src.repositories.dependencies import get_repository, get_tenant_aware_repository, get_user_aware_repository
from src.repositories.document_repository import DocumentRepository
from src.repositories.organization_repository import OrganizationRepository
from src.domain.enums.document import DocumentStatusEnum

from src.services.document import DocumentService
from src.services.verification import service as verification_service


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
    declared_fields: Optional[str] = Form(
        None, description="Optional JSON object with the key fields typed by the uploader (document verification)"
    ),
    organization_id: int = Depends(get_current_user_tenant),
    current_user: dict = Depends(get_current_user),
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: OrganizationRepository = Depends(get_organization_repo)
):
    declared = verification_service.parse_declared_fields_form(declared_fields)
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

    if repo_document.hasApprovedDocumentType(document_type=document_type, entity_type=DocumentEntityType.ORGANIZATION):
        raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A document of this type already exists and is either approved or pending.",
            )
        
    file_ext = validate_extension_from_filename(file.filename)
    file_sha256 = await verification_service.compute_upload_sha256(file)

    # Decide status based on document type
    if document_type in [
        DocumentTypeEnum.TRADE_LICENCE,
        DocumentTypeEnum.AUTHORISED_CONTACT_PERSON_COMPANY_ID,
    ]:
        document_status = DocumentStatusEnum.PENDING
    else:
        document_status = DocumentStatusEnum.APPROVED

    # Create Document record
    document = {
        "document_type": document_type,
        "file_path": str(await DocumentService.save_on_aws(file=file)),
        "entity_type": DocumentEntityType.ORGANIZATION,
        "file_ext":file_ext,
        "status":document_status
    }
    created: Document = repo_document.create(document)
    summary = None
    if document_status == DocumentStatusEnum.PENDING and verification_service.org_document_needs_review(document_type):
        summary = await verification_service.record_upload(
            repo_document.db,
            subject_type=verification_service.ST.ORG_DOCUMENT,
            subject_id=created.id,
            doc_type=verification_service.doc_type_for_document(document_type),
            organization_id=organization_id,
            declared_fields=declared,
            file_sha256=file_sha256,
            uploaded_by_user_id=int(current_user["sub"]),
        )
    return verification_service.with_verification(created, summary)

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
    docs = list(
    filter(
        lambda doc: (
            not doc.deleted
            and doc.entity_type in ALLOWED_ENTITY_TYPE
            and doc.document_type in ALLOWED_DOCUMENT_TYPE
        ),
        org.documents
    )
)
    return verification_service.attach_summaries(repo_document.db, verification_service.ST.ORG_DOCUMENT, docs)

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
    verification_service.attach_summaries(repo_document.db, verification_service.ST.ORG_DOCUMENT, [document])

    return await DocumentService.to_document_response(doc=document)


@router.patch(
    "/documents/{document_id}/update",
    dependencies=[Depends(shipper_or_transporter)],
    summary="Update document",
)
async def update_document(
    document_id: int,
    document_type: Optional[DocumentTypeEnum] = Form(
        None, description="Type of the document"
    ),
    file: Optional[UploadFile] = File(
        None, description="The document file to upload"
    ),
    declared_fields: Optional[str] = Form(
        None, description="Optional JSON object with the key fields typed by the uploader (document verification)"
    ),
    organization_id: int = Depends(get_current_user_tenant),
    current_user: dict = Depends(get_current_user),
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: OrganizationRepository = Depends(get_organization_repo),
):
    declared = verification_service.parse_declared_fields_form(declared_fields)
    org = repo.get(id=organization_id)

    document: Document = repo_document.get_allowed(
        id=document_id,
        allowed_document_types=ALLOWED_DOCUMENT_TYPE,
        allowed_entity_types=ALLOWED_ENTITY_TYPE,
    )


    # An approved document can't be swapped. A pending or rejected (in_active) one can be replaced,
    # unless another approved/pending document of the same type exists (the document itself doesn't count).
    other_active = repo_document.db.scalar(
        select(func.count(Document.id)).where(
            Document.organization_id == organization_id,
            Document.id != document.id,
            Document.document_type == document.document_type,
            Document.entity_type == document.entity_type,
            Document.deleted.is_(False),
            Document.status.in_([DocumentStatusEnum.APPROVED, DocumentStatusEnum.PENDING]),
        )
    ) or 0
    if document.status == DocumentStatusEnum.APPROVED or other_active:
        raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="A document of this type already exists and is either approved or pending.",
            )

    # Update file if provided
    file_sha256 = None
    if file:
        file_ext = validate_extension_from_filename(file.filename)
        file_sha256 = await verification_service.compute_upload_sha256(file)
        document.file_path = str(await DocumentService.save_on_aws(file=file))
        document.file_ext = file_ext
        document.rejection_reason = None  # a new file is a new submission for CS review

    # Re-evaluate status if file updated
    if file:
        if document.document_type in [
            DocumentTypeEnum.TRADE_LICENCE,
            DocumentTypeEnum.AUTHORISED_CONTACT_PERSON_COMPANY_ID,
        ]:
            document.status = DocumentStatusEnum.PENDING
        else:
            document.status = DocumentStatusEnum.APPROVED

    repo_document.commit()
    repo_document.refresh(document)

    # A new file (or corrected declared fields on a pending document) is a new submission
    if (
        (file or declared is not None)
        and document.status == DocumentStatusEnum.PENDING
        and verification_service.org_document_needs_review(document.document_type)
    ):
        if not file:
            previous = verification_service.get_active(repo_document.db, verification_service.ST.ORG_DOCUMENT, document.id)
            file_sha256 = previous.file_sha256 if previous else None
        summary = await verification_service.record_upload(
            repo_document.db,
            subject_type=verification_service.ST.ORG_DOCUMENT,
            subject_id=document.id,
            doc_type=verification_service.doc_type_for_document(document.document_type),
            organization_id=organization_id,
            declared_fields=declared,
            file_sha256=file_sha256,
            uploaded_by_user_id=int(current_user["sub"]),
        )
    else:
        summary = verification_service.summaries_for(
            repo_document.db, verification_service.ST.ORG_DOCUMENT, [document.id]).get(document.id)

    return verification_service.with_verification(document, summary)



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
    verification_service.supersede_for_subject(repo_document.db, verification_service.ST.ORG_DOCUMENT, document_id)
    repo_document.db.commit()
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
    verification_service.attach_summaries(repo.db, verification_service.ST.ORG_DOCUMENT, items)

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
    verification_service.attach_summaries(repo_document.db, verification_service.ST.ORG_DOCUMENT, [document])

    return await DocumentService.to_document_response(doc=document)


@router.patch(
    "/documents/single/{document_id}",
    dependencies=[Depends(cs_only)],
    summary="Update document for cs",
)
async def update_document_for_cs(
    document_id: int,
    payload: DocumentCSUpdateRequest,
    current_user: dict = Depends(get_current_user),
    repo_document: DocumentRepository = Depends(get_user_aware_document_repo),
):
    document: Document = repo_document.get(id=document_id)

    # Same code path as POST /cs/verifications/{id}/approve|reject (rejection_reason only if provided)
    verification_service.review_org_document(document, payload.status, payload.rejection_reason)
    verification = verification_service.sync_from_subject_decision(
        repo_document.db, verification_service.ST.ORG_DOCUMENT, document.id, payload.status,
        int(current_user["sub"]), payload.rejection_reason,
    )

    repo_document.commit()
    repo_document.refresh(document)
    return verification_service.with_verification(document, verification_service.summary(verification))
