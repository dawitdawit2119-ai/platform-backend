"""Schemas for incidents, incident attachments and claims."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.api.schemas.generic import PaginatedResponse
from src.domain.enums.claims import (
    ClaimAgainstPartyEnum,
    ClaimDecisionEnum,
    ClaimStatusEnum,
    ClaimTypeEnum,
    IncidentSeverityEnum,
    IncidentStatusEnum,
    IncidentTypeEnum,
)


def _strip_or_none(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    v = v.strip()
    return v or None


# ============================================================== incidents

class IncidentCreate(BaseModel):
    ship_id: int
    ship_item_id: Optional[int] = Field(None, description="Required for transporters")
    container_id: Optional[int] = None
    type: IncidentTypeEnum
    severity: IncidentSeverityEnum = IncidentSeverityEnum.MEDIUM
    title: Optional[str] = Field(None, max_length=255)
    description: Optional[str] = Field(None, max_length=2000)
    occurred_at: Optional[datetime] = Field(None, description="Defaults to now; cannot be in the future")
    latitude: Optional[float] = Field(None, ge=-90, le=90)
    longitude: Optional[float] = Field(None, ge=-180, le=180)
    location_description: Optional[str] = Field(None, max_length=500)

    @field_validator("title", "description", "location_description")
    @classmethod
    def strip_text(cls, v: Optional[str]) -> Optional[str]:
        return _strip_or_none(v)

    @model_validator(mode="after")
    def lat_lng_together(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be given together")
        return self


class IncidentUpdate(BaseModel):
    severity: Optional[IncidentSeverityEnum] = None
    status: Optional[IncidentStatusEnum] = None
    title: Optional[str] = Field(None, max_length=255)
    description: Optional[str] = Field(None, max_length=2000)
    occurred_at: Optional[datetime] = None
    latitude: Optional[float] = Field(None, ge=-90, le=90)
    longitude: Optional[float] = Field(None, ge=-180, le=180)
    location_description: Optional[str] = Field(None, max_length=500)
    resolution_note: Optional[str] = Field(None, max_length=2000)

    @field_validator("title", "description", "location_description", "resolution_note")
    @classmethod
    def strip_text(cls, v: Optional[str]) -> Optional[str]:
        return _strip_or_none(v)

    @model_validator(mode="after")
    def lat_lng_together(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be given together")
        return self


class IncidentFromAlertRequest(BaseModel):
    type: Optional[IncidentTypeEnum] = Field(None, description="Defaults from the alert type")
    severity: Optional[IncidentSeverityEnum] = Field(None, description="Defaults to the alert severity")
    description: Optional[str] = Field(None, max_length=2000)


class IncidentAttachmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    incident_id: int
    file_path: str
    file_ext: str
    file_name: Optional[str] = None
    content_type: Optional[str] = None
    description: Optional[str] = None
    uploaded_by_user_id: int
    uploaded_by_organization_id: Optional[int] = None
    created_at: datetime
    presigned_url: Optional[str] = None


class IncidentAttachmentListResponse(BaseModel):
    status: bool = True
    message: Optional[str] = None
    items: List[IncidentAttachmentResponse]


class IncidentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ship_id: int
    ship_item_id: Optional[int] = None
    container_id: Optional[int] = None
    truck_id: Optional[int] = None
    driver_id: Optional[int] = None
    shipper_organization_id: int
    transporter_organization_id: Optional[int] = None
    truck_alert_id: Optional[int] = None
    type: IncidentTypeEnum
    severity: IncidentSeverityEnum
    status: IncidentStatusEnum
    title: Optional[str] = None
    description: Optional[str] = None
    occurred_at: datetime
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    location_description: Optional[str] = None
    reported_by_user_id: int
    reported_by_organization_id: Optional[int] = None
    reported_by_role: str
    resolution_note: Optional[str] = None
    resolved_at: Optional[datetime] = None
    resolved_by_user_id: Optional[int] = None
    closed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    attachment_count: int = 0


class IncidentPaginatedResponse(PaginatedResponse):
    items: List[IncidentResponse]


# ============================================================== claims

class ClaimCreate(BaseModel):
    incident_id: int
    against_party: ClaimAgainstPartyEnum = ClaimAgainstPartyEnum.TRANSPORTER
    claim_type: ClaimTypeEnum
    claimed_amount: Decimal = Field(..., gt=0, max_digits=12, decimal_places=2)
    currency: Optional[str] = Field(None, min_length=3, max_length=3)
    description: Optional[str] = Field(None, max_length=2000)
    submit: bool = Field(False, description="Submit immediately instead of saving a draft")

    @field_validator("description")
    @classmethod
    def strip_text(cls, v: Optional[str]) -> Optional[str]:
        return _strip_or_none(v)

    @field_validator("currency")
    @classmethod
    def upper_currency(cls, v: Optional[str]) -> Optional[str]:
        return v.upper() if v else v


class ClaimUpdate(BaseModel):
    """Only while the claim is a draft."""
    claim_type: Optional[ClaimTypeEnum] = None
    claimed_amount: Optional[Decimal] = Field(None, gt=0, max_digits=12, decimal_places=2)
    currency: Optional[str] = Field(None, min_length=3, max_length=3)
    description: Optional[str] = Field(None, max_length=2000)

    @field_validator("currency")
    @classmethod
    def upper_currency(cls, v: Optional[str]) -> Optional[str]:
        return v.upper() if v else v


class ClaimDecisionRequest(BaseModel):
    decision: ClaimDecisionEnum
    approved_amount: Optional[Decimal] = Field(
        None, ge=0, max_digits=12, decimal_places=2, description="Required to approve; at most the claimed amount"
    )
    deduction_amount: Optional[Decimal] = Field(
        None, ge=0, max_digits=12, decimal_places=2,
        description="Claims against a transporter: amount to deduct from its payable (defaults to approved_amount)",
    )
    decision_note: Optional[str] = Field(None, max_length=2000)

    @model_validator(mode="after")
    def check(self):
        if self.decision == ClaimDecisionEnum.APPROVE and self.approved_amount is None:
            raise ValueError("approved_amount is required to approve a claim")
        if self.decision == ClaimDecisionEnum.REJECT and not (self.decision_note or "").strip():
            raise ValueError("decision_note is required to reject a claim")
        return self


class ClaimReviewRequest(BaseModel):
    note: Optional[str] = Field(None, max_length=2000)


class ClaimSettleRequest(BaseModel):
    settlement_reference: Optional[str] = Field(None, max_length=255)
    note: Optional[str] = Field(None, max_length=2000)


class ClaimResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    claim_number: str
    incident_id: int
    ship_id: int
    ship_item_id: Optional[int] = None
    claimant_organization_id: int
    against_party: ClaimAgainstPartyEnum
    against_organization_id: Optional[int] = None
    ship_insurance_id: Optional[int] = None
    claim_type: ClaimTypeEnum
    description: Optional[str] = None
    claimed_amount: Decimal
    currency: str
    approved_amount: Optional[Decimal] = None
    status: ClaimStatusEnum
    created_by_user_id: int
    submitted_at: Optional[datetime] = None
    submitted_by_user_id: Optional[int] = None
    review_started_at: Optional[datetime] = None
    decision_note: Optional[str] = None
    decided_by_user_id: Optional[int] = None
    decided_at: Optional[datetime] = None
    settled_at: Optional[datetime] = None
    settled_by_user_id: Optional[int] = None
    settlement_reference: Optional[str] = None
    payable_id: Optional[int] = None
    payable_hold_applied: bool = False
    deduction_amount: Optional[Decimal] = None
    deduction_applied_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class ClaimPaginatedResponse(PaginatedResponse):
    items: List[ClaimResponse]
