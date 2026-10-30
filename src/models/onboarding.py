"""onboarding models. Imported at the end of src/models/models.py so Alembic sees them.

Tables:
    organization_onboarding - approval state of a self-registered organization (one row per org).
                              Organizations without a row (created by CS) count as approved.
    onboarding_token        - single-use HMAC-stored tokens: email verification and team invitations.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.db.session import Base  # noqa: F401
from src.domain.enums.onboarding import OnboardingStatusEnum, OnboardingTokenPurposeEnum
from src.models.models import AuditMixin


class OrganizationOnboarding(Base, AuditMixin):
    __tablename__ = "organization_onboarding"
    __table_args__ = (
        Index("ix_organization_onboarding_status_submitted_at", "status", "submitted_at"),
    )

    organization_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("organization.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    # The user created at sign-up; only this user may invite teammates.
    owner_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True, index=True)
    status: Mapped[OnboardingStatusEnum] = mapped_column(
        SAEnum(OnboardingStatusEnum, native_enum=False, length=30),
        nullable=False,
        default=OnboardingStatusEnum.EMAIL_UNVERIFIED,
    )
    # Ethiopian taxpayer identification number (10 digits) and trade licence number, used for duplicate checks.
    tin: Mapped[Optional[str]] = mapped_column(String(10), nullable=True, index=True)
    trade_licence_number: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    signup_ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    email_verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    submission_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)

    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    reviewed_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    review_reason: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)  # last reject / change request

    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)

    organization = relationship("Organization", foreign_keys=[organization_id])
    owner = relationship("User", foreign_keys=[owner_user_id])


class OnboardingToken(Base, AuditMixin):
    """Single-use token. Only an HMAC of the raw token is stored (`code_hash` is redacted in audit_log)."""
    __tablename__ = "onboarding_token"
    __table_args__ = (
        Index("ix_onboarding_token_org_purpose_email", "organization_id", "purpose", "email"),
    )

    purpose: Mapped[OnboardingTokenPurposeEnum] = mapped_column(
        SAEnum(OnboardingTokenPurposeEnum, native_enum=False, length=30), nullable=False
    )
    code_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    organization_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("organization.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("user.id", ondelete="CASCADE"), nullable=True, index=True
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    invited_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    first_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    last_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
