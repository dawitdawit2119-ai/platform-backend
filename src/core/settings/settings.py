import os
import sys
from typing import List, Literal, Optional
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import field_validator, model_validator
from src.core.settings.env import Environment

DEFAULT_JWT_SECRET_KEY = "dev-secret-key"
MIN_JWT_SECRET_KEY_LENGTH = 32


class Settings(BaseSettings):
    """
    Class to hold variables settings.
    """
    env: Environment = Environment.DEV
    db_host: str = ""
    db_name: str = ""
    db_username: str = ""
    db_port: int = 5321
    db_password: str = ""
    access_token_expire_minutes: int = 60
    jwt_secret_key: str = DEFAULT_JWT_SECRET_KEY
    jwt_algorithm: str = "HS256"
    s3_bucket_name: str = ""
    s3_region: str = ""
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    database_url: str = ""
    mail_username: str
    mail_password: str
    mail_from: str
    mail_port: int
    mail_server: str
    otp_validity_minutes: int = 60
    enable_auto_migration: bool = False
    require_captcha: bool = True
    company_name: str
    telebirr_integration_url: str = ""
    AWS_REGION: str = "us-east-1"
    SQS_QUEUE_URL: str = ""
    SQS_QUEUE_NAME: str = ""
    SQS_VISIBILITY_TIMEOUT: int = 30
    SQS_WAIT_TIME_SECONDS: int = 20
    SQS_MAX_NUMBER_OF_MESSAGES: int = 10

    # Self-hosted by default (S3-compatible server such as SeaweedFS + PostgreSQL job queue). Inside AWS Lambda, backends that
    # are not set explicitly fall back to S3 / SQS so the existing AWS deployment keeps working.
    # "selfhosted" = any S3-compatible server (SeaweedFS in docker-compose.prod.yml); "minio" is an alias
    storage_backend: Literal["selfhosted", "minio", "s3"] = "selfhosted"
    s3_endpoint_url: str = ""  # S3 API of the storage server, e.g. http://storage:8333; empty = AWS S3
    s3_public_endpoint_url: str = ""  # browser-reachable host for presigned URLs; empty = s3_endpoint_url
    s3_force_path_style: Optional[bool] = None  # default: True unless storage_backend is "s3"
    s3_auto_create_bucket: bool = False

    queue_backend: Literal["postgres", "sqs"] = "postgres"
    job_worker_concurrency: int = 4
    job_worker_poll_seconds: float = 2.0
    job_max_attempts: int = 5
    job_lock_timeout_seconds: int = 900  # a running job older than this is treated as crashed
    job_retention_days: int = 14  # finished jobs are deleted after this many days
    run_embedded_worker: bool = False  # local dev: run the job worker inside the API process

    cors_origins: str = "http://localhost:3000,http://localhost:5173"
    
    def get_cors_origins(self) -> List[str]:
        """Parse comma-separated CORS_ORIGINS into list."""
        if not self.cors_origins:
            return []
        # Handle wildcard
        origins = [x.strip() for x in self.cors_origins.split(",") if x.strip()]
        # "*" is only honoured for LOCAL (see should_allow_all_origins); elsewhere it allows nothing
        if "*" in origins:
            return []
        return origins
    
    def should_allow_all_origins(self) -> bool:
        """
        Check if CORS should allow all origins (wildcard).
        Only ever true for LOCAL: a wildcard origin with credentials lets any site
        make authenticated requests. DEV/PROD must list origins in CORS_ORIGINS.
        """
        return self.env == Environment.LOCAL

    @model_validator(mode="after")
    def resolve_lambda_backends(self) -> "Settings":
        """Inside Lambda, backends left unset keep using the AWS services."""
        if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
            if "storage_backend" not in self.model_fields_set:
                self.storage_backend = "s3"
            if "queue_backend" not in self.model_fields_set:
                self.queue_backend = "sqs"
        return self

    @model_validator(mode="after")
    def validate_jwt_secret_key(self) -> "Settings":
        """Refuse to start outside LOCAL (and tests) with a default or weak JWT secret."""
        if self.env == Environment.LOCAL or "pytest" in sys.modules:
            return self
        if (
            self.jwt_secret_key == DEFAULT_JWT_SECRET_KEY
            or len(self.jwt_secret_key) < MIN_JWT_SECRET_KEY_LENGTH
        ):
            raise ValueError(
                f"JWT_SECRET_KEY must be set to a random value of at least "
                f"{MIN_JWT_SECRET_KEY_LENGTH} characters when ENV={self.env.value}"
            )
        return self
    swagger_password: str
    swagger_username: str
    base_url: str
    gps51_password: str
    gps51_username: str
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", )


settings = Settings()
