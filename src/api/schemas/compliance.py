"""Schemas for clearing agents, customs, detention & demurrage and the compliance calendar."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.api.schemas.generic import PaginatedResponse
from src.domain.enums.compliance import (
    ComplianceEntityTypeEnum,
    ComplianceItemSourceEnum,
    ComplianceItemTypeEnum,
    CustomsDocumentTypeEnum,
    CustomsOfficeEnum,
    CustomsStatusEnum,
)


# ============================================================== clearing agent

class ClearingAgentAssignRequest(BaseModel):
    clearing_agent_organization_id: int


class ClearingAgentOrganizationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None


class ClearingAgentOrganizationPaginatedResponse(PaginatedResponse):
    items: List[ClearingAgentOrganizationResponse]


class ShipClearingAgentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    ship_id: int
    clearing_agent_id: int
    clearing_agent: Optional[ClearingAgentOrganizationResponse] = None
    assigned_by: Optional[int] = None
    active: bool
    created_at: datetime
    unassigned_at: Optional[datetime] = None


class ClearingAgentShipResponse(BaseModel):
    """A ship as seen by its assigned clearing agent (no prices)."""
    ship_id: int
    tracking_number: str
    shipper_id: int
    shipper_name: Optional[str] = None
    origin: str
    destination: str
    status: str
    pickup_date: Optional[datetime] = None
    delivery_date: Optional[datetime] = None
    container_count: int = 0
    assigned_at: datetime
    customs_status: Optional[CustomsStatusEnum] = None


class ClearingAgentShipPaginatedResponse(PaginatedResponse):
    items: List[ClearingAgentShipResponse]


# ============================================================== customs

class CustomsDeclarationCreateRequest(BaseModel):
    customs_office: CustomsOfficeEnum
    declaration_number: Optional[str] = Field(default=None, max_length=100)
    status: CustomsStatusEnum = CustomsStatusEnum.NOT_STARTED
    duty_amount: Optional[Decimal] = Field(default=None, ge=0)
    duty_currency: str = Field(default="ETB", min_length=3, max_length=3)
    note: Optional[str] = Field(default=None, max_length=4000)


class CustomsDeclarationUpdateRequest(BaseModel):
    """Details only. Use the /status endpoint to change status."""
    customs_office: Optional[CustomsOfficeEnum] = None
    declaration_number: Optional[str] = Field(default=None, max_length=100)
    duty_amount: Optional[Decimal] = Field(default=None, ge=0)
    duty_currency: Optional[str] = Field(default=None, min_length=3, max_length=3)


class CustomsStatusUpdateRequest(BaseModel):
    status: CustomsStatusEnum
    note: Optional[str] = Field(default=None, max_length=4000)
    occurred_at: Optional[datetime] = Field(default=None, description="When it happened at customs; defaults to now")
    duty_amount: Optional[Decimal] = Field(default=None, ge=0)
    declaration_number: Optional[str] = Field(default=None, max_length=100)


class CustomsNoteRequest(BaseModel):
    note: str = Field(..., min_length=1, max_length=4000)


class CustomsStatusEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    from_status: Optional[CustomsStatusEnum] = None
    to_status: Optional[CustomsStatusEnum] = None
    note: Optional[str] = None
    actor_user_id: Optional[int] = None
    actor_organization_id: Optional[int] = None
    occurred_at: datetime


class CustomsDocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    declaration_id: int
    ship_id: int
    document_type: CustomsDocumentTypeEnum
    file_ext: str
    original_filename: Optional[str] = None
    uploaded_by: Optional[int] = None
    created_at: datetime
    presigned_url: Optional[str] = None


class CustomsDeclarationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    ship_id: int
    clearing_agent_id: Optional[int] = None
    declaration_number: Optional[str] = None
    customs_office: CustomsOfficeEnum
    status: CustomsStatusEnum
    duty_amount: Optional[Decimal] = None
    duty_currency: str
    status_changed_at: Optional[datetime] = None
    released_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    events: List[CustomsStatusEventResponse] = Field(default_factory=list)
    documents: List[CustomsDocumentResponse] = Field(default_factory=list)


class CustomsDeclarationListResponse(BaseModel):
    status: bool = True
    message: Optional[str] = None
    items: List[CustomsDeclarationResponse]


# ============================================================== detention & demurrage

class RateTier(BaseModel):
    """Day 1 = first chargeable day after free time. to_day None = open ended."""
    from_day: int = Field(..., ge=1)
    to_day: Optional[int] = Field(default=None, ge=1)
    daily_rate: Decimal = Field(..., ge=0)

    @model_validator(mode="after")
    def _check_range(self):
        if self.to_day is not None and self.to_day < self.from_day:
            raise ValueError("to_day must be >= from_day")
        return self


def _validate_tiers(tiers: Optional[List[RateTier]]) -> Optional[List[RateTier]]:
    if tiers is None:
        return tiers
    tiers = sorted(tiers, key=lambda t: t.from_day)
    expected = 1
    for i, t in enumerate(tiers):
        if t.from_day != expected:
            raise ValueError("rate tiers must start at day 1 and be contiguous (no gaps or overlaps)")
        if t.to_day is None and i != len(tiers) - 1:
            raise ValueError("only the last rate tier may be open ended")
        expected = (t.to_day or 0) + 1
    return tiers


class FreeTimeFields(BaseModel):
    shipping_line: Optional[str] = Field(default=None, max_length=100)
    discharge_date: Optional[datetime] = Field(default=None, description="Vessel discharge / arrival at Djibouti")
    port_free_days: Optional[int] = Field(default=None, ge=0, le=365)
    detention_free_days: Optional[int] = Field(default=None, ge=0, le=365)
    port_rate_tiers: Optional[List[RateTier]] = None
    detention_rate_tiers: Optional[List[RateTier]] = None
    currency: Optional[str] = Field(default=None, min_length=3, max_length=3)
    gate_out_at: Optional[datetime] = None
    empty_returned_at: Optional[datetime] = None

    @field_validator("port_rate_tiers", "detention_rate_tiers")
    @classmethod
    def _check_tiers(cls, v):
        return _validate_tiers(v)

    @field_validator("currency")
    @classmethod
    def _upper_currency(cls, v):
        return v.upper() if v else v


class ContainerFreeTimeUpsert(FreeTimeFields):
    container_id: int


class ShipFreeTimeBulkRequest(BaseModel):
    """`defaults` is applied to every container of the ship, then `items` override per container."""
    defaults: Optional[FreeTimeFields] = None
    items: List[ContainerFreeTimeUpsert] = Field(default_factory=list)

    @model_validator(mode="after")
    def _not_empty(self):
        if self.defaults is None and not self.items:
            raise ValueError("Provide defaults and/or items")
        return self


class ContainerFreeTimeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    container_id: int
    ship_id: Optional[int] = None
    shipping_line: Optional[str] = None
    discharge_date: datetime
    port_free_days: int
    detention_free_days: int
    port_rate_tiers: list
    detention_rate_tiers: list
    currency: str
    gate_out_at: Optional[datetime] = None
    empty_returned_at: Optional[datetime] = None
    updated_at: datetime


class ChargeClock(BaseModel):
    """One clock (port demurrage or detention)."""
    started_at: Optional[datetime] = None
    stopped_at: Optional[datetime] = None
    running: bool
    free_days: int
    days_used: int
    free_days_left: int
    last_free_day: Optional[date] = None
    chargeable_days: int
    charges_to_date: Decimal
    projected_chargeable_days: int
    projected_charges: Decimal


class ContainerDemurrageStatus(BaseModel):
    container_id: int
    container_number: str
    is_returning: bool
    ship_id: Optional[int] = None
    tracking_number: Optional[str] = None
    shipping_line: Optional[str] = None
    currency: str
    port: ChargeClock
    detention: Optional[ChargeClock] = None
    active_clock: Optional[str] = Field(default=None, description="port | detention | None when all clocks stopped")
    free_days_left: Optional[int] = Field(default=None, description="Free days left on the active clock")
    total_charges_to_date: Decimal
    total_projected_charges: Decimal
    projection_date: date
    state: str = Field(..., description="ok | warning | accruing | closed")


class ContainerMissingFreeTime(BaseModel):
    container_id: int
    container_number: Optional[str] = None
    ship_id: int
    tracking_number: Optional[str] = None


class DemurrageDashboardResponse(BaseModel):
    status: bool = True
    message: Optional[str] = None
    as_of: date
    projection_date: date
    items: List[ContainerDemurrageStatus]
    containers_missing_free_time: List[int] = Field(default_factory=list)
    # Same containers as containers_missing_free_time, as objects (additive)
    containers_missing_free_time_details: List[ContainerMissingFreeTime] = Field(default_factory=list)
    totals_to_date: dict = Field(default_factory=dict, description="currency -> amount")
    totals_projected: dict = Field(default_factory=dict, description="currency -> amount")


# ============================================================== compliance calendar

class ComplianceItemCreateRequest(BaseModel):
    entity_type: ComplianceEntityTypeEnum
    entity_id: Optional[int] = Field(default=None, description="Truck / driver / GPS device id; ignored for organization")
    item_type: ComplianceItemTypeEnum
    expires_at: datetime
    title: Optional[str] = Field(default=None, max_length=255)
    reference_number: Optional[str] = Field(default=None, max_length=100)
    document_id: Optional[int] = None
    notes: Optional[str] = Field(default=None, max_length=4000)


class ComplianceItemUpdateRequest(BaseModel):
    item_type: Optional[ComplianceItemTypeEnum] = None
    expires_at: Optional[datetime] = None
    title: Optional[str] = Field(default=None, max_length=255)
    reference_number: Optional[str] = Field(default=None, max_length=100)
    document_id: Optional[int] = None
    notes: Optional[str] = Field(default=None, max_length=4000)


class ComplianceItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    entity_type: ComplianceEntityTypeEnum
    entity_id: int
    entity_label: Optional[str] = None
    organization_id: int
    item_type: ComplianceItemTypeEnum
    title: Optional[str] = None
    reference_number: Optional[str] = None
    expires_at: datetime
    days_left: Optional[int] = None
    document_id: Optional[int] = None
    source: ComplianceItemSourceEnum
    notes: Optional[str] = None
    last_reminded_at: dict = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class ComplianceItemPaginatedResponse(PaginatedResponse):
    items: List[ComplianceItemResponse]


class ComplianceCalendarResponse(BaseModel):
    status: bool = True
    message: Optional[str] = None
    as_of: date
    window_days: int
    overdue: List[ComplianceItemResponse]
    upcoming: List[ComplianceItemResponse]


class ComplianceIssue(BaseModel):
    item_id: Optional[int] = None
    item_type: str
    entity_type: str
    entity_id: int
    reason: str  # expired | missing
    expires_at: Optional[datetime] = None


class ComplianceCheckResult(BaseModel):
    compliant: bool
    issues: List[ComplianceIssue] = Field(default_factory=list)
