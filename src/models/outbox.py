"""outbox models. Imported at the end of src/models/models.py so Alembic sees them.

- OutboxMessage: transactional outbox for SQS job messages (emails, notifications).
- DeferredNotification: non-urgent SMS held back during the recipient's quiet hours.
- PhoneVerification: OTP codes for phones entered in contact preferences.

OutboxMessage and DeferredNotification are written with Core statements (no ORM flush), so
they produce no audit_log rows (their bodies / addresses would otherwise be copied there).
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.core.db.session import Base  # noqa: F401
from src.domain.enums.engagement import (
    DeferredNotificationStatusEnum,
    NotificationChannelEnum,
    OutboxStatusEnum,
    PhoneVerificationStatusEnum,
)
from src.models.models import AuditMixin


class OutboxMessage(Base, AuditMixin):
    """
    One SQS message waiting to be published. Inserted in the caller's transaction
    (`src.notifications.outbox.enqueue`), published by the `dispatch_outbox` job.
    """
    __tablename__ = "outbox_message"
    __table_args__ = (
        Index("ix_outbox_message_pending", "available_at", postgresql_where=text("status = 'pending'")),
    )

    body: Mapped[dict] = mapped_column(JSONB, nullable=False)
    job_type: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)  # copy of body["job_type"]
    status: Mapped[OutboxStatusEnum] = mapped_column(
        SAEnum(OutboxStatusEnum, native_enum=False, length=20),
        nullable=False,
        default=OutboxStatusEnum.PENDING,
        server_default=OutboxStatusEnum.PENDING.value,
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    last_error: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class DeferredNotification(Base, AuditMixin):
    """
    A delivery planned during quiet hours. `address` is the full destination (needed to send
    later) and is cleared once the row is sent / dropped / failed.
    """
    __tablename__ = "deferred_notification"
    __table_args__ = (
        Index("ix_deferred_notification_due", "send_after", postgresql_where=text("status IN ('pending', 'sending')")),
    )

    notification_log_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("notification_log.id"), nullable=False, unique=True
    )
    event: Mapped[str] = mapped_column(String(64), nullable=False)
    context: Mapped[dict] = mapped_column(JSONB, nullable=False)
    channel: Mapped[NotificationChannelEnum] = mapped_column(
        SAEnum(NotificationChannelEnum, native_enum=False, length=20), nullable=False
    )
    address: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    language: Mapped[str] = mapped_column(String(5), nullable=False, default="en")
    recipient_type: Mapped[str] = mapped_column(String(20), nullable=False)
    recipient_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    quiet_hours_start: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)
    quiet_hours_end: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)
    send_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[DeferredNotificationStatusEnum] = mapped_column(
        SAEnum(DeferredNotificationStatusEnum, native_enum=False, length=20),
        nullable=False,
        default=DeferredNotificationStatusEnum.PENDING,
        server_default=DeferredNotificationStatusEnum.PENDING.value,
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class PhoneVerification(Base, AuditMixin):
    """
    OTP for one contact preference phone. Only an HMAC of the code is stored (`code_hash`, which
    the audit log redacts). One PENDING row per contact preference at a time.
    """
    __tablename__ = "phone_verification"
    __table_args__ = (
        Index("ix_phone_verification_pref_created", "contact_preference_id", "created_at"),
    )

    contact_preference_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("contact_preference.id"), nullable=False
    )
    phone: Mapped[str] = mapped_column(String(20), nullable=False)        # E.164 the code was sent to
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)    # HMAC-SHA256 hex
    status: Mapped[PhoneVerificationStatusEnum] = mapped_column(
        SAEnum(PhoneVerificationStatusEnum, native_enum=False, length=20),
        nullable=False,
        default=PhoneVerificationStatusEnum.PENDING,
    )
    attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    requested_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
