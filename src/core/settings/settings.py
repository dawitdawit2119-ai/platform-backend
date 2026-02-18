from typing import List, Optional
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import field_validator, model_validator
from src.core.settings.env import Environment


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
    jwt_secret_key: str = "dev-secret-key"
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
    SQS_QUEUE_URL: str
    SQS_QUEUE_NAME: str
    SQS_VISIBILITY_TIMEOUT: int = 30
    SQS_WAIT_TIME_SECONDS: int = 20
    SQS_MAX_NUMBER_OF_MESSAGES: int = 10

    cors_origins: str = "http://localhost:3000,http://localhost:5173"
    
    def get_cors_origins(self) -> List[str]:
        """Parse comma-separated CORS_ORIGINS into list."""
        if not self.cors_origins:
            return []
        # Handle wildcard
        origins = [x.strip() for x in self.cors_origins.split(",") if x.strip()]
        # If "*" is in the list, return empty list (will use allow_origin_regex instead)
        if "*" in origins:
            return []
        return origins
    
    def should_allow_all_origins(self) -> bool:
        """Check if CORS should allow all origins (wildcard)."""
        if not self.cors_origins:
            return False
        origins = [x.strip() for x in self.cors_origins.split(",") if x.strip()]
        return "*" in origins or self.env in (Environment.DEV, Environment.LOCAL)
    swagger_password: str
    swagger_username: str
    base_url: str
    gps51_password: str
    gps51_username: str
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", )


settings = Settings()
