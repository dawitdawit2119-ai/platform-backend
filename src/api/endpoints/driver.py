from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from src.api.schemas.document import DocumentResponse
from src.api.schemas.driver import DriverCreate, DriverPaginatedResponse, DriverResponse, DriverUpdate
from src.domain.enums.document import DocumentEntityType, DocumentTypeEnum,DocumentStatusEnum
from src.models.models import Document, Driver
from src.repositories.dependencies import get_tenant_aware_repository
from src.repositories.document_repository import DocumentRepository
from src.repositories.driver_repository import DriverRepository
from src.core.security.dependencies import get_current_user, transporter_only
from src.services.verification import service as verification_service
from src.core.exceptions import CustomHTTPException
from src.api.schemas.generic import GenericCUDResponse
from src.core.api_utils import build_filters
from typing import Optional
from src.services.document import DocumentService
from src.core.file_utils import validate_extension_from_filename

router = APIRouter( dependencies=[Depends(transporter_only)])

get_driver_repo = get_tenant_aware_repository(DriverRepository)
get_document_repo = get_tenant_aware_repository(DocumentRepository)


# Allowed document types
valid_docs = [
     DocumentTypeEnum.DRIVER_ID,
     DocumentTypeEnum.DRIVER_LICENSE,
     DocumentTypeEnum.OTHER,
]

@router.get("/", response_model=DriverPaginatedResponse)
def list_drivers(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    first_name: Optional[str] = None,
    last_name: Optional[str] = None,
    phone_number: Optional[str] = None,
    email: Optional[str] = None,
    driver_license_number: Optional[str] = None,
    status: Optional[str] = None,
    assigend: Optional[bool] = None,
    repo: DriverRepository = Depends(get_driver_repo),
):
    filters = build_filters(
        first_name=first_name,
        last_name=last_name,
        phone_number=phone_number,
        email=email,
        driver_license_number=driver_license_number,
        status=status,
        assigend=assigend
    )

    items, total, page, per_page, pages = repo.paginated_list(
        page=page, per_page=per_page, filters=filters
    )

    return DriverPaginatedResponse(
        status=True,
        message="Drivers fetched successfully",
        items=items,
        total=total,
        page=page,
        pages=pages,
        per_page=per_page
    )

@router.post("/", status_code=status.HTTP_201_CREATED)
def create_driver(
    payload: DriverCreate,
    repo: DriverRepository = Depends(get_driver_repo)
):
    if  repo.is_already_exist(
        license_number=payload.driver_license_number,
        phone_number=payload.phone_number,
        email=payload.email
    ):
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Driver already exists",
            code="DRIVER_DUPLICATE"
        )

    driver = repo.create(payload.model_dump())
    return GenericCUDResponse(
        status=True,
        success_message="Driver created successfully",
        result=DriverResponse.model_validate(driver)
    )

@router.get("/{id}")
def get_driver(
    id: int,
    repo: DriverRepository = Depends(get_driver_repo)
):
    driver = repo.get(id)
    if not driver:
        raise CustomHTTPException(
            status.HTTP_404_NOT_FOUND,
            "Driver not found",
            code="DRIVER_NOT_FOUND"
        )

    return GenericCUDResponse(
        status=True,
        success_message="Driver retrieved successfully",
        result=DriverResponse.model_validate(driver)
    )

@router.patch("/{id}")
def update_driver(
    id: int,
    req: DriverUpdate,
    repo: DriverRepository = Depends(get_driver_repo)
):
    update_data = req.model_dump(exclude_unset=True)
    return GenericCUDResponse(
        status=True,
        success_message="Updated successfully",
        result=DriverResponse.model_validate(repo.update(id, update_data))
    )


@router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_driver(
    id: int,
    repo: DriverRepository = Depends(get_driver_repo)
):
    ok =  repo.soft_delete(id)
    if not ok:
        raise CustomHTTPException(
            status.HTTP_404_NOT_FOUND,
            "Driver not found",
            code="DRIVER_NOT_FOUND"
        )

    return  # 204 must not return body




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
    declared_fields: Optional[str] = Form(
        None, description="Optional JSON object with the key fields typed by the uploader (document verification)"
    ),
    current_user: dict = Depends(get_current_user),
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: DriverRepository = Depends(get_driver_repo)
):
    # Validate document type
    if document_type not in valid_docs:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Document type '{document_type.value}' is not allowed. Allowed types are: {[d.value for d in valid_docs]}",
            code="INVALID_DOCUMENT_TYPE"
        )

    driver = repo.get(id = id)
    # Validate file and get the extension
    file_ext = validate_extension_from_filename(file.filename)
    declared = verification_service.parse_declared_fields_form(declared_fields)
    file_sha256 = await verification_service.compute_upload_sha256(file)
    # Libre / driver ID / licence go to CS review (document verification); other types stay approved
    needs_review = verification_service.org_document_needs_review(document_type)
    document_status = DocumentStatusEnum.PENDING if needs_review else DocumentStatusEnum.APPROVED
    # Create Document record
    document = {
        "document_type": document_type,
        "file_path": str(await DocumentService.save_on_aws(file=file)),
        "driver_id": id,
        "entity_type": DocumentEntityType.DRIVER,
        "file_ext": file_ext,          # store the extension
        "status":document_status


    }
    created: Document = repo_document.create(document)
    summary = None
    if needs_review:
        summary = await verification_service.record_upload(
            repo_document.db,
            subject_type=verification_service.ST.ORG_DOCUMENT,
            subject_id=created.id,
            doc_type=verification_service.doc_type_for_document(document_type),
            organization_id=created.organization_id,
            declared_fields=declared,
            file_sha256=file_sha256,
            uploaded_by_user_id=int(current_user["sub"]),
        )
    return verification_service.with_verification(created, summary)

@router.get(
    "/{id}/documents",
    # response_model=DocumentResponse,  # or a pydantic response model if you prefer
    status_code=status.HTTP_201_CREATED,
    summary="Get document attached to driver",
)
async def get_documents(
    id: int,
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: DriverRepository = Depends(get_driver_repo)
):
    driver: Driver = repo.get(id = id)
    docs = list(filter(lambda doc: not doc.deleted, driver.documents))
    return verification_service.attach_summaries(repo_document.db, verification_service.ST.ORG_DOCUMENT, docs)

@router.get(
    "/{id}/documents/{document_id}",
    response_model=DocumentResponse,  # or a pydantic response model if you prefer
    status_code=status.HTTP_200_OK,
    summary="Get document attached to driver",
)
async def get_document(
    id: int,
    document_id: int,
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: DriverRepository = Depends(get_driver_repo)
):
    truck = repo.get(id = id)
    document = repo_document.get(id = document_id)
    verification_service.attach_summaries(repo_document.db, verification_service.ST.ORG_DOCUMENT, [document])

    return await DocumentService.to_document_response(doc=document)

@router.patch(
    "/{id}/documents/{document_id}",
    summary="Update / re-upload document",
)
@router.patch(
    "{id}/documents/{document_id}",
    include_in_schema=False,
    # response_model=DocumentResponse,  # or a pydantic response model if you prefer
    summary="Update document",
)
async def update_document(
    id: int,
    document_id: int,
    document_type: Optional[DocumentTypeEnum] = Form(None, description="Type of the document"),
    file: Optional[UploadFile] = File(None, description="The document file to upload"),
    declared_fields: Optional[str] = Form(
        None, description="Optional JSON object with the key fields typed by the uploader (document verification)"
    ),
    current_user: dict = Depends(get_current_user),
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: DriverRepository = Depends(get_driver_repo)
):
    # --- FAIL FAST: Validate document_type first ---
    if document_type and document_type not in valid_docs:
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Document type '{document_type.value}' is not allowed. Allowed types are: {[d.value for d in valid_docs]}",
            code="INVALID_DOCUMENT_TYPE"
        )

    driver = repo.get(id = id)

    document: Document = repo_document.get(id= document_id)

    if document.driver_id != driver.id: 
        raise HTTPException(status_code=403, detail="Forbidden: Document does not belong to the specified driver.")
    declared = verification_service.parse_declared_fields_form(declared_fields)
    file_sha256 = None
    if file:
        file_ext = validate_extension_from_filename(file.filename)
        file_sha256 = await verification_service.compute_upload_sha256(file)
        document.file_path = str(await DocumentService.save_on_aws(file=file))
        document.file_ext = file_ext
    
    if document_type:
        document.document_type = document_type
    
    # A new file (or a type change to a reviewed type) is a new submission for CS review
    needs_review = verification_service.org_document_needs_review(document.document_type)
    resubmitted = bool(file) or (declared is not None and document.status == DocumentStatusEnum.PENDING)
    if needs_review and file:
        document.status = DocumentStatusEnum.PENDING
        document.rejection_reason = None
    repo_document.commit()
    repo_document.refresh(document)
    if needs_review and resubmitted:
        if not file:
            previous = verification_service.get_active(repo_document.db, verification_service.ST.ORG_DOCUMENT, document.id)
            file_sha256 = previous.file_sha256 if previous else None
        summary = await verification_service.record_upload(
            repo_document.db,
            subject_type=verification_service.ST.ORG_DOCUMENT,
            subject_id=document.id,
            doc_type=verification_service.doc_type_for_document(document.document_type),
            organization_id=document.organization_id,
            declared_fields=declared,
            file_sha256=file_sha256,
            uploaded_by_user_id=int(current_user["sub"]),
        )
    else:
        summary = verification_service.summaries_for(
            repo_document.db, verification_service.ST.ORG_DOCUMENT, [document.id]).get(document.id)
    return verification_service.with_verification(document, summary)

@router.delete(
    "/{id}/documents/{document_id}",
    # response_model=DocumentResponse,  # or a pydantic response model if you prefer
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Get document attached to driver",
)
async def delete_document(
    id: int,
    document_id: int,
    repo_document: DocumentRepository = Depends(get_document_repo),
    repo: DriverRepository = Depends(get_driver_repo)
):
    truck = repo.get(id = id)
    success = repo_document.soft_delete(id = document_id) 
    if not success:
        raise HTTPException(status_code=404, detail="Document not found or already deleted")
    verification_service.supersede_for_subject(repo_document.db, verification_service.ST.ORG_DOCUMENT, document_id)
    repo_document.db.commit()
    return None
