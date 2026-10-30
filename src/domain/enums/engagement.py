from __future__ import annotations

from enum import Enum


class NotificationLanguageEnum(Enum):
    AMHARIC = "am"
    ENGLISH = "en"


class NotificationChannelEnum(Enum):
    SMS = "sms"
    TELEGRAM = "telegram"
    EMAIL = "email"


class NotificationStatusEnum(Enum):
    PENDING = "pending"   # claimed, delivery in progress
    SENT = "sent"         # provider accepted the message
    FAILED = "failed"     # provider error (retried on SQS redelivery)
    SKIPPED = "skipped"   # opted out, no address, quiet hours, unsupported


class TelegramUploadStatusEnum(Enum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class RaterRoleEnum(Enum):
    SHIPPER = "shipper"
    TRANSPORTER = "transporter"
