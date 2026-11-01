"""Document verification models. Imported at the end of src/models/models.py so Alembic sees them.

Tables:
    document_verification - one active record per verified subject (org document, ship document,
                            manual payment); a re-upload supersedes the previous record.
    verification_setting  - per-doc-type rule settings (mode, spot-check rate, trust, SLA).

Enum columns store the lower-case enum VALUES (values_callable), as plain VARCHARs.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.db.session import Base
from src.domain.enums.verification import (
    DecisionSourceEnum,
    ProposedDecisionEnum,
    RiskLevelEnum,
    RuleModeEnum,
    VerificationStatusEnum,
    VerificationSubjectTypeEnum,
)
from src.models.models import AuditMixin


def _values(enum_cls):
    return [m.value for m in enum_cls]


def _enum(enum_cls, length: int):
    return SAEnum(enum_cls, native_enum=False, length=length, values_callable=_values,
                  validate_strings=True)


class DocumentVerification(Base, AuditMixin):
    __tablename__ = "document_verification"
    __table_args__ = (
        Index("ix_document_verification_subject", "subject_type", "subject_id"),
        # One active (non-superseded) record per subject
        Index(
            "uq_document_verification_active_subject",
            "subject_type", "subject_id",
            unique=True,
            postgresql_where=text("status <> 'superseded' AND deleted = false"),
        ),
        Index("ix_document_verification_status_due_at", "status", "due_at"),
        Index("ix_document_verification_doc_type_status", "doc_type", "status"),
        Index("ix_document_verification_organization_id", "organization_id"),
        Index("ix_document_verification_file_sha256", "file_sha256"),
        Index("ix_document_verification_assigned_to_user_id", "assigned_to_user_id"),
        Index("ix_document_verification_decided_at", "decided_at"),
    )

    subject_type: Mapped[VerificationSubjectTypeEnum] = mapped_column(_enum(VerificationSubjectTypeEnum, 30), nullable=False)
    subject_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # VerificationDocTypeEnum value (kept as a plain string so unknown/legacy types never break reads)
    doc_type: Mapped[str] = mapped_column(String(50), nullable=False)
    # The uploader's organization (owner of the subject)
    organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=False)
    uploaded_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)

    status: Mapped[VerificationStatusEnum] = mapped_column(
        _enum(VerificationStatusEnum, 30), nullable=False,
        default=VerificationStatusEnum.PENDING_REVIEW, server_default=VerificationStatusEnum.PENDING_REVIEW.value,
    )

    declared_fields: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    confirmed_fields: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    extracted_fields: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    extraction_provider: Mapped[str] = mapped_column(String(50), nullable=False, default="none", server_default="none")

    checks: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    risk_level: Mapped[Optional[RiskLevelEnum]] = mapped_column(_enum(RiskLevelEnum, 10), nullable=True)
    file_sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    proposed_decision: Mapped[Optional[ProposedDecisionEnum]] = mapped_column(_enum(ProposedDecisionEnum, 20), nullable=True)
    # Why the rules proposed what they proposed (list of short English strings)
    proposal_reasons: Mapped[Optional[list[Any]]] = mapped_column(JSONB, nullable=True)
    rule_mode_at_decision: Mapped[Optional[RuleModeEnum]] = mapped_column(_enum(RuleModeEnum, 10), nullable=True)
    spot_check: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))

    assigned_to_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    due_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    decided_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_source: Mapped[Optional[DecisionSourceEnum]] = mapped_column(_enum(DecisionSourceEnum, 10), nullable=True)
    rejection_reason_code: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    decision_note: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    # Set when the full run (local + external lookups + rules) finished in run_document_checks
    checks_ran_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    organization = relationship("Organization", foreign_keys=[organization_id])
    assigned_to = relationship("User", foreign_keys=[assigned_to_user_id])
    decided_by = relationship("User", foreign_keys=[decided_by_user_id])


class VerificationSetting(Base, AuditMixin):
    __tablename__ = "verification_setting"

    doc_type: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    mode: Mapped[RuleModeEnum] = mapped_column(
        _enum(RuleModeEnum, 10), nullable=False, default=RuleModeEnum.SHADOW, server_default=RuleModeEnum.SHADOW.value
    )
    spot_check_rate: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False, default=Decimal("0.10"),
                                                     server_default=text("0.10"))
    min_completed_shipments: Mapped[int] = mapped_column(Integer, nullable=False, default=3, server_default=text("3"))
    sla_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=24, server_default=text("24"))
    updated_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
