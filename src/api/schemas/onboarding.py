"""Schemas for self-registration, applicant onboarding, CS KYC review and team invitations."""
from __future__ import annotations

import re
from datetime import datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from src.api.schemas.generic import PaginatedResponse
from src.api.schemas.user import validate_password_strength
from src.domain.enums.document import DocumentStatusEnum, DocumentTypeEnum
from src.domain.enums.onboarding import OnboardingStatusEnum, RequiredDocumentStateEnum
from src.domain.enums.organization import OrganizationTypeEnum
from src.domain.regex.regex import E164_PHONE_REGEX

TIN_REGEX = re.compile(r"^\d{10}$")
# e.g. "AA/14/667/12345/2015", "BL-01-2345", "123456789"
TRADE_LICENCE_REGEX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9/\-. ]{2,63}$")


class SignupOrganizationType(Enum):
    """Only these organization types can self-register."""
    SHIPPER = "shipper"
    TRANSPORTER = "transporter"

    def to_org_type(self) -> OrganizationTypeEnum:
        return OrganizationTypeEnum(self.value)


def normalize_phone(value: str) -> str:
    """Accept Ethiopian local formats (09XXXXXXXX / 07XXXXXXXX / 2519XXXXXXXX) and return E.164."""
    v = re.sub(r"[\s\-()]", "", value or "")
    if re.fullmatch(r"0[79]\d{8}", v):
        v = "+251" + v[1:]
    elif re.fullmatch(r"251[79]\d{8}", v):
        v = "+" + v
    if not E164_PHONE_REGEX.match(v):
        raise ValueError("Invalid phone number. Use E.164 format like +2519XXXXXXXX (or 09XXXXXXXX)")
    return v


def _clean_name(value: str) -> str:
    v = " ".join((value or "").split())
    if not v:
        raise ValueError("must not be empty")
    return v


class CaptchaFields(BaseModel):
    # Required unless REQUIRE_CAPTCHA=false (checked in the endpoint via verify_captcha)
    captcha_id: Optional[str] = Field(default=None, max_length=250)
    captcha_solution: Optional[str] = Field(default=None, max_length=50)


# ---------------------------------------------------------------- public sign-up

class SignupRequest(CaptchaFields):
    company_name: str = Field(..., min_length=2, max_length=255)
    organization_type: SignupOrganizationType
    company_email: EmailStr
    company_phone: str = Field(..., min_length=7, max_length=20)
    tin: str = Field(..., description="Ethiopian taxpayer identification number (10 digits)")
    trade_licence_number: str = Field(..., min_length=3, max_length=64)

    contact_first_name: str = Field(..., min_length=1, max_length=100)
    contact_last_name: str = Field(..., min_length=1, max_length=100)
    contact_email: EmailStr = Field(..., description="Login email of the account owner")
    contact_phone: str = Field(..., min_length=7, max_length=20)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("company_name", "contact_first_name", "contact_last_name")
    @classmethod
    def _names(cls, v: str) -> str:
        return _clean_name(v)

    @field_validator("company_phone", "contact_phone")
    @classmethod
    def _phones(cls, v: str) -> str:
        return normalize_phone(v)

    @field_validator("company_email", "contact_email")
    @classmethod
    def _emails(cls, v: str) -> str:
        return str(v).strip().lower()

    @field_validator("tin")
    @classmethod
    def _tin(cls, v: str) -> str:
        v = re.sub(r"[\s\-]", "", v or "")
        if not TIN_REGEX.match(v):
            raise ValueError("TIN must be exactly 10 digits")
        return v

    @field_validator("trade_licence_number")
    @classmethod
    def _licence(cls, v: str) -> str:
        v = " ".join((v or "").split()).upper()
        if not TRADE_LICENCE_REGEX.match(v):
            raise ValueError("Invalid trade licence number (letters, digits, '/', '-', '.' only)")
        return v

    @field_validator("password")
    @classmethod
    def _password(cls, v: str) -> str:
        return validate_password_strength(v)


class ResendVerificationRequest(CaptchaFields):
    email: EmailStr

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return str(v).strip().lower()


class TokenRequest(BaseModel):
    token: str = Field(..., min_length=20, max_length=200)


class OnboardingMessageResponse(BaseModel):
    status: bool = True
    message: str


class VerifyEmailResponse(BaseModel):
    status: bool = True
    message: str
    onboarding_status: OnboardingStatusEnum


# ---------------------------------------------------------------- applicant

class RequiredDocumentState(BaseModel):
    document_type: DocumentTypeEnum
    state: RequiredDocumentStateEnum
    document_id: Optional[int] = None
    uploaded_at: Optional[datetime] = None
    expired_at: Optional[datetime] = None
    rejection_reason: Optional[str] = None


class OnboardingOrganizationInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    type: OrganizationTypeEnum
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None


class OnboardingMeResponse(BaseModel):
    organization: OnboardingOrganizationInfo
    status: OnboardingStatusEnum
    is_owner: bool
    tin: Optional[str] = None
    trade_licence_number: Optional[str] = None
    required_documents: List[RequiredDocumentState]
    can_submit: bool
    review_reason: Optional[str] = None       # reason of the last rejection / change request
    email_verified_at: Optional[datetime] = None
    submitted_at: Optional[datetime] = None
    approved_at: Optional[datetime] = None
    # How to upload: POST /organization/documents (multipart: document_type, file)
    upload_endpoint: str = "/api/v1/organization/documents"


# ---------------------------------------------------------------- CS review

class OnboardingQueueItem(BaseModel):
    organization_id: int
    organization_name: Optional[str] = None
    organization_type: OrganizationTypeEnum
    status: OnboardingStatusEnum
    tin: Optional[str] = None
    trade_licence_number: Optional[str] = None
    owner_email: Optional[str] = None
    owner_name: Optional[str] = None
    created_at: datetime
    email_verified_at: Optional[datetime] = None
    submitted_at: Optional[datetime] = None
    submission_count: int = 0
    waiting_since: datetime


class OnboardingQueueResponse(PaginatedResponse):
    items: List[OnboardingQueueItem]


class ApplicantUser(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    phone: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    username: str
    created_at: Optional[datetime] = None


class ReviewDocument(BaseModel):
    id: int
    document_type: DocumentTypeEnum
    status: DocumentStatusEnum
    rejection_reason: Optional[str] = None
    expired_at: Optional[datetime] = None
    file_ext: Optional[str] = None
    presigned_url: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class DuplicateMatch(BaseModel):
    field: str                     # tin | trade_licence_number | email | phone
    value: str
    organization_id: int
    organization_name: Optional[str] = None
    organization_type: Optional[OrganizationTypeEnum] = None
    onboarding_status: Optional[OnboardingStatusEnum] = None   # None = CS-created organization
    matched_on: str                # organization | user


class OnboardingDetailResponse(BaseModel):
    organization: OnboardingOrganizationInfo
    status: OnboardingStatusEnum
    tin: Optional[str] = None
    trade_licence_number: Optional[str] = None
    signup_ip: Optional[str] = None
    owner: Optional[ApplicantUser] = None
    users: List[ApplicantUser] = []
    required_documents: List[RequiredDocumentState]
    documents: List[ReviewDocument]
    all_required_approved: bool
    duplicates: List[DuplicateMatch]
    review_reason: Optional[str] = None
    created_at: datetime
    email_verified_at: Optional[datetime] = None
    submitted_at: Optional[datetime] = None
    submission_count: int = 0
    reviewed_at: Optional[datetime] = None
    reviewed_by_user_id: Optional[int] = None
    approved_at: Optional[datetime] = None
    approved_by_user_id: Optional[int] = None


class ReviewReasonRequest(BaseModel):
    reason: str = Field(..., min_length=5, max_length=1000)

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 5:
            raise ValueError("reason must be at least 5 characters")
        return v


class DocumentRejection(BaseModel):
    document_id: int = Field(..., gt=0)
    reason: str = Field(..., min_length=3, max_length=500)


class RequestChangesRequest(ReviewReasonRequest):
    # Optional: documents to mark in_active with a rejection reason (the applicant uploads new ones)
    document_rejections: List[DocumentRejection] = Field(default_factory=list, max_length=20)


class OnboardingReviewResult(BaseModel):
    organization_id: int
    status: OnboardingStatusEnum
    reviewed_at: Optional[datetime] = None
    approved_at: Optional[datetime] = None


# ---------------------------------------------------------------- team

class TeamInviteRequest(BaseModel):
    email: EmailStr
    first_name: Optional[str] = Field(default=None, max_length=100)
    last_name: Optional[str] = Field(default=None, max_length=100)

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return str(v).strip().lower()


class TeamInvitationRead(BaseModel):
    id: int
    email: str
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    invited_by_user_id: Optional[int] = None
    created_at: datetime
    expires_at: datetime


class TeamInvitationPreview(BaseModel):
    organization_name: Optional[str] = None
    organization_type: OrganizationTypeEnum
    email: str
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    expires_at: datetime


class AcceptInviteRequest(BaseModel):
    token: str = Field(..., min_length=20, max_length=200)
    first_name: str = Field(..., min_length=1, max_length=100)
    last_name: str = Field(..., min_length=1, max_length=100)
    phone: Optional[str] = Field(default=None, min_length=7, max_length=20)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("first_name", "last_name")
    @classmethod
    def _names(cls, v: str) -> str:
        return _clean_name(v)

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: Optional[str]) -> Optional[str]:
        return normalize_phone(v) if v else None

    @field_validator("password")
    @classmethod
    def _password(cls, v: str) -> str:
        return validate_password_strength(v)
