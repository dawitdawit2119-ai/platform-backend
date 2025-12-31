from __future__ import annotations

import smtplib
import ssl
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Optional

from pydantic import EmailStr

from src.core.app_logging import logger
from src.core.settings.settings import settings


def send_email(
    to_email: EmailStr,
    subject: str,
    message: str,
    attachment_bytes: Optional[bytes] = None,
    attachment_name: Optional[str] = None,
) -> None:
    """
    Function to send an email using smtplib.

    Args:
        to_email (EmailStr): Recipient email address
        subject (str): Email subject
        message (str): Email body in HTML
        attachment_bytes (Optional[bytes]): File content as bytes to attach
        attachment_name (Optional[str]): File name for the attachment
    - If no attachment_bytes is provided, it behaves exactly like before.
    """
    try:
        msg = MIMEMultipart()
        msg["From"] = settings.mail_from
        msg["To"] = to_email
        msg["Subject"] = subject

        # Attach the HTML message
        msg.attach(MIMEText(message, "html"))

        # Attach file if provided
        if attachment_bytes and attachment_name:
            part = MIMEApplication(attachment_bytes, Name=attachment_name)
            part["Content-Disposition"] = f'attachment; filename="{attachment_name}"'
            msg.attach(part)

        # Send email via SMTP SSL
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(settings.mail_server, settings.mail_port, context=context) as server:
            server.login(settings.mail_username, settings.mail_password)
            server.sendmail(settings.mail_from, to_email, msg.as_string())
            logger.info(f"Email sent to {to_email} successfully")

    except smtplib.SMTPAuthenticationError:
        logger.error("Authentication failed. Check your username and app password.")
        raise

    except Exception:
        logger.exception(f"Failed to send email to {to_email}.")
        raise
