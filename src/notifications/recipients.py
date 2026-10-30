"""
Recipient resolution: {"organization_id"} / {"user_id"} / {"driver_id"} / raw contacts
-> concrete (channel, address, language) deliveries.

The resolution and delivery planning are pure functions over a `ContactDirectory`, so
they can be unit-tested with an in-memory directory; `SqlContactDirectory` is the DB one.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Protocol, Set, Tuple

from src.notifications.contact import normalize_phone

CHANNELS = ("sms", "telegram", "email")


@dataclass
class ContactInfo:
    kind: str                       # user / driver / organization / raw
    id: Optional[int]
    phone: Optional[str] = None
    email: Optional[str] = None
    telegram_chat_id: Optional[str] = None
    language: Optional[str] = None  # None -> default language
    sms_enabled: bool = True
    telegram_enabled: bool = True
    email_enabled: bool = True
    quiet_hours_start: Optional[int] = None
    quiet_hours_end: Optional[int] = None

    @property
    def key(self) -> str:
        if self.kind == "raw":
            import hashlib

            raw = "|".join([self.phone or "", self.email or "", self.telegram_chat_id or ""])
            return "raw:" + hashlib.sha256(raw.encode()).hexdigest()[:16]
        return f"{self.kind}:{self.id}"

    def address(self, channel: str) -> Optional[str]:
        return {"sms": self.phone, "telegram": self.telegram_chat_id, "email": self.email}.get(channel)

    def enabled(self, channel: str) -> bool:
        return {"sms": self.sms_enabled, "telegram": self.telegram_enabled, "email": self.email_enabled}.get(channel, False)


class ContactDirectory(Protocol):
    def user_contact(self, user_id: int) -> Optional[ContactInfo]: ...
    def driver_contact(self, driver_id: int) -> Optional[ContactInfo]: ...
    def organization_contact(self, organization_id: int) -> Optional[ContactInfo]: ...
    def organization_user_ids(self, organization_id: int) -> List[int]: ...


@dataclass
class Delivery:
    contact: ContactInfo
    channel: str
    address: str
    language: str
    silent: bool = False
    skip_reason: Optional[str] = None
    deferred: bool = False          # non-urgent SMS in quiet hours: sent when quiet hours end


def _as_int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def resolve_recipients(directory: ContactDirectory, recipients: Iterable[Dict[str, Any]]) -> List[ContactInfo]:
    """Expand recipient specs into contacts (unknown / deleted ids are dropped)."""
    out: List[ContactInfo] = []
    seen: Set[str] = set()

    def add(c: Optional[ContactInfo]):
        if c is not None and c.key not in seen:
            seen.add(c.key)
            out.append(c)

    for r in recipients or []:
        if not isinstance(r, dict):
            continue
        if r.get("user_id") is not None:
            uid = _as_int(r["user_id"])
            if uid is not None:
                add(directory.user_contact(uid))
        elif r.get("driver_id") is not None:
            did = _as_int(r["driver_id"])
            if did is not None:
                add(directory.driver_contact(did))
        elif r.get("organization_id") is not None:
            oid = _as_int(r["organization_id"])
            if oid is None:
                continue
            add(directory.organization_contact(oid))
            for uid in directory.organization_user_ids(oid):
                add(directory.user_contact(uid))
        else:
            phone = normalize_phone(r.get("phone"))
            email = (r.get("email") or "").strip() or None
            chat = str(r["telegram_chat_id"]) if r.get("telegram_chat_id") else None
            if phone or email or chat:
                add(ContactInfo(kind="raw", id=None, phone=phone, email=email, telegram_chat_id=chat,
                                language=r.get("language")))
    return out


def in_quiet_hours(start: Optional[int], end: Optional[int], hour: int) -> bool:
    if start is None or end is None or start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def plan_deliveries(
    contacts: Iterable[ContactInfo],
    channels: Optional[Iterable[str]],
    default_language: str,
    local_hour: int,
    urgent: bool = False,
    channel_supported=lambda ch: True,
) -> List[Delivery]:
    """
    One delivery per (channel, address); the same phone / chat / email is used once even if
    several recipients share it. Opted-out channels become skipped deliveries (logged, not sent).
    Non-urgent SMS in quiet hours is deferred (sent by flush_deferred_notifications once quiet
    hours end). Telegram in quiet hours is sent silently.
    """
    wanted = [c for c in CHANNELS if channels is None or c in set(channels)]
    seen: Set[Tuple[str, str]] = set()
    plan: List[Delivery] = []
    for contact in contacts:
        lang = (contact.language or default_language or "en")
        lang = getattr(lang, "value", lang)
        quiet = (not urgent) and in_quiet_hours(contact.quiet_hours_start, contact.quiet_hours_end, local_hour)
        for channel in wanted:
            address = contact.address(channel)
            if not address or not channel_supported(channel):
                continue
            dedupe = (channel, str(address).lower())
            if dedupe in seen:
                continue
            d = Delivery(contact=contact, channel=channel, address=str(address), language=lang)
            if not contact.enabled(channel):
                d.skip_reason = "opted_out"
            elif quiet and channel == "sms":
                d.deferred = True
            elif quiet and channel == "telegram":
                d.silent = True
            if d.skip_reason is None:
                # A skipped recipient must not block another recipient sharing the same address
                seen.add(dedupe)
            plan.append(d)
    return plan


# ---------------------------------------------------------------------------
# DB directory
# ---------------------------------------------------------------------------
class SqlContactDirectory:
    def __init__(self, db):
        self.db = db
        self._prefs: Dict[Tuple[str, int], Any] = {}

    def _pref(self, column: str, value: int):
        from sqlalchemy import select

        from src.models.engagement import ContactPreference

        key = (column, value)
        if key not in self._prefs:
            stmt = select(ContactPreference).where(
                getattr(ContactPreference, column) == value,
                ContactPreference.deleted.is_(False),
            )
            self._prefs[key] = self.db.scalars(stmt).first()
        return self._prefs[key]

    @staticmethod
    def _apply_pref(info: ContactInfo, pref) -> ContactInfo:
        if pref is None:
            return info
        # A phone entered in the preferences is used only once verified by OTP; until then SMS keeps
        # going to the account phone (user / driver / organization record), which predates OTP.
        if pref.phone and getattr(pref, "phone_verified", True):
            info.phone = normalize_phone(pref.phone) or info.phone
        info.telegram_chat_id = pref.telegram_chat_id or None
        info.language = pref.language.value if pref.language else info.language
        info.sms_enabled = bool(pref.sms_enabled)
        info.telegram_enabled = bool(pref.telegram_enabled)
        info.email_enabled = bool(pref.email_enabled)
        info.quiet_hours_start = pref.quiet_hours_start
        info.quiet_hours_end = pref.quiet_hours_end
        return info

    def user_contact(self, user_id: int) -> Optional[ContactInfo]:
        from src.domain.enums.user import UserStatusEnum
        from src.models.models import User

        user = self.db.get(User, user_id)
        if not user or user.deleted or user.status != UserStatusEnum.ACTIVE:
            return None
        info = ContactInfo(kind="user", id=user.id, phone=normalize_phone(user.phone), email=user.email)
        return self._apply_pref(info, self._pref("user_id", user.id))

    def driver_contact(self, driver_id: int) -> Optional[ContactInfo]:
        from src.models.models import Driver

        driver = self.db.get(Driver, driver_id)
        if not driver or driver.deleted:
            return None
        # Drivers rarely read email: off unless they opt in through a preference row
        info = ContactInfo(kind="driver", id=driver.id, phone=normalize_phone(driver.phone_number),
                           email=driver.email, email_enabled=False)
        return self._apply_pref(info, self._pref("driver_id", driver.id))

    def organization_contact(self, organization_id: int) -> Optional[ContactInfo]:
        from src.models.models import Organization

        org = self.db.get(Organization, organization_id)
        if not org or org.deleted:
            return None
        info = ContactInfo(kind="organization", id=org.id, phone=normalize_phone(org.phone), email=org.email)
        return self._apply_pref(info, self._pref("organization_id", org.id))

    def organization_user_ids(self, organization_id: int) -> List[int]:
        from sqlalchemy import select

        from src.domain.enums.user import UserStatusEnum
        from src.models.models import User

        stmt = select(User.id).where(
            User.organization_id == organization_id,
            User.deleted.is_(False),
            User.status == UserStatusEnum.ACTIVE,
        )
        return list(self.db.scalars(stmt).all())


def _tz(tz_name: str):
    from datetime import timezone, timedelta

    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(tz_name)
    except Exception:  # tzdata missing on Windows / Lambda: Addis Ababa is UTC+3, no DST
        return timezone(timedelta(hours=3))


def quiet_hours_end_at(start: Optional[int], end: Optional[int], now: datetime, tz_name: str) -> datetime:
    """
    First moment (UTC) at or after `now` that is outside the quiet window [start, end) in local time.
    Returns `now` when not in quiet hours.
    """
    from datetime import timedelta, timezone

    tz = _tz(tz_name)
    local = now.astimezone(tz)
    if not in_quiet_hours(start, end, local.hour):
        return now
    candidate = local.replace(hour=int(end), minute=0, second=0, microsecond=0)
    if candidate <= local:
        candidate += timedelta(days=1)
    return candidate.astimezone(timezone.utc)


def local_hour(tz_name: str, now: Optional[datetime] = None) -> int:
    from datetime import timezone, timedelta

    try:
        from zoneinfo import ZoneInfo

        tz = ZoneInfo(tz_name)
    except Exception:  # tzdata missing on Windows / Lambda: Addis Ababa is UTC+3, no DST
        tz = timezone(timedelta(hours=3))
    now = now or datetime.now(timezone.utc)
    return now.astimezone(tz).hour
