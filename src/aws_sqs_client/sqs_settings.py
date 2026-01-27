# from typing import Optional
# from pydantic_settings import BaseSettings, SettingsConfigDict

# class SQSSettings(BaseSettings):
#     AWS_REGION: str = "us-east-1"
#     AWS_ACCESS_KEY_ID: Optional[str] = None
#     AWS_SECRET_ACCESS_KEY: Optional[str] = None
#     SQS_QUEUE_URL: str
#     SQS_QUEUE_NAME: str
#     SQS_VISIBILITY_TIMEOUT: int = 30
#     SQS_WAIT_TIME_SECONDS: int = 20
#     SQS_MAX_NUMBER_OF_MESSAGES: int = 10

#     # Pydantic v2 settings for env file
#     model_config = SettingsConfigDict(env_file=".env")

# # Instantiate settings
# sqs_settings = SQSSettings()