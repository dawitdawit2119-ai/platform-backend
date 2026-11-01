# services/file_service.py

import os
import uuid
from pathlib import Path
from typing import Optional, Set

from fastapi import UploadFile, HTTPException, status

from src.api.schemas.document import DocumentResponse
from src.api.schemas.payment import ManualPaymenConfirmationtDetails, PaymentResponse
from src.api.schemas.ship_document import ShipDocumentResponse
from src.api.schemas.ship_item_document import ShipItemDocument_Response
from src.models.models import Document, Payment, ShipDocument, ShipItemDocument
from src.services.s3_service import S3FileService

ALLOWED_EXTENSIONS: Set[str] = {".pdf", ".jpg", ".jpeg",".png"}
# Lambda has read-only FS except /tmp
UPLOAD_DIR = Path("/tmp/uploads/documents") if os.environ.get("AWS_LAMBDA_FUNCTION_NAME") else Path("uploads/documents")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

s3_service = S3FileService()

def ship_item_document_file_name(doc: ShipItemDocument) -> str:
    """Original file name if stored, else the last segment of the S3 key / URL."""
    name = getattr(doc, "file_name", None)
    if name:
        return name
    return (doc.file_path or "").rstrip("/").split("/")[-1].split("?")[0]


def ship_item_document_uploader(doc: ShipItemDocument) -> str:
    # Proof of payment is uploaded by the shipper; every other ship item document by the
    # transporter (web, driver app or Telegram, all stamped with the transporter organization)
    from src.domain.enums.ship_item import ShipItemDocumentTypeEnum

    return "Shipper" if doc.document_type == ShipItemDocumentTypeEnum.PROOF_OF_PAYMENT else "Transporter"


def ship_item_document_extras(doc: ShipItemDocument) -> dict:
    """Additive response fields for ship item documents (pop.md shape + review metadata)."""
    return {
        "file_name": ship_item_document_file_name(doc),
        "upload_date": doc.created_at,
        "uploader": ship_item_document_uploader(doc),
        "uploaded_by_user_id": getattr(doc, "uploaded_by_user_id", None),
        "reviewed_by_user_id": getattr(doc, "reviewed_by_user_id", None),
        "reviewed_at": getattr(doc, "reviewed_at", None),
    }


class DocumentService:
    """Service responsible for handling file uploads and storage."""



    @classmethod
    async def save_on_aws(cls, file: UploadFile, public: bool = False) -> Path:
        return await s3_service.upload_file(file, public=public)
    
    @classmethod
    async def save_on_aws_for_payment_reference_doc(cls, file: UploadFile, public: bool = False) -> Path:
        return await s3_service.upload_file_with_upload_prefix(file, public=public, s3_upload_prefix="payment_reference/")
    
    @classmethod
    async def to_payment_response(cls, payment: Payment)-> PaymentResponse:

        manual_payment_details = payment.manual_payment_details
        if payment.manual_payment_details:
            manual_payment_details = ManualPaymenConfirmationtDetails.model_validate(payment.manual_payment_details)
            try:
                manual_payment_details.presigned_url = await s3_service.generate_presigned_url(
                    manual_payment_details.reference_doc,
                    manual_payment_details.reference_doc_ext) if manual_payment_details.reference_doc and manual_payment_details.reference_doc_ext else None
            except Exception as ex:
                pass
        
            
        return PaymentResponse(
            id = payment.id,
            payment_type= payment.payment_type,
            total=payment.total,
            vat=payment.vat,
            payment_method=payment.payment_method,
            transaction_receipt=payment.transaction_receipt,
            paid=payment.paid,
            confirmation_method=payment.confirmation_method,
            manual_payment_details=manual_payment_details
        )
        
    @classmethod
    async def to_document_response(cls, doc: Document, verification: Optional[dict] = None) -> DocumentResponse:
        # presigned_url = await DocumentService.generate_presigned_url(doc.file_path)
        presigned_url = await s3_service.generate_presigned_url(doc.file_path,doc.file_ext)
        
        return DocumentResponse(
            id = doc.id,
            document_type = doc.document_type,
            status=doc.status,
            file_path = doc.file_path,
            truck_id=doc.truck_id if hasattr(doc, "truck_id") else None,
            driver_id=doc.driver_id if hasattr(doc, "driver_id") else None,
            created_at = doc.created_at,
            updated_at = doc.updated_at,
            presigned_url = presigned_url,
            rejection_reason=getattr(doc, "rejection_reason", None),
            expired_at=getattr(doc, "expired_at", None),
            verification=verification if verification is not None else getattr(doc, "verification", None),
        )
    
    @classmethod
    async def to_ship_document_response(cls, doc: ShipDocument, verification: Optional[dict] = None) -> ShipDocumentResponse:
        # presigned_url = await DocumentService.generate_presigned_url(doc.file_path)
        presigned_url = await s3_service.generate_presigned_url(doc.file_path,doc.file_ext)
        
        return ShipDocumentResponse(
            id = doc.id,
            document_type = doc.document_type,
            file_path = doc.file_path,
            created_at = doc.created_at,
            updated_at = doc.updated_at,
            presigned_url = presigned_url,
            ship_id=doc.ship_id,
            status=doc.status,
            file_ext=doc.file_ext,
            expired_at=doc.expired_at,
            rejection_reason=doc.rejection_reason,
            verification=verification if verification is not None else getattr(doc, "verification", None),
        )
    
    @classmethod
    async def to_ship_item_document_response(cls, doc: ShipItemDocument) -> ShipItemDocument_Response:
        # presigned_url = await DocumentService.generate_presigned_url(doc.file_path)
        presigned_url = await s3_service.generate_presigned_url(doc.file_path,doc.file_ext)
        
        return ShipItemDocument_Response(
            id = doc.id,
            ship_item_id=doc.ship_item_id,
            ship_id=doc.ship_id,
            organization_id = doc.organization_id,
            document_type = doc.document_type,
            file_path = doc.file_path,
            presigned_url = presigned_url,
            status=doc.status,
            file_ext=doc.file_ext,
            expired_at=doc.expired_at,
            rejection_reason=doc.rejection_reason,
            container_id = doc.container_id,
            deleted = doc.deleted,
            created_at = doc.created_at,
            updated_at = doc.updated_at,
            **ship_item_document_extras(doc),
        )


    @classmethod
    async def save_uploaded_file(cls, file: UploadFile) -> Path:
        """
        Validates and saves an uploaded file to the upload directory.
        
        Args:
            file: The uploaded file from FastAPI's UploadFile
            
        Returns:
            Path: The full path to the saved file on disk
            
        Raises:
            HTTPException: 400 if no file or invalid extension
                           500 if saving fails
        """
        if not file.filename:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No file selected"
            )

        file_ext = Path(file.filename).suffix.lower()
        if file_ext not in cls.ALLOWED_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"File type {file_ext} not allowed. "
                    f"Allowed types: {', '.join(sorted(cls.ALLOWED_EXTENSIONS))}"
                ),
            )

        # Ensure upload directory exists
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

        # Generate unique filename to prevent collisions/overwrites
        unique_filename = f"{uuid.uuid4()}{file_ext}"
        file_path = UPLOAD_DIR / unique_filename

        try:
            contents = await file.read()
            file_path.write_bytes(contents)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to save file"
            ) from exc
        finally:
            await file.close()

        return file_path

    @classmethod
    def get_allowed_extensions(cls) -> Set[str]:
        """Utility to get the list of allowed extensions (e.g., for API docs)."""
        return cls.ALLOWED_EXTENSIONS.copy()
    
    @classmethod
    async def delete_file(cls, object_key: str) -> bool:
        return await s3_service.delete_file(object_key=object_key)