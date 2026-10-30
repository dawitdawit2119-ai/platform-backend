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
    SKIPPED = "skipped"   # opted out, no address, unverified phone, unsupported, deferred and expired
    DEFERRED = "deferred"  # non-urgent SMS in quiet hours: queued in deferred_notification


class TelegramUploadStatusEnum(Enum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class RaterRoleEnum(Enum):
    SHIPPER = "shipper"
    TRANSPORTER = "transporter"


class DeferredNotificationStatusEnum(Enum):
    PENDING = "pending"   # waiting for quiet hours to end
    SENDING = "sending"   # claimed by flush_deferred_notifications
    SENT = "sent"
    FAILED = "failed"     # provider error after max attempts
    DROPPED = "dropped"   # older than the max deferral age (24h)


class OutboxStatusEnum(Enum):
    PENDING = "pending"   # waiting to be published (or retried after backoff)
    SENT = "sent"         # published to SQS
    FAILED = "failed"     # gave up after max attempts


class PhoneVerificationStatusEnum(Enum):
    PENDING = "pending"
    VERIFIED = "verified"
    EXPIRED = "expired"     # TTL passed or replaced by a newer code
    LOCKED = "locked"       # too many wrong attempts
