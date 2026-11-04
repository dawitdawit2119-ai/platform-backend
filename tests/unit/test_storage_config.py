"""Storage endpoint configuration (self-hosted S3-compatible server vs Amazon S3)."""
from urllib.parse import urlparse

import pytest

from src.core.settings.settings import settings
from src.services import s3_service
from src.services.s3_service import S3FileService, storage_endpoints


@pytest.fixture
def storage(monkeypatch):
    def configure(**values):
        for key, value in values.items():
            monkeypatch.setattr(settings, key, value)
    return configure


def test_selfhosted_defaults_to_local_endpoint(storage):
    storage(storage_backend="selfhosted", s3_endpoint_url="", s3_public_endpoint_url="")
    assert storage_endpoints() == ("http://localhost:8333", "http://localhost:8333")


def test_public_endpoint_used_for_presigned_urls(storage, monkeypatch):
    storage(storage_backend="selfhosted", s3_endpoint_url="http://storage:8333",
            s3_public_endpoint_url="https://files.example.et", s3_force_path_style=None)
    monkeypatch.setattr(s3_service, "S3_BUCKET_NAME", "wetruck")
    monkeypatch.setattr(s3_service, "AWS_ACCESS_KEY_ID", "storage-user")
    monkeypatch.setattr(s3_service, "AWS_SECRET_ACCESS_KEY", "storage-secret")
    from tests import conftest
    monkeypatch.setattr(S3FileService, "__init__", conftest.ORIGINAL_S3_INIT)
    service = S3FileService()
    assert service.presign_client is not service.s3_client
    assert service.s3_client.meta.endpoint_url == "http://storage:8333"
    url = service.generate_download_url("uploads/a.pdf", ".pdf", "a.pdf")
    parsed = urlparse(url)
    assert parsed.netloc == "files.example.et"
    assert parsed.path == "/wetruck/uploads/a.pdf"  # path-style, as self-hosted servers expect
    assert "X-Amz-Signature" in url


def test_public_object_url(storage, monkeypatch):
    monkeypatch.setattr(s3_service, "S3_BUCKET_NAME", "wetruck")
    storage(storage_backend="selfhosted", s3_endpoint_url="http://storage:8333", s3_public_endpoint_url="https://files.example.et/")
    assert S3FileService.public_object_url("k.png") == "https://files.example.et/wetruck/k.png"
    storage(storage_backend="s3", s3_endpoint_url="", s3_public_endpoint_url="")
    monkeypatch.setattr(s3_service, "S3_REGION", "eu-west-1")
    assert S3FileService.public_object_url("k.png") == "https://wetruck.s3.eu-west-1.amazonaws.com/k.png"


def test_lambda_keeps_aws_backends(monkeypatch):
    from src.core.settings.settings import Settings
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "rest-backend")
    monkeypatch.delenv("STORAGE_BACKEND", raising=False)
    monkeypatch.delenv("QUEUE_BACKEND", raising=False)
    lambda_settings = Settings()
    assert (lambda_settings.storage_backend, lambda_settings.queue_backend) == ("s3", "sqs")
    monkeypatch.setenv("QUEUE_BACKEND", "postgres")
    assert Settings().queue_backend == "postgres"


def test_secrets_backend_default(monkeypatch):
    from src.load_secrets import secrets_backend
    monkeypatch.delenv("SECRETS_BACKEND", raising=False)
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    assert secrets_backend() == "env"
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "rest-backend")
    assert secrets_backend() == "aws"
    monkeypatch.setenv("SECRETS_BACKEND", "env")
    assert secrets_backend() == "env"


def test_minio_is_an_alias_for_selfhosted(storage):
    storage(storage_backend="minio", s3_endpoint_url="", s3_public_endpoint_url="")
    assert storage_endpoints() == ("http://localhost:8333", "http://localhost:8333")
