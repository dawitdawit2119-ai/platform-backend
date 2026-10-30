"""
Notification preferences, Telegram linking and Telegram POD review.

Suggested mount: api_router.include_router(notifications.router, prefix="/notifications", tags=["Notifications"])
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Optional

import httpx
from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.api.schemas.engagement import (
    ContactPreferenceResponse,
    ContactPreferenceUpdate,
    DriverContactPreferenceUpdate,
    NotificationLogPaginatedResponse,
    NotificationLogResponse,
    PhoneVerificationConfirm,
    PhoneVerificationRequestResponse,
    TelegramLinkCodeRequest,
    TelegramLinkCodeResponse,
    TelegramUploadPaginatedResponse,
    TelegramUploadResponse,
    TelegramUploadReview,
)
from src.api.schemas.generic import GenericCUDResponse
from src.core.db.session import get_db
from src.core.exceptions import CustomHTTPException
from src.core.security.dependencies import admin_or_cs, get_current_user, shipper_or_transporter, transporter_only
from src.core.settings.notification_settings import notification_settings as cfg
from src.domain.enums.engagement import (
    NotificationChannelEnum,
    NotificationLanguageEnum,
    NotificationStatusEnum,
    TelegramUploadStatusEnum,
)
from src.domain.enums.user import UserTypeEnum
from src.models.engagement import ContactPreference, NotificationLog, TelegramUpload
from src.models.models import Driver, Organization, User
from src.notifications.contact import mask_phone, normalize_phone
from src.notifications.templates import normalize_language

router = APIRouter()

CS_ROLES = {UserTypeEnum.CUSTOMER_SUPPORT.value, UserTypeEnum.ADMIN.value}


# ---------------------------------------------------------------- helpers
def _uid(user: dict) -> int:
    return int(user.get("sub"))


def _bind(db: Session, user: dict) -> None:
    """Attribute audit log entries to the caller (same as BaseRepository does)."""
    db.info["current_user_id"] = _uid(user)
    db.info["organization_id"] = user.get("organization_id")


def _pages(total: int, per_page: int) -> int:
    return max(1, math.ceil(total / per_page)) if per_page else 1


def _default_language() -> NotificationLanguageEnum:
    return NotificationLanguageEnum(normalize_language(cfg.notification_default_language))


def _find_pref(db: Session, column, value) -> Optional[ContactPreference]:
    return db.scalars(select(ContactPreference).where(column == value)).first()


def _get_or_create(db: Session, *, user_id=None, driver_id=None, organization_id=None) -> ContactPreference:
    if user_id is not None:
        pref = _find_pref(db, ContactPreference.user_id, user_id)
    elif driver_id is not None:
        pref = _find_pref(db, ContactPreference.driver_id, driver_id)
    else:
        pref = _find_pref(db, ContactPreference.organization_id, organization_id)
    if pref is None:
        pref = ContactPreference(
            user_id=user_id, driver_id=driver_id, organization_id=organization_id,
            language=_default_language(), sms_enabled=True, telegram_enabled=True,
            email_enabled=driver_id is None,
        )
        db.add(pref)
    pref.deleted = False
    return pref


def _to_response(owner_type: str, owner_id: int, pref: Optional[ContactPreference],
                 fallback_phone: Optional[str], email_default: bool = True) -> ContactPreferenceResponse:
    return ContactPreferenceResponse(
        owner_type=owner_type,
        owner_id=owner_id,
        phone=(pref.phone if pref and pref.phone else normalize_phone(fallback_phone) or fallback_phone),
        phone_verified=bool(pref.phone_verified) if pref and pref.phone else True,
        language=pref.language if pref and pref.language else _default_language(),
        sms_enabled=pref.sms_enabled if pref else True,
        telegram_enabled=pref.telegram_enabled if pref else True,
        email_enabled=pref.email_enabled if pref else email_default,
        telegram_linked=bool(pref and pref.telegram_chat_id),
        quiet_hours_start=pref.quiet_hours_start if pref else None,
        quiet_hours_end=pref.quiet_hours_end if pref else None,
    )


def _apply_update(pref: ContactPreference, payload, user_id: int, account_phone: Optional[str] = None) -> bool:
    """Apply the update. Returns True when the phone changed and must be verified by OTP."""
    from src.notifications.phone_verification import mark_phone_changed

    data = payload.model_dump(exclude_unset=True)
    needs_otp = False
    if "phone" in data:
        new_phone = data["phone"] or None
        if new_phone != pref.phone or pref.phone_verified is None:
            pref.phone = new_phone
            needs_otp = mark_phone_changed(pref, new_phone, account_phone)
    for key in ("language", "sms_enabled", "telegram_enabled", "email_enabled"):
        if data.get(key) is not None:
            setattr(pref, key, data[key])
    if data.get("clear_quiet_hours"):
        pref.quiet_hours_start = pref.quiet_hours_end = None
    else:
        if "quiet_hours_start" in data:
            pref.quiet_hours_start = data["quiet_hours_start"]
        if "quiet_hours_end" in data:
            pref.quiet_hours_end = data["quiet_hours_end"]
    if (pref.quiet_hours_start is None) != (pref.quiet_hours_end is None):
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST,
                                  "Set both quiet_hours_start and quiet_hours_end, or neither.",
                                  code="QUIET_HOURS_INCOMPLETE")
    pref.updated_by_user_id = user_id
    return needs_otp


async def _send_otp_after_update(db: Session, pref: ContactPreference, user_id: int) -> str:
    """Auto-send the code after a phone change. Never fails the update; returns a message suffix."""
    from src.notifications.phone_verification import request_verification

    try:
        await request_verification(db, pref, user_id)
        return " A verification code was sent to the new phone number."
    except CustomHTTPException:
        db.rollback()
        return " Request a verification code to start using the new phone number for SMS."


async def _request_phone_code(db: Session, pref: Optional[ContactPreference], user_id: int):
    from src.notifications.phone_verification import request_verification

    if pref is None or not pref.phone:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "No phone number to verify", code="PHONE_NOT_SET")
    expires_at = await request_verification(db, pref, user_id)
    db.refresh(pref)
    return GenericCUDResponse(status=True, success_message="Verification code sent",
                              result=PhoneVerificationRequestResponse(
                                  phone_masked=mask_phone(normalize_phone(pref.phone)),
                                  expires_at=expires_at,
                                  resend_after_seconds=cfg.phone_otp_resend_cooldown_seconds,
                              ))


def _confirm_phone_code(db: Session, pref: Optional[ContactPreference], code: str) -> None:
    from src.notifications.phone_verification import confirm_verification

    if pref is None or not pref.phone:
        raise CustomHTTPException(status.HTTP_400_BAD_REQUEST, "No phone number to verify", code="PHONE_NOT_SET")
    confirm_verification(db, pref, code)
    db.refresh(pref)


def _current_user_row(db: Session, user: dict) -> User:
    row = db.get(User, _uid(user))
    if row is None or row.deleted:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "User not found", code="USER_NOT_FOUND")
    return row


def _own_driver(db: Session, user: dict, driver_id: int) -> Driver:
    """Driver must belong to the caller's organization (explicit tenant check)."""
    org_id = user.get("organization_id")
    driver = db.get(Driver, driver_id)
    if driver is None or driver.deleted or org_id is None or driver.organization_id != org_id:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Driver not found", code="DRIVER_NOT_FOUND")
    return driver


# ---------------------------------------------------------------- my preferences
@router.get("/preferences/me", response_model=GenericCUDResponse[ContactPreferenceResponse])
def get_my_preferences(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    me = _current_user_row(db, user)
    pref = _find_pref(db, ContactPreference.user_id, me.id)
    return GenericCUDResponse(status=True, success_message="Preferences fetched",
                              result=_to_response("user", me.id, pref, me.phone))


@router.put("/preferences/me", response_model=GenericCUDResponse[ContactPreferenceResponse])
async def update_my_preferences(payload: ContactPreferenceUpdate, user: dict = Depends(get_current_user),
                                db: Session = Depends(get_db)):
    _bind(db, user)
    me = _current_user_row(db, user)
    pref = _get_or_create(db, user_id=me.id)
    needs_otp = _apply_update(pref, payload, me.id, account_phone=me.phone)
    db.commit()
    db.refresh(pref)
    note = await _send_otp_after_update(db, pref, me.id) if needs_otp else ""
    db.refresh(pref)
    return GenericCUDResponse(status=True, success_message="Preferences updated" + note,
                              result=_to_response("user", me.id, pref, me.phone))


@router.post("/preferences/me/phone/verification",
             response_model=GenericCUDResponse[PhoneVerificationRequestResponse])
async def request_my_phone_code(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """(Re)send the OTP for the phone in my preferences. Rate limited."""
    _bind(db, user)
    me = _current_user_row(db, user)
    return await _request_phone_code(db, _find_pref(db, ContactPreference.user_id, me.id), me.id)


@router.post("/preferences/me/phone/verification/confirm",
             response_model=GenericCUDResponse[ContactPreferenceResponse])
def confirm_my_phone_code(payload: PhoneVerificationConfirm, user: dict = Depends(get_current_user),
                          db: Session = Depends(get_db)):
    _bind(db, user)
    me = _current_user_row(db, user)
    pref = _find_pref(db, ContactPreference.user_id, me.id)
    _confirm_phone_code(db, pref, payload.code)
    return GenericCUDResponse(status=True, success_message="Phone number verified",
                              result=_to_response("user", me.id, pref, me.phone))


@router.delete("/preferences/me/telegram", response_model=GenericCUDResponse[ContactPreferenceResponse])
def unlink_my_telegram(user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    _bind(db, user)
    me = _current_user_row(db, user)
    pref = _find_pref(db, ContactPreference.user_id, me.id)
    if pref is not None and pref.telegram_chat_id:
        pref.telegram_chat_id = None
        pref.updated_by_user_id = me.id
        db.commit()
        db.refresh(pref)
    return GenericCUDResponse(status=True, success_message="Telegram unlinked",
                              result=_to_response("user", me.id, pref, me.phone))


# ---------------------------------------------------------------- organization contact
@router.get("/preferences/organization", response_model=GenericCUDResponse[ContactPreferenceResponse])
def get_organization_preferences(user: dict = Depends(shipper_or_transporter), db: Session = Depends(get_db)):
    org = _own_org(db, user)
    pref = _find_pref(db, ContactPreference.organization_id, org.id)
    return GenericCUDResponse(status=True, success_message="Organization preferences fetched",
                              result=_to_response("organization", org.id, pref, org.phone))


@router.put("/preferences/organization", response_model=GenericCUDResponse[ContactPreferenceResponse])
async def update_organization_preferences(payload: ContactPreferenceUpdate,
                                          user: dict = Depends(shipper_or_transporter),
                                          db: Session = Depends(get_db)):
    _bind(db, user)
    org = _own_org(db, user)
    pref = _get_or_create(db, organization_id=org.id)
    needs_otp = _apply_update(pref, payload, _uid(user), account_phone=org.phone)
    db.commit()
    db.refresh(pref)
    note = await _send_otp_after_update(db, pref, _uid(user)) if needs_otp else ""
    db.refresh(pref)
    return GenericCUDResponse(status=True, success_message="Organization preferences updated" + note,
                              result=_to_response("organization", org.id, pref, org.phone))


@router.post("/preferences/organization/phone/verification",
             response_model=GenericCUDResponse[PhoneVerificationRequestResponse])
async def request_organization_phone_code(user: dict = Depends(shipper_or_transporter),
                                          db: Session = Depends(get_db)):
    _bind(db, user)
    org = _own_org(db, user)
    return await _request_phone_code(db, _find_pref(db, ContactPreference.organization_id, org.id), _uid(user))


@router.post("/preferences/organization/phone/verification/confirm",
             response_model=GenericCUDResponse[ContactPreferenceResponse])
def confirm_organization_phone_code(payload: PhoneVerificationConfirm,
                                    user: dict = Depends(shipper_or_transporter),
                                    db: Session = Depends(get_db)):
    _bind(db, user)
    org = _own_org(db, user)
    pref = _find_pref(db, ContactPreference.organization_id, org.id)
    _confirm_phone_code(db, pref, payload.code)
    return GenericCUDResponse(status=True, success_message="Phone number verified",
                              result=_to_response("organization", org.id, pref, org.phone))


def _own_org(db: Session, user: dict) -> Organization:
    org_id = user.get("organization_id")
    org = db.get(Organization, org_id) if org_id is not None else None
    if org is None or org.deleted:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Organization not found", code="ORGANIZATION_NOT_FOUND")
    return org


# ---------------------------------------------------------------- driver preferences (transporter)
@router.get("/preferences/drivers/{driver_id}", response_model=GenericCUDResponse[ContactPreferenceResponse])
def get_driver_preferences(driver_id: int, user: dict = Depends(transporter_only), db: Session = Depends(get_db)):
    driver = _own_driver(db, user, driver_id)
    pref = _find_pref(db, ContactPreference.driver_id, driver.id)
    return GenericCUDResponse(status=True, success_message="Driver preferences fetched",
                              result=_to_response("driver", driver.id, pref, driver.phone_number, email_default=False))


@router.put("/preferences/drivers/{driver_id}", response_model=GenericCUDResponse[ContactPreferenceResponse])
async def update_driver_preferences(driver_id: int, payload: DriverContactPreferenceUpdate,
                                    user: dict = Depends(transporter_only), db: Session = Depends(get_db)):
    _bind(db, user)
    driver = _own_driver(db, user, driver_id)
    pref = _get_or_create(db, driver_id=driver.id)
    needs_otp = _apply_update(pref, payload, _uid(user), account_phone=driver.phone_number)
    db.commit()
    db.refresh(pref)
    note = await _send_otp_after_update(db, pref, _uid(user)) if needs_otp else ""
    db.refresh(pref)
    return GenericCUDResponse(status=True, success_message="Driver preferences updated" + note,
                              result=_to_response("driver", driver.id, pref, driver.phone_number, email_default=False))


@router.post("/preferences/drivers/{driver_id}/phone/verification",
             response_model=GenericCUDResponse[PhoneVerificationRequestResponse])
async def request_driver_phone_code(driver_id: int, user: dict = Depends(transporter_only),
                                    db: Session = Depends(get_db)):
    """Send the OTP to the driver's new phone; the transporter enters the code the driver reads out."""
    _bind(db, user)
    driver = _own_driver(db, user, driver_id)
    return await _request_phone_code(db, _find_pref(db, ContactPreference.driver_id, driver.id), _uid(user))


@router.post("/preferences/drivers/{driver_id}/phone/verification/confirm",
             response_model=GenericCUDResponse[ContactPreferenceResponse])
def confirm_driver_phone_code(driver_id: int, payload: PhoneVerificationConfirm,
                              user: dict = Depends(transporter_only), db: Session = Depends(get_db)):
    _bind(db, user)
    driver = _own_driver(db, user, driver_id)
    pref = _find_pref(db, ContactPreference.driver_id, driver.id)
    _confirm_phone_code(db, pref, payload.code)
    return GenericCUDResponse(status=True, success_message="Phone number verified",
                              result=_to_response("driver", driver.id, pref, driver.phone_number, email_default=False))


# ---------------------------------------------------------------- telegram link code
@router.post("/telegram/link-code", response_model=GenericCUDResponse[TelegramLinkCodeResponse],
             status_code=status.HTTP_201_CREATED)
def create_telegram_link_code(payload: Optional[TelegramLinkCodeRequest] = None,
                              user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    from src.notifications.telegram_bot import create_link_code

    _bind(db, user)
    me = _current_user_row(db, user)
    driver_id = payload.driver_id if payload else None
    if driver_id is not None:
        if user.get("role") != UserTypeEnum.TRANSPORTER.value:
            raise CustomHTTPException(status.HTTP_403_FORBIDDEN, "Only transporters can link drivers.",
                                      code="FORBIDDEN_DRIVER_LINK")
        _own_driver(db, user, driver_id)
        code, expires_at = create_link_code(db, me.id, driver_id=driver_id)
    else:
        code, expires_at = create_link_code(db, me.id, user_id=me.id)
    return GenericCUDResponse(
        status=True, success_message="Link code created",
        result=TelegramLinkCodeResponse(code=code, deep_link=cfg.telegram_deep_link(code), expires_at=expires_at),
    )


# ---------------------------------------------------------------- telegram POD uploads
def _uploads_scope(stmt, user: dict):
    """CS sees everything; a transporter only its own organization's uploads."""
    role = user.get("role")
    if role in CS_ROLES:
        return stmt
    if role == UserTypeEnum.TRANSPORTER.value and user.get("organization_id") is not None:
        return stmt.where(TelegramUpload.organization_id == user["organization_id"])
    raise CustomHTTPException(status.HTTP_403_FORBIDDEN, "Not allowed", code="FORBIDDEN")


def _get_upload(db: Session, user: dict, upload_id: int) -> TelegramUpload:
    stmt = _uploads_scope(
        select(TelegramUpload).where(TelegramUpload.id == upload_id, TelegramUpload.deleted.is_(False)), user
    )
    row = db.scalars(stmt).first()
    if row is None:
        raise CustomHTTPException(status.HTTP_404_NOT_FOUND, "Upload not found", code="TELEGRAM_UPLOAD_NOT_FOUND")
    return row


@router.get("/telegram-uploads", response_model=TelegramUploadPaginatedResponse)
def list_telegram_uploads(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    upload_status: Optional[TelegramUploadStatusEnum] = Query(None, alias="status"),
    ship_item_id: Optional[int] = None,
    user: dict = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    stmt = _uploads_scope(select(TelegramUpload).where(TelegramUpload.deleted.is_(False)), user)
    if upload_status is not None:
        stmt = stmt.where(TelegramUpload.status == upload_status)
    if ship_item_id is not None:
        stmt = stmt.where(TelegramUpload.ship_item_id == ship_item_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    items = db.scalars(stmt.order_by(TelegramUpload.id.desc()).offset((page - 1) * per_page).limit(per_page)).all()
    return TelegramUploadPaginatedResponse(
        status=True, message="Telegram uploads fetched",
        items=[TelegramUploadResponse.model_validate(i) for i in items],
        total=total, page=page, per_page=per_page, pages=_pages(total, per_page),
    )


@router.patch("/telegram-uploads/{upload_id}", response_model=GenericCUDResponse[TelegramUploadResponse])
async def review_telegram_upload(upload_id: int, payload: TelegramUploadReview,
                                 user: dict = Depends(get_current_user), db: Session = Depends(get_db)):
    """
    Confirm / reject a POD candidate. Confirming downloads the file from Telegram, stores it in S3
    and creates an APPROVED ShipItemDocument (same rules as the transporter document upload;
    older documents of that type are replaced). Confirming again is idempotent.
    """
    from src.notifications.telegram_pod import confirm_telegram_upload

    _bind(db, user)
    row = _get_upload(db, user, upload_id)
    confirming = payload.status == TelegramUploadStatusEnum.CONFIRMED
    if confirming and (
        row.status == TelegramUploadStatusEnum.PENDING
        or (row.status == TelegramUploadStatusEnum.CONFIRMED and row.ship_item_document_id is None)
    ):
        row = await confirm_telegram_upload(
            db, row.id, reviewer_user_id=_uid(user), note=payload.note,
            document_type=payload.document_type, container_id=payload.container_id,
        )
        return GenericCUDResponse(status=True, success_message="Upload confirmed",
                                  result=TelegramUploadResponse.model_validate(row))
    if confirming and row.status == TelegramUploadStatusEnum.CONFIRMED:
        return GenericCUDResponse(status=True, success_message="Upload already confirmed",
                                  result=TelegramUploadResponse.model_validate(row))
    if row.status != TelegramUploadStatusEnum.PENDING:
        raise CustomHTTPException(status.HTTP_409_CONFLICT, "Upload already reviewed",
                                  code="TELEGRAM_UPLOAD_ALREADY_REVIEWED")
    row.status = payload.status
    row.review_note = payload.note
    row.reviewed_by_user_id = _uid(user)
    row.reviewed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return GenericCUDResponse(status=True, success_message=f"Upload {payload.status.value}",
                              result=TelegramUploadResponse.model_validate(row))


@router.get("/telegram-uploads/{upload_id}/file")
async def download_telegram_upload(upload_id: int, user: dict = Depends(get_current_user),
                                   db: Session = Depends(get_db)):
    """Proxy the file from Telegram (the Telegram file URL contains the bot token, so it is never exposed)."""
    from src.notifications.providers import TelegramBotProvider

    row = _get_upload(db, user, upload_id)
    if cfg.effective_telegram_provider() != "telegram":
        raise CustomHTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Telegram is not configured",
                                  code="TELEGRAM_NOT_CONFIGURED")
    provider = TelegramBotProvider(cfg)
    try:
        url = await provider.get_file_url(row.telegram_file_id)
        async with httpx.AsyncClient(timeout=cfg.telegram_timeout_seconds) as client:
            resp = await client.get(url)
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
    except (RuntimeError, httpx.HTTPError):
        raise CustomHTTPException(status.HTTP_502_BAD_GATEWAY, "Could not fetch the file from Telegram",
                                  code="TELEGRAM_FILE_UNAVAILABLE")
    media_type = row.mime_type or resp.headers.get("content-type") or "application/octet-stream"
    ext = "pdf" if media_type == "application/pdf" else "jpg"
    return Response(content=resp.content, media_type=media_type, headers={
        "Content-Disposition": f'inline; filename="pod_{row.ship_item_id}_{row.id}.{ext}"',
        "Cache-Control": "no-store",
    })


# ---------------------------------------------------------------- delivery log (CS)
@router.get("/logs", response_model=NotificationLogPaginatedResponse, dependencies=[Depends(admin_or_cs)])
def list_notification_logs(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    event: Optional[str] = None,
    channel: Optional[NotificationChannelEnum] = None,
    log_status: Optional[NotificationStatusEnum] = Query(None, alias="status"),
    recipient_type: Optional[str] = None,
    recipient_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    stmt = select(NotificationLog).where(NotificationLog.deleted.is_(False))
    if event:
        stmt = stmt.where(NotificationLog.event == event)
    if channel is not None:
        stmt = stmt.where(NotificationLog.channel == channel)
    if log_status is not None:
        stmt = stmt.where(NotificationLog.status == log_status)
    if recipient_type:
        stmt = stmt.where(NotificationLog.recipient_type == recipient_type)
    if recipient_id is not None:
        stmt = stmt.where(NotificationLog.recipient_id == recipient_id)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    items = db.scalars(stmt.order_by(NotificationLog.id.desc()).offset((page - 1) * per_page).limit(per_page)).all()
    return NotificationLogPaginatedResponse(
        status=True, message="Notification logs fetched",
        items=[NotificationLogResponse.model_validate(i) for i in items],
        total=total, page=page, per_page=per_page, pages=_pages(total, per_page),
    )
