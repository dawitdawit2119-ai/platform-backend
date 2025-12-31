from typing import Set
from src.core.exceptions import CustomHTTPException
from fastapi import status
from mimetypes import guess_type

ALLOWED_EXTENSIONS: Set[str] = {".pdf", ".jpg", ".jpeg", ".png"}

def validate_extension_from_filename(filename: str) -> str:
    """
    Validate the file extension from the filename string.
    Raises a client-readable CustomHTTPException if invalid.
    Returns the lowercase file extension if valid.
    """
    filename = filename.lower().strip()
    ext = "." + filename.split(".")[-1] if "." in filename else ""

    if ext not in ALLOWED_EXTENSIONS:
        allowed = ", ".join(ext.upper() for ext in ALLOWED_EXTENSIONS)
        raise CustomHTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"This file type can’t be uploaded. Allowed formats: {allowed}.",
            code="INVALID_FILE_EXTENSION"
        )

    return ext



def get_mime_type(file_ext: str) -> str:
    """
    Returns the correct MIME type for a given file extension.
    Defaults to 'application/octet-stream' if unknown.
    """
    mime, _ = guess_type(f"file{file_ext}")
    return mime or "application/octet-stream"
