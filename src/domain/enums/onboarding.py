from __future__ import annotations

from enum import Enum


class OnboardingStatusEnum(Enum):
    """Lifecycle of a self-registered organization (table organization_onboarding).

    An organization with no onboarding row (created by CS) is treated as APPROVED.
    """
    EMAIL_UNVERIFIED = "email_unverified"
    DOCUMENTS_REQUIRED = "documents_required"
    SUBMITTED = "submitted"
    CHANGES_REQUESTED = "changes_requested"
    REJECTED = "rejected"
    APPROVED = "approved"


class OnboardingTokenPurposeEnum(Enum):
    EMAIL_VERIFICATION = "email_verification"
    TEAM_INVITE = "team_invite"


class RequiredDocumentStateEnum(Enum):
    MISSING = "missing"
    PENDING = "pending"      # uploaded, waiting for CS review
    APPROVED = "approved"
    REJECTED = "rejected"    # CS set it in_active with a rejection reason; upload a new one
    EXPIRED = "expired"      # was approved but expired_at has passed
