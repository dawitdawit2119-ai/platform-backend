"""Onboarding emails (rendered from src/email/templates/onboarding_*.html).

Every function swallows and logs errors: they run as background tasks after the commit,
so a failing SMTP server never changes the API response (and can't reveal whether an account exists).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.core.app_logging import logger
from src.core.settings.onboarding_settings import onboarding_settings
from src.email.renderer import render_template
from src.email.sender import send_email


def _send(template: str, to_email: str, subject: str, context: Dict[str, Any]) -> None:
    try:
        html = render_template(template, context)
        send_email(to_email=to_email, subject=subject, message=html)
    except Exception:  # noqa: BLE001
        logger.exception("Failed to send onboarding email", extra={"template": template})


def send_verify_email(to_email: str, contact_name: str, organization_name: str, token: str) -> None:
    _send(
        "onboarding_verify_email.html",
        to_email,
        "Verify your email address",
        {
            "contact_name": contact_name,
            "organization_name": organization_name,
            "verify_url": onboarding_settings.verify_email_url(token),
            "validity_hours": onboarding_settings.email_verification_ttl_hours,
        },
    )


def send_account_exists(to_email: str, contact_name: str) -> None:
    _send(
        "onboarding_account_exists.html",
        to_email,
        "Registration attempt with your email",
        {"contact_name": contact_name, "login_url": onboarding_settings.login_url()},
    )


def send_approved(to_email: str, contact_name: str, organization_name: str) -> None:
    _send(
        "onboarding_approved.html",
        to_email,
        "Your account has been approved",
        {
            "contact_name": contact_name,
            "organization_name": organization_name,
            "login_url": onboarding_settings.login_url(),
        },
    )


def send_rejected(to_email: str, contact_name: str, organization_name: str, reason: str) -> None:
    _send(
        "onboarding_rejected.html",
        to_email,
        "Your application was not approved",
        {
            "contact_name": contact_name,
            "organization_name": organization_name,
            "reason": reason,
            "login_url": onboarding_settings.login_url(),
        },
    )


def send_changes_requested(
    to_email: str,
    contact_name: str,
    organization_name: str,
    reason: str,
    document_rejections: Optional[List[Dict[str, str]]] = None,
) -> None:
    _send(
        "onboarding_changes_requested.html",
        to_email,
        "Changes requested on your application",
        {
            "contact_name": contact_name,
            "organization_name": organization_name,
            "reason": reason,
            "document_rejections": document_rejections or [],
            "login_url": onboarding_settings.login_url(),
        },
    )


def send_team_invite(
    to_email: str,
    invitee_name: Optional[str],
    inviter_name: str,
    organization_name: str,
    token: str,
) -> None:
    _send(
        "onboarding_team_invite.html",
        to_email,
        f"You are invited to join {organization_name}",
        {
            "invitee_name": invitee_name,
            "inviter_name": inviter_name,
            "organization_name": organization_name,
            "accept_url": onboarding_settings.accept_invite_url(token),
            "validity_hours": onboarding_settings.invite_ttl_hours,
        },
    )
