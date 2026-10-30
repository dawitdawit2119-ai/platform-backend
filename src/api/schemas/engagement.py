from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from src.api.schemas.generic import PaginatedResponse
from src.domain.enums.engagement import (
    NotificationChannelEnum,
    NotificationLanguageEnum,
    NotificationStatusEnum,
    RaterRoleEnum,
    TelegramUploadStatusEnum,
)
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum
from src.notifications.contact import mask_phone, normalize_phone


def _validate_phone(v):
    if v is None or v == "":
        return v
    n = normalize_phone(v)
    if not n:
        raise ValueError("invalid phone number")
    return n


# ---------------------------------------------------------------- preferences
class ContactPreferenceResponse(BaseModel):
    owner_type: str                       # user / driver / organization
    owner_id: int
    phone: Optional[str] = None           # effective phone (preference or account phone)
    # False while a phone entered here awaits OTP confirmation (SMS still goes to the account phone)
    phone_verified: bool = True
    language: NotificationLanguageEnum
    sms_enabled: bool
    telegram_enabled: bool
    email_enabled: bool
    telegram_linked: bool
    quiet_hours_start: Optional[int] = None
    quiet_hours_end: Optional[int] = None


class ContactPreferenceUpdate(BaseModel):
    phone: Optional[str] = Field(default=None, description="E.164 or Ethiopian local format; empty string clears")
    language: Optional[NotificationLanguageEnum] = None
    sms_enabled: Optional[bool] = None
    telegram_enabled: Optional[bool] = None
    email_enabled: Optional[bool] = None
    quiet_hours_start: Optional[int] = Field(default=None, ge=0, le=23)
    quiet_hours_end: Optional[int] = Field(default=None, ge=0, le=23)
    clear_quiet_hours: bool = False

    @field_validator("phone")
    @classmethod
    def _phone(cls, v):
        return _validate_phone(v)


class DriverContactPreferenceUpdate(BaseModel):
    """What a transporter may set for its drivers."""
    phone: Optional[str] = None
    language: Optional[NotificationLanguageEnum] = None
    sms_enabled: Optional[bool] = None
    telegram_enabled: Optional[bool] = None

    @field_validator("phone")
    @classmethod
    def _phone(cls, v):
        return _validate_phone(v)


class PhoneVerificationRequestResponse(BaseModel):
    phone_masked: str
    expires_at: datetime
    resend_after_seconds: int


class PhoneVerificationConfirm(BaseModel):
    code: str = Field(..., min_length=4, max_length=12, description="The 6-digit code received by SMS")


class TelegramLinkCodeRequest(BaseModel):
    driver_id: Optional[int] = Field(default=None, description="Transporter only: link one of your drivers")


class TelegramLinkCodeResponse(BaseModel):
    code: str
    deep_link: Optional[str] = None
    expires_at: datetime


# ---------------------------------------------------------------- telegram uploads
class TelegramUploadResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organization_id: int
    ship_id: int
    ship_item_id: int
    file_kind: str
    mime_type: Optional[str] = None
    caption: Optional[str] = None
    from_user_id: Optional[int] = None
    from_driver_id: Optional[int] = None
    status: TelegramUploadStatusEnum
    reviewed_by_user_id: Optional[int] = None
    reviewed_at: Optional[datetime] = None
    review_note: Optional[str] = None
    document_type: Optional[ShipItemDocumentTypeEnum] = None
    container_id: Optional[int] = None
    ship_item_document_id: Optional[int] = None   # set once the confirmed file became a document
    created_at: datetime


class TelegramUploadPaginatedResponse(PaginatedResponse):
    items: List[TelegramUploadResponse]


class TelegramUploadReview(BaseModel):
    status: TelegramUploadStatusEnum
    note: Optional[str] = Field(default=None, max_length=500)
    # Confirm only: what the file becomes (default: caption kind, else proof of delivery) and its container
    document_type: Optional[ShipItemDocumentTypeEnum] = None
    container_id: Optional[int] = None

    @field_validator("status")
    @classmethod
    def _not_pending(cls, v):
        if v == TelegramUploadStatusEnum.PENDING:
            raise ValueError("status must be confirmed or rejected")
        return v


# ---------------------------------------------------------------- notification log (CS)
class NotificationLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event: str
    channel: NotificationChannelEnum
    recipient_type: str
    recipient_id: Optional[int] = None
    recipient_masked: Optional[str] = None
    language: Optional[str] = None
    status: NotificationStatusEnum
    provider: Optional[str] = None
    provider_message_id: Optional[str] = None
    error: Optional[str] = None
    attempt_count: int
    created_at: datetime
    sent_at: Optional[datetime] = None


class NotificationLogPaginatedResponse(PaginatedResponse):
    items: List[NotificationLogResponse]


# ---------------------------------------------------------------- tracking share
class ShareTrackingRequest(BaseModel):
    phones: List[str] = Field(default_factory=list, description="Extra phone numbers (customer, clearing agent)")
    include_my_organization: Optional[bool] = Field(
        default=None, description="Also send to my organization; default: only when no phones are given"
    )

    @field_validator("phones")
    @classmethod
    def _phones(cls, v):
        out = []
        for p in v:
            n = normalize_phone(p)
            if not n:
                raise ValueError(f"invalid phone number: {mask_phone(p)}")
            out.append(n)
        return list(dict.fromkeys(out))


class ShareTrackingResponse(BaseModel):
    ship_id: int
    tracking_url: str
    recipients: int
    remaining_today: int


# ---------------------------------------------------------------- ratings
class RatingCreate(BaseModel):
    ship_item_id: int
    stars: int = Field(..., ge=1, le=5)
    tags: List[str] = Field(default_factory=list, max_length=10)
    comment: Optional[str] = Field(default=None, max_length=1000)

    @field_validator("tags")
    @classmethod
    def _tags(cls, v):
        from src.services.ratings import ALLOWED_TAGS

        cleaned = list(dict.fromkeys(t.strip().lower() for t in v if t and t.strip()))
        bad = [t for t in cleaned if t not in ALLOWED_TAGS]
        if bad:
            raise ValueError(f"unknown tags: {bad}; allowed: {sorted(ALLOWED_TAGS)}")
        return cleaned


class RatingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ship_id: int
    ship_item_id: int
    rater_organization_id: int
    ratee_organization_id: int
    rater_role: RaterRoleEnum
    stars: int
    tags: List[str] = Field(default_factory=list)
    comment: Optional[str] = None
    created_at: datetime


class RatingPaginatedResponse(PaginatedResponse):
    items: List[RatingResponse]


class PendingRatingItem(BaseModel):
    ship_id: int
    ship_item_id: int
    tracking_number: str
    ratee_organization_id: int
    ratee_name: Optional[str] = None


class VerificationResponse(BaseModel):
    verified: bool
    organization_type: Optional[str] = None
    required: List[str] = Field(default_factory=list)
    missing: List[str] = Field(default_factory=list)
    expires_at: Optional[datetime] = None


class OrganizationRatingSummary(BaseModel):
    organization_id: int
    name: Optional[str] = None
    organization_type: Optional[str] = None
    average: Optional[float] = None
    count: int
    star_counts: Dict[str, int]
    tag_counts: Dict[str, int]
    verification: VerificationResponse
