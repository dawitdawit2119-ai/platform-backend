"""
Telegram bot logic (webhook updates -> reply). Sync, DB-backed; the webhook endpoint returns
the reply as the webhook response body (Bot API "reply in webhook"), so no outbound call.

Commands: /start <link_code>, /track <tracking_number>, /language am|en, /pod <ship_item_id>
(as photo/document caption), /stop, /help.
"""
from __future__ import annotations

import hashlib
import importlib
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from src.core.settings.notification_settings import notification_settings as cfg
from src.domain.enums.engagement import NotificationLanguageEnum, TelegramUploadStatusEnum
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum, ShipItemStatusEnum
from src.models.engagement import ContactPreference, TelegramLinkCode, TelegramUpload
from src.models.models import Driver, Ship, ShipItem, User
from src.notifications.templates import STATUS_LABELS, bot_text, build_render_context, normalize_language

POD_ALLOWED_ITEM_STATUSES = {ShipItemStatusEnum.STARTED, ShipItemStatusEnum.PICKED_UP, ShipItemStatusEnum.DELIVERED}
_COMMAND = re.compile(r"^/([A-Za-z_]+)(?:@\w+)?(?:\s+(.*))?$", re.DOTALL)

# Modules that may expose `get_latest_milestone(db, ship_id) -> dict | None`
# (keys: milestone, occurred_at, eta). Tracking tables may not exist yet.
MILESTONE_PROVIDER_MODULES = (
    "src.services.tracking_milestones",
    "src.services.milestones",
    "src.services.tracking",
)


def hash_code(code: str) -> str:
    return hashlib.sha256(code.strip().encode("utf-8")).hexdigest()


def create_link_code(db: Session, created_by_user_id: int, *, user_id: Optional[int] = None,
                     driver_id: Optional[int] = None) -> Tuple[str, datetime]:
    """Create a one-time code (stored hashed). Caller enforces who may link whom. Commits."""
    if (user_id is None) == (driver_id is None):
        raise ValueError("exactly one of user_id / driver_id is required")
    code = secrets.token_urlsafe(18).replace("-", "").replace("_", "")[:24]
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=cfg.telegram_link_code_ttl_minutes)
    db.add(TelegramLinkCode(code_hash=hash_code(code), user_id=user_id, driver_id=driver_id,
                            created_by_user_id=created_by_user_id, expires_at=expires_at))
    db.commit()
    return code, expires_at


def get_latest_milestone(db: Session, ship_id: int) -> Optional[Dict[str, Any]]:
    for name in MILESTONE_PROVIDER_MODULES:
        try:
            module = importlib.import_module(name)
        except ImportError:
            continue
        fn = getattr(module, "get_latest_milestone", None)
        if callable(fn):
            try:
                return fn(db, ship_id)
            except Exception:
                db.rollback()
                return None
    return None


def _reply(chat_id: Any, text: str) -> Dict[str, Any]:
    return {"method": "sendMessage", "chat_id": chat_id, "text": text[:4096],
            "link_preview_options": {"is_disabled": True}}


def _linked_pref(db: Session, chat_id: str) -> Optional[ContactPreference]:
    return db.scalars(
        select(ContactPreference).where(
            ContactPreference.telegram_chat_id == chat_id,
            ContactPreference.deleted.is_(False),
            (ContactPreference.user_id.is_not(None)) | (ContactPreference.driver_id.is_not(None)),
        )
    ).first()


def _lang(pref: Optional[ContactPreference], tg_user: Dict[str, Any]) -> str:
    if pref is not None and pref.language:
        return pref.language.value
    code = (tg_user or {}).get("language_code") or ""
    if code.startswith("am"):
        return "am"
    return normalize_language(cfg.notification_default_language)


def _get_or_create_pref(db: Session, *, user_id=None, driver_id=None) -> ContactPreference:
    column = ContactPreference.user_id if user_id is not None else ContactPreference.driver_id
    value = user_id if user_id is not None else driver_id
    pref = db.scalars(select(ContactPreference).where(column == value)).first()
    if pref is None:
        pref = ContactPreference(
            user_id=user_id, driver_id=driver_id,
            language=NotificationLanguageEnum(normalize_language(cfg.notification_default_language)),
            sms_enabled=True, telegram_enabled=True, email_enabled=driver_id is None,
        )
        db.add(pref)
        db.flush()
    elif pref.deleted:
        pref.deleted = False
    return pref


# Optional second word of the `/pod <id> <kind>` caption
POD_KIND_ALIASES = {
    "pod": ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY,
    "cid": ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT,
    "interchange": ShipItemDocumentTypeEnum.CONTAINER_INTERCHANGE_DOCUMENT,
    "podd": ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY_OF_DOCUMENT,
    "documents": ShipItemDocumentTypeEnum.PROOF_OF_DELIVERY_OF_DOCUMENT,
}


def parse_pod_document_type(words) -> Optional[ShipItemDocumentTypeEnum]:
    """`/pod 12 cid` -> container interchange document; unknown / missing -> None (= proof of delivery)."""
    for w in words or []:
        kind = POD_KIND_ALIASES.get(str(w).lower().strip(".,;:"))
        if kind is not None:
            return kind
    return None


# ---------------------------------------------------------------------------
def handle_update(db: Session, update_body: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    message = update_body.get("message") or update_body.get("edited_message")
    if not isinstance(message, dict):
        return None
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    if chat_id is None:
        return None
    chat_id_s = str(chat_id)
    is_private = chat.get("type") == "private"
    tg_user = message.get("from") or {}

    pref = _linked_pref(db, chat_id_s) if is_private else None
    lang = _lang(pref, tg_user)

    text = (message.get("text") or message.get("caption") or "").strip()
    has_file = bool(message.get("photo") or message.get("document"))
    m = _COMMAND.match(text)
    if not m:
        if has_file:
            return _reply(chat_id, bot_text("pod_usage", lang))
        return _reply(chat_id, bot_text("unknown", lang)) if is_private else None
    command, arg = m.group(1).lower(), (m.group(2) or "").strip()

    if command == "start":
        if not is_private:
            return None
        if not arg:
            return _reply(chat_id, bot_text("welcome_linked" if pref else "welcome_unlinked", lang))
        return _cmd_start(db, chat_id, chat_id_s, arg, tg_user)
    if command == "help":
        return _reply(chat_id, bot_text("help", lang))
    if command == "track":
        return _cmd_track(db, chat_id, arg, lang)
    if command == "language":
        return _cmd_language(db, chat_id, pref, arg, lang)
    if command == "stop":
        if pref is None:
            return _reply(chat_id, bot_text("not_linked", lang))
        pref.telegram_chat_id = None
        db.commit()
        return _reply(chat_id, bot_text("stopped", lang))
    if command == "pod":
        if not is_private:
            return None
        return _cmd_pod(db, chat_id, chat_id_s, pref, arg, message, lang)
    return _reply(chat_id, bot_text("unknown", lang)) if is_private else None


def _cmd_start(db, chat_id, chat_id_s, code, tg_user):
    now = datetime.now(timezone.utc)
    row = db.scalars(
        select(TelegramLinkCode).where(
            TelegramLinkCode.code_hash == hash_code(code[:64]),
            TelegramLinkCode.used_at.is_(None),
            TelegramLinkCode.deleted.is_(False),
            TelegramLinkCode.expires_at > now,
        ).with_for_update()
    ).first()
    lang_guess = _lang(None, tg_user)
    if row is None:
        db.rollback()
        return _reply(chat_id, bot_text("link_invalid", lang_guess))

    name = None
    if row.user_id is not None:
        user = db.get(User, row.user_id)
        if user is None or user.deleted:
            db.rollback()
            return _reply(chat_id, bot_text("link_invalid", lang_guess))
        name = user.first_name
        pref = _get_or_create_pref(db, user_id=row.user_id)
    else:
        driver = db.get(Driver, row.driver_id)
        if driver is None or driver.deleted:
            db.rollback()
            return _reply(chat_id, bot_text("link_invalid", lang_guess))
        name = driver.first_name
        pref = _get_or_create_pref(db, driver_id=row.driver_id)

    # One chat <-> one identity: unlink this chat from anyone else
    db.execute(
        update(ContactPreference)
        .where(ContactPreference.telegram_chat_id == chat_id_s, ContactPreference.id != pref.id)
        .values(telegram_chat_id=None)
    )
    pref.telegram_chat_id = chat_id_s
    pref.telegram_enabled = True
    row.used_at = now
    row.used_chat_id = chat_id_s
    db.commit()
    return _reply(chat_id, bot_text("welcome_linked", pref.language.value if pref.language else lang_guess, name=name))


def _cmd_track(db, chat_id, arg, lang):
    from src.core.tracking_utils import is_valid_tracking_number
    from src.domain.ship_status import TRACKABLE_SHIP_STATUSES

    tn = arg.split()[0].upper() if arg else ""
    if not tn:
        return _reply(chat_id, bot_text("track_usage", lang))
    if not is_valid_tracking_number(tn):
        return _reply(chat_id, bot_text("track_not_found", lang))
    ship = db.scalars(select(Ship).where(Ship.tracking_number == tn, Ship.deleted.is_(False))).first()
    if ship is None:
        return _reply(chat_id, bot_text("track_not_found", lang))

    ctx: Dict[str, Any] = {
        "tracking_number": ship.tracking_number,
        "status": ship.status.value,
        "origin": ship.origin.value,
        "destination": ship.destination.value,
        "eta": ship.delivery_date.isoformat() if ship.delivery_date else None,
        "tracking_url": cfg.tracking_url(ship.tracking_number) if ship.status in TRACKABLE_SHIP_STATUSES else None,
    }
    latest = get_latest_milestone(db, ship.id)
    if latest:
        ctx["milestone"] = latest.get("milestone")
        ctx["milestone_at"] = latest.get("occurred_at")
        if latest.get("eta"):
            ctx["eta"] = latest["eta"]
    rc = build_render_context(ctx, lang)
    return _reply(chat_id, bot_text("track_result", lang, **rc))


def _cmd_language(db, chat_id, pref, arg, lang):
    choice = (arg.split()[0].lower() if arg else "")
    if choice not in ("am", "en"):
        return _reply(chat_id, bot_text("language_usage", lang))
    if pref is None:
        return _reply(chat_id, bot_text("not_linked", choice))
    pref.language = NotificationLanguageEnum(choice)
    db.commit()
    return _reply(chat_id, bot_text("language_set", choice))


def _cmd_pod(db, chat_id, chat_id_s, pref, arg, message, lang):
    if pref is None:
        return _reply(chat_id, bot_text("not_linked", lang))
    photo = message.get("photo") or []
    document = message.get("document") or {}
    if not photo and not document:
        return _reply(chat_id, bot_text("pod_usage", lang))
    try:
        ship_item_id = int(arg.split()[0].lstrip("#"))
    except (ValueError, IndexError):
        return _reply(chat_id, bot_text("pod_usage", lang))
    document_type = parse_pod_document_type(arg.split()[1:])

    item = db.get(ShipItem, ship_item_id)
    allowed = False
    if item is not None and not item.deleted and item.status in POD_ALLOWED_ITEM_STATUSES:
        if pref.driver_id is not None:
            allowed = item.driver_id == pref.driver_id
        elif pref.user_id is not None:
            from src.domain.enums.user import UserTypeEnum

            user = db.get(User, pref.user_id)
            allowed = bool(user and not user.deleted and user.user_type == UserTypeEnum.TRANSPORTER
                           and user.organization_id == item.transporter_id)
    if not allowed:
        return _reply(chat_id, bot_text("pod_not_allowed", lang, ship_item_id=ship_item_id))

    if photo:
        biggest = max(photo, key=lambda p: (p.get("file_size") or 0, p.get("width") or 0))
        file_id, unique_id, kind, mime = biggest.get("file_id"), biggest.get("file_unique_id"), "photo", "image/jpeg"
    else:
        mime = document.get("mime_type") or ""
        if not (mime.startswith("image/") or mime == "application/pdf"):
            return _reply(chat_id, bot_text("pod_usage", lang))
        file_id, unique_id, kind = document.get("file_id"), document.get("file_unique_id"), "document"
    if not file_id:
        return _reply(chat_id, bot_text("pod_usage", lang))

    duplicate = None
    if unique_id:
        duplicate = db.scalars(select(TelegramUpload.id).where(
            TelegramUpload.ship_item_id == item.id, TelegramUpload.telegram_file_unique_id == unique_id,
        )).first()
    if duplicate is None:
        db.add(TelegramUpload(
            organization_id=item.transporter_id,
            ship_item_id=item.id,
            ship_id=item.ship_id,
            telegram_file_id=file_id,
            telegram_file_unique_id=unique_id,
            file_kind=kind,
            mime_type=mime or None,
            caption=(message.get("caption") or "")[:1024],
            chat_id=chat_id_s,
            telegram_message_id=message.get("message_id"),
            from_user_id=pref.user_id,
            from_driver_id=pref.driver_id,
            status=TelegramUploadStatusEnum.PENDING,
            document_type=document_type,
        ))
        db.commit()
    return _reply(chat_id, bot_text("pod_received", lang, ship_item_id=item.id))


__all__ = ["handle_update", "create_link_code", "get_latest_milestone", "hash_code", "STATUS_LABELS"]
