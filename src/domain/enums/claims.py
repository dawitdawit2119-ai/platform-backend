"""Enums for incidents, damage/loss claims and shipment templates."""
from __future__ import annotations

from enum import Enum


class IncidentTypeEnum(Enum):
    BREAKDOWN = "breakdown"
    ACCIDENT = "accident"
    THEFT = "theft"
    DAMAGE = "damage"
    DELAY = "delay"
    CUSTOMS = "customs"
    OTHER = "other"


class IncidentSeverityEnum(Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class IncidentStatusEnum(Enum):
    OPEN = "open"
    INVESTIGATING = "investigating"
    RESOLVED = "resolved"
    CLOSED = "closed"


class ClaimTypeEnum(Enum):
    CARGO_DAMAGE = "cargo_damage"
    CARGO_LOSS = "cargo_loss"
    DELAY = "delay"
    OTHER = "other"


class ClaimStatusEnum(Enum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    SETTLED = "settled"


class ClaimAgainstPartyEnum(Enum):
    TRANSPORTER = "transporter"   # against_organization_id = the ship item's transporter
    INSURER = "insurer"           # the ship's cargo insurance (ShipInsurance) pays
    PLATFORM = "platform"         # goodwill / platform liability


class ClaimDecisionEnum(Enum):
    APPROVE = "approve"
    REJECT = "reject"
