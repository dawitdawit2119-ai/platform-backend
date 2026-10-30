"""Phone normalisation and masking helpers. Never log a full phone number, chat id or email."""
from __future__ import annotations

import re
from typing import Optional

_E164 = re.compile(r"^\+[1-9]\d{7,14}$")


def normalize_phone(raw: Optional[str]) -> Optional[str]:
    """
    Normalise to E.164. Ethiopian local forms are accepted:
    09XXXXXXXX / 07XXXXXXXX, 9XXXXXXXX / 7XXXXXXXX, 2519XXXXXXXX, 002519XXXXXXXX.
    Returns None if the value is not a plausible phone number.
    """
    if not raw:
        return None
    s = re.sub(r"[\s\-().]", "", str(raw))
    if s.startswith("00"):
        s = "+" + s[2:]
    if re.fullmatch(r"0[79]\d{8}", s):
        s = "+251" + s[1:]
    elif re.fullmatch(r"[79]\d{8}", s):
        s = "+251" + s
    elif re.fullmatch(r"251[79]\d{8}", s):
        s = "+" + s
    return s if _E164.fullmatch(s) else None


def mask_phone(phone: Optional[str]) -> str:
    if not phone:
        return ""
    if len(phone) <= 6:
        return "*" * len(phone)
    return phone[:4] + "*" * (len(phone) - 7) + phone[-3:]


def mask_email(email: Optional[str]) -> str:
    if not email or "@" not in email:
        return "***"
    local, domain = email.split("@", 1)
    return (local[:1] or "*") + "***@" + domain


def mask_chat_id(chat_id: Optional[str]) -> str:
    if not chat_id:
        return ""
    s = str(chat_id)
    return "tg:***" + s[-3:]


def mask_address(channel: str, address: Optional[str]) -> str:
    if channel == "sms":
        return mask_phone(address)
    if channel == "email":
        return mask_email(address)
    if channel == "telegram":
        return mask_chat_id(address)
    return "***"
