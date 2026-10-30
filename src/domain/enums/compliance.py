"""Enums for customs clearance, detention & demurrage and the compliance calendar."""
from __future__ import annotations

from enum import Enum


# ---------------------------------------------------------------- customs

class CustomsOfficeEnum(Enum):
    MODJO = "modjo"            # Modjo dry port (main ECC clearance point)
    KALITY = "kality"          # Kality customs, Addis Ababa
    DIRE_DAWA = "dire_dawa"
    SEMERA = "semera"
    GALAFI = "galafi"          # border post
    BOLE = "bole"              # airport cargo
    OTHER = "other"


class CustomsStatusEnum(Enum):
    NOT_STARTED = "not_started"
    DOCUMENTS_SUBMITTED = "documents_submitted"
    UNDER_ASSESSMENT = "under_assessment"
    DUTY_ASSESSED = "duty_assessed"
    DUTY_PAID = "duty_paid"
    INSPECTION = "inspection"
    RELEASED = "released"
    HELD = "held"


class CustomsDocumentTypeEnum(Enum):
    DECLARATION = "declaration"
    RELEASE_ORDER = "release_order"
    DUTY_ASSESSMENT = "duty_assessment"
    DUTY_RECEIPT = "duty_receipt"
    INSPECTION_REPORT = "inspection_report"
    OTHER = "other"


# ---------------------------------------------------------------- compliance calendar

class ComplianceEntityTypeEnum(Enum):
    TRUCK = "truck"
    DRIVER = "driver"
    ORGANIZATION = "organization"
    GPS_DEVICE = "gps_device"


class ComplianceItemTypeEnum(Enum):
    LIBRE = "libre"
    INSURANCE = "insurance"
    ANNUAL_INSPECTION = "annual_inspection"   # "bolo"
    DRIVER_LICENSE = "driver_license"
    TRADE_LICENCE = "trade_licence"
    GPS_SUBSCRIPTION = "gps_subscription"
    OTHER = "other"


class ComplianceItemSourceEnum(Enum):
    MANUAL = "manual"            # entered by the transporter; editable
    DOCUMENT = "document"        # synced from document.expired_at; read-only
    GPS_DEVICE = "gps_device"    # synced from gps_device.expire_date; read-only
