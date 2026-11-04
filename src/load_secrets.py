"""
Load secrets before settings initialization. This module should be imported FIRST in main.py.

SECRETS_BACKEND=env (default when self-hosting): nothing to do, Settings reads the environment /
.env file (Docker Compose passes .env.production). SECRETS_BACKEND=aws: read the JSON secret from
AWS Secrets Manager into os.environ. Inside AWS Lambda the default stays aws.
"""
import os
import json


def secrets_backend() -> str:
    default = 'aws' if os.environ.get('AWS_LAMBDA_FUNCTION_NAME') else 'env'
    return (os.environ.get('SECRETS_BACKEND') or default).strip().lower()


def load_secrets_from_aws():
    """Load secrets from AWS Secrets Manager and inject into os.environ"""

    env = os.environ.get('ENV', 'LOCAL').upper()

    if secrets_backend() != 'aws':
        return

    # Only load secrets in PROD or DEV environments
    if env not in ['PROD', 'DEV']:
        print(f"Skipping secrets loading for environment: {env}")
        return
    
    try:
        import boto3
        from botocore.exceptions import ClientError
        
        secret_name = os.environ.get('SECRET_NAME', 'backend')
        region = os.environ.get('AWS_REGION', 'us-east-1')
        
        # For dev environment, default to backend-dev if not specified
        if env == 'DEV' and secret_name == 'backend':
            secret_name = 'backend-dev'
        
        print(f"Loading secrets from AWS Secrets Manager: {secret_name} in {region}")
        
        # Create Secrets Manager client
        client = boto3.client('secretsmanager', region_name=region)
        
        # Get secret value
        response = client.get_secret_value(SecretId=secret_name)
        
        if 'SecretString' in response:
            secrets = json.loads(response['SecretString'])
            
            # Map secret keys to environment variable names that Settings expects
            # Note: Only set if not already in environment (preserve Lambda env vars)
            key_mapping = {
                'DB_HOST': 'DB_HOST',
                'DB_NAME': 'DB_NAME',
                'DB_USER': 'DB_USERNAME',
                'DB_PASS': 'DB_PASSWORD',
                'DB_PORT': 'DB_PORT',
                'MAIL_FROM': 'MAIL_FROM',
                'MAIL_USERNAME': 'MAIL_USERNAME',
                'MAIL_PASSWORD': 'MAIL_PASSWORD',
                'MAIL_PORT': 'MAIL_PORT',
                'MAIL_SERVER': 'MAIL_SERVER',
                'S3_BUCKET': 'S3_BUCKET_NAME',
                'S3_REGION': 'S3_REGION',
                'AWS_ACCESS_KEY_ID': 'AWS_ACCESS_KEY_ID',
                'AWS_SECRET_ACCESS_KEY': 'AWS_SECRET_ACCESS_KEY',
                'JWT_SECRET_KEY': 'JWT_SECRET_KEY',
                'ENABLE_AUTO_MIGRATION': 'ENABLE_AUTO_MIGRATION',
                'SQS_QUEUE_URL': 'SQS_QUEUE_URL',
                'SQS_QUEUE_NAME': 'SQS_QUEUE_NAME',
                # CORS - comma-separated list of allowed origins
                # Settings reads CORS_ORIGINS; the secret has historically been named CORS_ALLOWED_ORIGINS
                'CORS_ALLOWED_ORIGINS': 'CORS_ORIGINS',
                'CORS_ORIGINS': 'CORS_ORIGINS',
                # App config
                'ACCESS_TOKEN_EXPIRE_MINUTES': 'ACCESS_TOKEN_EXPIRE_MINUTES',
                'OTP_VALIDITY_MINUTES': 'OTP_VALIDITY_MINUTES',
                'REQUIRE_CAPTCHA': 'REQUIRE_CAPTCHA',
                # Swagger Basic Auth
                'SWAGGER_USERNAME': 'SWAGGER_USERNAME',
                'SWAGGER_PASSWORD': 'SWAGGER_PASSWORD',
                # Admin bootstrap settings
                'BOOTSTRAP_ADMIN': 'BOOTSTRAP_ADMIN',
                'ADMIN_EMAIL': 'ADMIN_EMAIL',
                'ADMIN_USER_NAME': 'ADMIN_USER_NAME',
                'ADMIN_PASSWORD': 'ADMIN_PASSWORD',
                'ADMIN_PHONE': 'ADMIN_PHONE',
                'ADMIN_FIRST_NAME': 'ADMIN_FIRST_NAME',
                'ADMIN_LAST_NAME': 'ADMIN_LAST_NAME',
                # GPS51 credentials
                'GPS51_USERNAME': 'GPS51_USERNAME',
                'GPS51_PASSWORD': 'GPS51_PASSWORD',
                # Token/code peppers (fall back to JWT_SECRET_KEY when unset)
                'AUTH_RESET_CODE_PEPPER': 'AUTH_RESET_CODE_PEPPER',
                'DRIVER_APP_CODE_PEPPER': 'DRIVER_APP_CODE_PEPPER',
                'ONBOARDING_TOKEN_PEPPER': 'ONBOARDING_TOKEN_PEPPER',
                'PHONE_OTP_SECRET': 'PHONE_OTP_SECRET',
                # SMS / Telegram
                'AFROMESSAGE_TOKEN': 'AFROMESSAGE_TOKEN',
                'AFROMESSAGE_IDENTIFIER_ID': 'AFROMESSAGE_IDENTIFIER_ID',
                'TELEGRAM_BOT_TOKEN': 'TELEGRAM_BOT_TOKEN',
                'TELEGRAM_WEBHOOK_PATH_SECRET': 'TELEGRAM_WEBHOOK_PATH_SECRET',
                'TELEGRAM_WEBHOOK_HEADER_SECRET': 'TELEGRAM_WEBHOOK_HEADER_SECRET',
                # Payout rails
                'FINANCE_TELEBIRR_APP_SECRET': 'FINANCE_TELEBIRR_APP_SECRET',
                'FINANCE_TELEBIRR_PRIVATE_KEY_PEM': 'FINANCE_TELEBIRR_PRIVATE_KEY_PEM',
                'FINANCE_TELEBIRR_PUBLIC_KEY_PEM': 'FINANCE_TELEBIRR_PUBLIC_KEY_PEM',
                'FINANCE_CBE_BIRR_API_KEY': 'FINANCE_CBE_BIRR_API_KEY',
                'FINANCE_CBE_BIRR_HMAC_SECRET': 'FINANCE_CBE_BIRR_HMAC_SECRET',
                'FINANCE_PAYOUT_SIM_CALLBACK_SECRET': 'FINANCE_PAYOUT_SIM_CALLBACK_SECRET',
                'FINANCE_BANK_BATCH_DEBIT_ACCOUNT': 'FINANCE_BANK_BATCH_DEBIT_ACCOUNT',
            }
            
            # Set environment variables from secrets (only if not already set)
            for secret_key, env_key in key_mapping.items():
                if secret_key in secrets:
                    value = secrets[secret_key]
                    if value is not None and env_key not in os.environ:  # Skip null values and don't override existing
                        os.environ[env_key] = str(value)
                        # Don't log sensitive keys
                        if secret_key not in ('DB_PASS', 'MAIL_PASSWORD', 'JWT_SECRET_KEY', 'ADMIN_PASSWORD',
                                              'AWS_SECRET_ACCESS_KEY', 'TELEBIRR_APP_SECRET', 'TELEBIRR_PRIV_KEY'):
                            print(f"Set {env_key} from secret {secret_key}")
            
            # Handle special cases
            if 'ENV' in secrets and 'ENV' not in os.environ:
                os.environ['ENV'] = secrets['ENV'].upper()
            
            # Handle boolean values that come as strings
            if 'ENABLE_AUTO_MIGRATION' in secrets and 'ENABLE_AUTO_MIGRATION' not in os.environ:
                value = secrets['ENABLE_AUTO_MIGRATION']
                # Convert string to bool
                if isinstance(value, str):
                    os.environ['ENABLE_AUTO_MIGRATION'] = 'true' if value.lower() in ('true', '1', 'yes', 'on') else 'false'
                else:
                    os.environ['ENABLE_AUTO_MIGRATION'] = str(bool(value))
            
            # Handle BOOTSTRAP_ADMIN boolean parsing
            if 'BOOTSTRAP_ADMIN' in secrets and 'BOOTSTRAP_ADMIN' not in os.environ:
                value = secrets['BOOTSTRAP_ADMIN']
                if isinstance(value, str):
                    os.environ['BOOTSTRAP_ADMIN'] = 'true' if value.lower() in ('true', '1', 'yes', 'on') else 'false'
                else:
                    os.environ['BOOTSTRAP_ADMIN'] = str(bool(value))
            
            # Set S3_REGION from AWS_REGION if S3_REGION not set
            if 'S3_REGION' not in os.environ:
                # Try from secrets first
                if 'S3_REGION' in secrets:
                    os.environ['S3_REGION'] = str(secrets['S3_REGION'])
                # Fallback to AWS_REGION from secrets or environment
                elif 'AWS_REGION' in secrets:
                    os.environ['S3_REGION'] = str(secrets['AWS_REGION'])
                elif 'AWS_REGION' in os.environ:
                    os.environ['S3_REGION'] = os.environ['AWS_REGION']
                else:
                    # Default fallback to the region we're using for Secrets Manager
                    os.environ['S3_REGION'] = region
            
            # Handle CORS - support JSON array or comma-separated string, map to CORS_ORIGINS
            if 'CORS_ORIGINS' in secrets and 'CORS_ORIGINS' not in os.environ:
                val = secrets['CORS_ORIGINS']
                if isinstance(val, list):
                    # Handle ["*"] or ["http://localhost:3000", ...]
                    os.environ['CORS_ORIGINS'] = ','.join(str(x) for x in val)
                else:
                    os.environ['CORS_ORIGINS'] = str(val)
            elif 'CORS_ALLOWED_ORIGINS' in secrets and 'CORS_ORIGINS' not in os.environ:
                val = secrets['CORS_ALLOWED_ORIGINS']
                if isinstance(val, list):
                    os.environ['CORS_ORIGINS'] = ','.join(str(x) for x in val)
                else:
                    os.environ['CORS_ORIGINS'] = str(val)
            elif 'CORS_ORIGINS' not in os.environ and env == 'DEV':
                # Default for DEV: allow all origins (wildcard)
                os.environ['CORS_ORIGINS'] = '*'
            
            # Set BASE_URL default if not in secrets or env
            if 'BASE_URL' not in os.environ:
                if env == 'DEV':
                    os.environ['BASE_URL'] = 'https://dev-api.wetruck.ai'
                elif env == 'PROD':
                    os.environ['BASE_URL'] = 'https://prod-api.wetruck.ai'
                else:
                    os.environ['BASE_URL'] = 'http://localhost:8000'
            
            # Set defaults for required fields if not in secrets or env
            if 'COMPANY_NAME' not in os.environ:
                company_name = secrets.get('COMPANY_NAME', 'WeTruck')
                os.environ['COMPANY_NAME'] = str(company_name)
            
            if 'TELEBIRR_INTEGRATION_URL' in secrets and 'TELEBIRR_INTEGRATION_URL' not in os.environ:
                os.environ['TELEBIRR_INTEGRATION_URL'] = secrets['TELEBIRR_INTEGRATION_URL']
            
            print(f"✅ Successfully loaded secrets from AWS Secrets Manager")
            
    except ClientError as e:
        error_code = e.response['Error']['Code']
        print(f"❌ AWS Secrets Manager error ({error_code}): {e}")
        # Don't raise - let it continue with env vars from Lambda
    except ImportError:
        print("❌ boto3 not available - using Lambda environment variables")
    except Exception as e:
        print(f"❌ Unexpected error loading secrets: {e}")
        # Don't raise - let it continue with env vars from Lambda

# Auto-run when imported
load_secrets_from_aws()