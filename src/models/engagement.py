"""engagement models. Imported at the end of src/models/models.py so Alembic sees them.

Notifications (contact preferences, delivery log), the Telegram bot (link codes, POD
uploads), tracking-link sharing and two-way ratings.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.db.session import Base  # noqa: F401
from src.domain.enums.engagement import (
    NotificationChannelEnum,
    NotificationLanguageEnum,
    NotificationStatusEnum,
    RaterRoleEnum,
    TelegramUploadStatusEnum,
)
from src.domain.enums.ship_item import ShipItemDocumentTypeEnum
from src.models.models import AuditMixin, TenantMixin


class ContactPreference(Base, AuditMixin):
    """
    How to reach one user, driver or organization (exactly one owner column is set).
    Missing row = defaults (user/driver/org phone and email from their own tables).
    """
    __tablename__ = "contact_preference"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(user_id, driver_id, organization_id) = 1",
            name="ck_contact_preference_single_owner",
        ),
        CheckConstraint(
            "quiet_hours_start IS NULL OR (quiet_hours_start BETWEEN 0 AND 23)",
            name="ck_contact_preference_quiet_start",
        ),
        CheckConstraint(
            "quiet_hours_end IS NULL OR (quiet_hours_end BETWEEN 0 AND 23)",
            name="ck_contact_preference_quiet_end",
        ),
    )

    user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), unique=True, nullable=True)
    driver_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("driver.id"), unique=True, nullable=True)
    organization_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("organization.id"), unique=True, nullable=True
    )

    phone: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)  # E.164, overrides user/driver phone
    # A phone entered here is only used for SMS once verified by OTP (src/notifications/phone_verification.py).
    # server_default true: rows (phones) that existed before phone verification are treated as verified.
    phone_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    phone_verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    telegram_chat_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    language: Mapped[NotificationLanguageEnum] = mapped_column(
        SAEnum(NotificationLanguageEnum, native_enum=False, length=20),
        nullable=False,
        default=NotificationLanguageEnum.ENGLISH,
    )
    sms_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    telegram_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    email_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Local hours (Africa/Addis_Ababa), e.g. 22 -> 6. Both set = quiet hours active.
    quiet_hours_start: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)
    quiet_hours_end: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)
    updated_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)


class NotificationLog(Base, AuditMixin):
    """
    One row per (idempotency key, channel). Retries of a failed send update the same row
    (attempt_count, last error). The idempotency key already includes the dedupe window bucket.
    """
    __tablename__ = "notification_log"
    __table_args__ = (
        UniqueConstraint("idempotency_key", "channel", name="uq_notification_log_key_channel"),
        Index("ix_notification_log_recipient", "recipient_type", "recipient_id"),
    )

    event: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    channel: Mapped[NotificationChannelEnum] = mapped_column(
        SAEnum(NotificationChannelEnum, native_enum=False, length=20), nullable=False
    )
    recipient_type: Mapped[str] = mapped_column(String(20), nullable=False)  # user / driver / organization / raw
    recipient_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    recipient_masked: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)  # never the full address
    language: Mapped[Optional[str]] = mapped_column(String(5), nullable=True)
    status: Mapped[NotificationStatusEnum] = mapped_column(
        SAEnum(NotificationStatusEnum, native_enum=False, length=20),
        nullable=False,
        default=NotificationStatusEnum.PENDING,
    )
    provider: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    provider_message_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    error: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class TelegramLinkCode(Base, AuditMixin):
    """One-time code that links a Telegram chat to a user or driver (`/start <code>`)."""
    __tablename__ = "telegram_link_code"
    __table_args__ = (
        CheckConstraint("num_nonnulls(user_id, driver_id) = 1", name="ck_telegram_link_code_single_target"),
    )

    code_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)  # sha256 hex of the code
    user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    driver_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("driver.id"), nullable=True)
    created_by_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    used_chat_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)


class TelegramUpload(Base, AuditMixin, TenantMixin):
    """
    POD candidate sent by a driver (photo + caption `/pod <ship_item_id>`).
    organization_id = transporter organization of the ship item. Never turned into a
    ShipItemDocument automatically: when the transporter / CS confirms it, the file is copied
    to S3 and a ShipItemDocument is created (src/notifications/telegram_pod.py).
    """
    __tablename__ = "telegram_upload"

    ship_item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship_item.id"), nullable=False, index=True)
    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False)
    telegram_file_id: Mapped[str] = mapped_column(String(255), nullable=False)
    telegram_file_unique_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    file_kind: Mapped[str] = mapped_column(String(20), nullable=False, default="photo")  # photo / document
    mime_type: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    caption: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    chat_id: Mapped[str] = mapped_column(String(64), nullable=False)
    telegram_message_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    from_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    from_driver_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("driver.id"), nullable=True)
    status: Mapped[TelegramUploadStatusEnum] = mapped_column(
        SAEnum(TelegramUploadStatusEnum, native_enum=False, length=20),
        nullable=False,
        default=TelegramUploadStatusEnum.PENDING,
    )
    reviewed_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    # What the confirmed file becomes (caption `/pod <id> cid|podd`, or the reviewer's choice); NULL = proof of delivery
    document_type: Mapped[Optional[ShipItemDocumentTypeEnum]] = mapped_column(
        SAEnum(ShipItemDocumentTypeEnum, native_enum=False, length=50), nullable=True
    )
    container_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("container.id"), nullable=True)
    # The ShipItemDocument created when the upload was confirmed (idempotency: set once)
    ship_item_document_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ship_item_document.id"), nullable=True, unique=True
    )


class TrackingShare(Base, AuditMixin):
    """Each time a tracking link was sent (rate limit + 'first IN_TRANSIT' auto-send marker)."""
    __tablename__ = "tracking_share"
    __table_args__ = (Index("ix_tracking_share_ship_created", "ship_id", "created_at"),)

    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False)
    shared_by_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    automatic: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    extra_phone_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class Rating(Base, AuditMixin):
    """Two-way rating per delivered ship item: shipper rates transporter and vice versa."""
    __tablename__ = "rating"
    __table_args__ = (
        UniqueConstraint("ship_item_id", "rater_organization_id", name="uq_rating_item_rater_org"),
        CheckConstraint("stars BETWEEN 1 AND 5", name="ck_rating_stars_range"),
        Index("ix_rating_ratee", "ratee_organization_id"),
    )

    ship_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship.id"), nullable=False)
    ship_item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ship_item.id"), nullable=False)
    rater_organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=False)
    ratee_organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organization.id"), nullable=False)
    rater_user_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("user.id"), nullable=True)
    rater_role: Mapped[RaterRoleEnum] = mapped_column(
        SAEnum(RaterRoleEnum, native_enum=False, length=20), nullable=False
    )
    stars: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    tags: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    comment: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)

    rater_organization = relationship("Organization", foreign_keys=[rater_organization_id])
    ratee_organization = relationship("Organization", foreign_keys=[ratee_organization_id])
