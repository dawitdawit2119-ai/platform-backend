# services/file_service.py

import uuid
from pathlib import Path
from typing import Set

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, BotoCoreError
from fastapi import UploadFile, HTTPException, status
from src.core.settings.settings import settings
from src.core.file_utils import get_mime_type

# from config import (
#     S3_BUCKET_NAME,
#     S3_REGION,
#     S3_UPLOAD_PREFIX,
#     AWS_ACCESS_KEY_ID,
#     AWS_SECRET_ACCESS_KEY,
# )


S3_BUCKET_NAME = settings.s3_bucket_name
S3_REGION = settings.s3_region
# S3_UPLOAD_PREFIX = "uploads/"
AWS_ACCESS_KEY_ID = settings.aws_access_key_id
AWS_SECRET_ACCESS_KEY = settings.aws_secret_access_key


def storage_endpoints() -> tuple:
    """(API endpoint, browser-facing endpoint) for the configured storage; None = AWS S3."""
    endpoint = settings.s3_endpoint_url or None
    if settings.storage_backend != "s3" and not endpoint:
        endpoint = "http://localhost:8333"
    public_endpoint = settings.s3_public_endpoint_url or endpoint
    return endpoint, public_endpoint

class S3FileService:
    """Service for storing files in S3-compatible storage (a self-hosted S3-compatible server, or Amazon S3)."""

    ALLOWED_EXTENSIONS: Set[str] = {".pdf", ".jpg", ".jpeg", ".png", ".tiff"}
    ALLOWED_CONTENT_TYPES: Set[str] = {
        "application/pdf",
        "image/jpeg",
        "image/png",
        "image/tiff",
    }

    def __init__(self):
        import os

        session_kwargs = {"region_name": S3_REGION or "us-east-1"}
        # In Lambda, use IAM role credentials (don't use explicit credentials)
        # Only use explicit credentials if not in Lambda AND they're provided
        if not os.environ.get('AWS_LAMBDA_FUNCTION_NAME'):
            if AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY:
                session_kwargs.update({
                    "aws_access_key_id": AWS_ACCESS_KEY_ID,
                    "aws_secret_access_key": AWS_SECRET_ACCESS_KEY,
                })

        session = boto3.Session(**session_kwargs)
        endpoint, public_endpoint = storage_endpoints()
        path_style = settings.s3_force_path_style
        if path_style is None:
            path_style = settings.storage_backend != "s3"
        client_config = Config(
            signature_version="s3v4",
            s3={"addressing_style": "path" if path_style else "auto"},
        )
        self.s3_client = session.client("s3", endpoint_url=endpoint, config=client_config)
        # The signature covers the host, so presigned URLs are signed for the host the browser
        # uses (e.g. https://files.example.et proxied to the storage server). Signing needs no network call.
        if public_endpoint and public_endpoint != endpoint:
            self.presign_client = session.client("s3", endpoint_url=public_endpoint, config=client_config)
        else:
            self.presign_client = self.s3_client

    def ensure_bucket(self) -> None:
        """Create the bucket if it is missing (S3_AUTO_CREATE_BUCKET, self-hosted storage)."""
        try:
            self.s3_client.head_bucket(Bucket=S3_BUCKET_NAME)
        except ClientError:
            self.s3_client.create_bucket(Bucket=S3_BUCKET_NAME)

    @staticmethod
    def public_object_url(object_key: str) -> str:
        """URL of a public-read object."""
        _, public_endpoint = storage_endpoints()
        if public_endpoint:
            return f"{public_endpoint.rstrip('/')}/{S3_BUCKET_NAME}/{object_key}"
        return f"https://{S3_BUCKET_NAME}.s3.{S3_REGION}.amazonaws.com/{object_key}"

    @classmethod
    def _validate_file(cls, file: UploadFile):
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
                    f"Allowed: {', '.join(sorted(cls.ALLOWED_EXTENSIONS))}"
                ),
            )

        # Optional: extra validation using content_type
        if file.content_type not in cls.ALLOWED_CONTENT_TYPES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Content type {file.content_type} not allowed."
            )

    async def upload_file(self, file: UploadFile, public: bool = False) -> str:
        return await self.upload_file_with_upload_prefix(file=file, public=False, s3_upload_prefix = "uploads/")
    
    async def upload_file_with_upload_prefix(self, file: UploadFile, public: bool = False, s3_upload_prefix: str="uploads/") -> str:
        """
        Uploads a file to S3.

        - PDFs will open inline in browser
        - Works with presigned URLs
        - No manual URL signing issues
        """

        self._validate_file(file)

        file_ext = Path(file.filename).suffix.lower()
        unique_filename = f"{uuid.uuid4()}{file_ext}"
        object_key = f"{s3_upload_prefix}{unique_filename}"

        # 🔑 IMPORTANT: These headers MUST be fixed at upload time
        extra_args = {
            "ContentType": file.content_type or "application/octet-stream",
            "ContentDisposition": "inline",
        }

        if public:
            extra_args["ACL"] = "public-read"

        try:
            contents = await file.read()

            self.s3_client.put_object(
                Bucket=S3_BUCKET_NAME,
                Key=object_key,
                Body=contents,
                **extra_args,
            )

        except (ClientError, BotoCoreError) as exc:
            import traceback
            error_msg = str(exc)
            error_code = getattr(exc, 'response', {}).get('Error', {}).get('Code', 'Unknown')
            print(f"S3 upload error: {error_code} - {error_msg}")
            print(traceback.format_exc())
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to upload file to S3: {error_code} - {error_msg}",
            ) from exc

        finally:
            await file.close()

        # DO NOT construct URLs manually for private files
        if public:
            return self.public_object_url(object_key)

        return object_key

    async def generate_presigned_url(self, object_key: str,file_ext: str, expiration: int = 3600) -> str:
        """
        Generates a presigned URL for private files.
        
        Args:
            object_key: The S3 object key returned from upload_file()
            expiration: URL expiration time in seconds (default: 1 hour)
        
        Returns:
            str: Presigned URL
        """
        content_type = get_mime_type(file_ext)

        try:
            url = self.presign_client.generate_presigned_url(
                "get_object",
                Params={"Bucket": S3_BUCKET_NAME, 
                        "Key": object_key, 
                        "ResponseContentType": content_type,
                        "ResponseContentDisposition": "inline"},
                ExpiresIn=expiration,
            )
            return url
        except ClientError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to generate presigned URL"
            ) from exc
        
    def generate_download_url(self, object_key: str, file_ext: str, download_name: str,
                              expiration: int = 300) -> str:
        """
        Short-lived presigned GET URL that downloads as an attachment (sync, for sync endpoints).
        Raises ClientError / BotoCoreError on failure; callers decide how to degrade.
        """
        safe_name = (download_name or "document").replace('"', "").replace("\r", "").replace("\n", "")
        return self.presign_client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": S3_BUCKET_NAME,
                "Key": object_key,
                "ResponseContentType": get_mime_type(file_ext),
                "ResponseContentDisposition": f'attachment; filename="{safe_name}"',
            },
            ExpiresIn=expiration,
        )

    async def delete_file(self, object_key: str) -> bool:
        """
        Deletes a file from S3 using its object key.

        Args:
            object_key (str): The full S3 object key (e.g., "uploads/123e4567-e89b-12d3-a456-426614174000.pdf")

        Returns:
            bool: True if deletion was successful

        Raises:
            HTTPException: 404 if file not found, 500 for other errors
        """
        try:
            # First, check if the object exists (head_object raises 404 if not)
            self.s3_client.head_object(Bucket=S3_BUCKET_NAME, Key=object_key)

            # Delete the object
            self.s3_client.delete_object(Bucket=S3_BUCKET_NAME, Key=object_key)

            return True

        except ClientError as exc:
            error_code = exc.response["Error"]["Code"]

            if error_code == "404":
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"File not found in S3: {object_key}"
                )
            else:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail="Failed to delete file from S3"
                ) from exc