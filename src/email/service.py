from pydantic import EmailStr

from src.email.renderer import render_template
from src.email.sender import send_email


class EmailTemplateService:
    """
    Centralized email template service
    """

    @staticmethod
    def send_password_reset(
        to_email: EmailStr,
        user_name: str,
        reset_code: str,
        validity_minutes: int = 60, #FIXME MAKE IT DAYNAMIC
    ) -> None:
        html = render_template(
            "password_reset.html",
            {
                "user_name": user_name,
                "reset_code": reset_code,
                "validity_minutes": validity_minutes,
            },
        )

        send_email(
            to_email=to_email,
            subject="Password Reset Code",
            message=html,
        )

    @staticmethod
    def send_user_created(
        to_email: EmailStr,
        user_name: str,
        temporary_password: str,
    ) -> None:
        html = render_template(
            "user_created.html",
            {
                "user_name": user_name,
                "email": to_email,
                "temporary_password": temporary_password,
            },
        )

        send_email(
            to_email=to_email,
            subject="Your Account Has Been Created",
            message=html,
        )

    @staticmethod
    def send_document_expired(
        to_email: EmailStr,
        document_name: str,
        expired_at: str,
        rejection_reason: str = "Document expired",
    ) -> None:
        html = render_template(
            "document_expired.html",
            {
                "document_name": document_name,
                "expired_at": expired_at,
                "rejection_reason": rejection_reason,
            },
        )

        send_email(
            to_email=to_email,
            subject="Document Expired",
            message=html,
        )
