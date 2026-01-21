
# app/core/settings.py
from pydantic_settings import BaseSettings
from dotenv import load_dotenv
import os

# Load first_run.env if it exists (used for initial admin setup)
load_dotenv(".first_run.env")

class FurstRunSettings(BaseSettings):
    admin_email: str | None = None
    admin_user_name: str | None = None
    admin_password: str | None = None
    admin_phone: str | None = None
    admin_first_name: str = "System"
    admin_last_name: str = "Administrator"
    
    bootstrap_admin: bool = False  # Only enable if first-run setup is intended

    class Config:
        case_sensitive = False

# Global settings instance
first_run_Settings = FurstRunSettings()
