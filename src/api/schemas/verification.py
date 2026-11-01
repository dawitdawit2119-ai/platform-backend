"""Request / response schemas for document verification (docs/document-verification.md).

Kept free of model / service imports so other schema modules can embed VerificationSummary.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.domain.enums.verification import (
    RuleModeEnum,
    VerificationRejectionReasonEnum,
)


class CheckResult(BaseModel):
    model_config = ConfigDict(extra="allow")

    code: str
    status: str = Field(..., description="pass | warn | fail | skipped")
    message: str = ""
    details: Dict[str, Any] = Field(default_factory=dict)


class VerificationSummary(BaseModel):
    """Embedded as `verification` in document responses (contract section 5)."""
    model_config = ConfigDict(extra="allow")

    id: int
    status: str
    risk_level: Optional[str] = None
    checks: List[CheckResult] = Field(default_factory=list)
    failed_checks: List[str] = Field(default_factory=list)
    due_at: Optional[datetime] = None
    # Additive: lets uploaders poll until the background run (lookups + rules) finished
    checks_ran_at: Optional[datetime] = None
    checks_complete: bool = False
    rejection_reason_code: Optional[str] = None
    decision_note: Optional[str] = None


class SubjectLink(BaseModel):
    model_config = ConfigDict(extra="allow")

    kind: str
    id: int


class VerificationListItem(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: int
    subject_type: str
    subject_id: int
    doc_type: str
    organization_id: int
    organization_name: Optional[str] = None
    status: str
    risk_level: Optional[str] = None
    checks: List[CheckResult] = Field(default_factory=list)
    failed_checks: List[str] = Field(default_factory=list)
    declared_fields: Optional[Dict[str, Any]] = None
    confirmed_fields: Optional[Dict[str, Any]] = None
    proposed_decision: Optional[str] = None
    proposal_reasons: Optional[List[Any]] = None
    rule_mode_at_decision: Optional[str] = None
    spot_check: bool = False
    due_at: Optional[datetime] = None
    overdue: bool = False
    assigned_to_user_id: Optional[int] = None
    assignee_name: Optional[str] = None
    decided_by_user_id: Optional[int] = None
    decided_by_name: Optional[str] = None
    decided_at: Optional[datetime] = None
    decision_source: Optional[str] = None
    rejection_reason_code: Optional[str] = None
    decision_note: Optional[str] = None
    checks_ran_at: Optional[datetime] = None
    document_url: Optional[str] = None
    file_ext: Optional[str] = None
    subject_link: Optional[SubjectLink] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class VerificationListResponse(BaseModel):
    status: bool = True
    message: Optional[str] = None
    items: List[VerificationListItem]
    total: int
    page: int
    per_page: int
    pages: int


class VerificationDetail(VerificationListItem):
    extracted_fields: Optional[Dict[str, Any]] = None
    extraction_provider: Optional[str] = None
    file_sha256: Optional[str] = None
    uploaded_by_user_id: Optional[int] = None
    uploaded_by_name: Optional[str] = None
    history: List[Dict[str, Any]] = Field(default_factory=list)
    related: Dict[str, Any] = Field(default_factory=dict)
    previous_versions: List[Dict[str, Any]] = Field(default_factory=list)


class ApproveRequest(BaseModel):
    confirmed_fields: Optional[Dict[str, Any]] = Field(
        None, description="Corrected / confirmed values; checks re-run on them before approving"
    )
    note: Optional[str] = Field(None, max_length=1000)
    override: bool = Field(False, description="Approve although hard checks still fail (note required)")

    @model_validator(mode="after")
    def _override_needs_note(self):
        if self.override and not (self.note and self.note.strip()):
            raise ValueError("note is required when override is true")
        return self


class RejectRequest(BaseModel):
    reason_code: VerificationRejectionReasonEnum
    note: Optional[str] = Field(None, max_length=1000)


class DecisionResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: bool = True
    message: str
    verification: VerificationDetail


class ReasonItem(BaseModel):
    code: str
    label_en: str


class VerificationSettingItem(BaseModel):
    doc_type: str
    mode: RuleModeEnum
    spot_check_rate: float
    min_completed_shipments: int
    sla_hours: int
    is_default: bool = False
    updated_at: Optional[datetime] = None
    updated_by_user_id: Optional[int] = None


class VerificationSettingUpdate(BaseModel):
    doc_type: str
    mode: Optional[RuleModeEnum] = None
    spot_check_rate: Optional[float] = Field(None, ge=0, le=1)
    min_completed_shipments: Optional[int] = Field(None, ge=0, le=10000)
    sla_hours: Optional[int] = Field(None, ge=1, le=24 * 30)


class VerificationSettingsResponse(BaseModel):
    status: bool = True
    items: List[VerificationSettingItem]


class DocTypeAgreement(BaseModel):
    doc_type: str
    human_decided_with_auto_proposal: int
    human_approved: int
    agreement_rate: Optional[float] = None


class VerificationStatsResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: bool = True
    counts_by_status: Dict[str, int]
    counts_by_tab: Dict[str, int]
    overdue: int
    window_days: int
    decided_in_window: int
    avg_time_to_decision_hours: Optional[float] = None
    auto_approval_rate: Optional[float] = None
    shadow_agreement: List[DocTypeAgreement] = Field(default_factory=list)
    pending_by_doc_type: Dict[str, int] = Field(default_factory=dict)
