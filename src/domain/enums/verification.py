"""Enums for document verification (see docs/document-verification.md).

Values are stored as-is (lower-case strings) in the document_verification / verification_setting
tables and appear unchanged in the API.
"""
from __future__ import annotations

from enum import Enum


class VerificationSubjectTypeEnum(str, Enum):
    ORG_DOCUMENT = "org_document"        # table document (organization / truck / driver docs)
    SHIP_DOCUMENT = "ship_document"      # table ship_document (bill of lading / packing list)
    MANUAL_PAYMENT = "manual_payment"    # table payment (manual confirmation request)


class VerificationStatusEnum(str, Enum):
    PENDING_REVIEW = "pending_review"
    AUTO_APPROVED = "auto_approved"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


class VerificationDocTypeEnum(str, Enum):
    TRADE_LICENCE = "trade_licence"
    AUTHORISED_CONTACT_PERSON_COMPANY_ID = "authorised_contact_person_company_id"
    LIBRE = "libre"
    DRIVER_ID = "driver_id"
    DRIVER_LICENSE = "driver_license"
    BILL_OF_LADING = "bill_of_lading"
    PACKING_LIST = "packing_list"
    COMMISSION_RECEIPT = "commission_receipt"
    OTHER = "other"


class RiskLevelEnum(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ProposedDecisionEnum(str, Enum):
    AUTO_APPROVE = "auto_approve"
    REVIEW = "review"


class RuleModeEnum(str, Enum):
    SHADOW = "shadow"   # rules propose, everything still goes to review (default)
    AUTO = "auto"       # auto-approve when proposed
    OFF = "off"         # no proposal, plain review


class DecisionSourceEnum(str, Enum):
    RULE = "rule"
    HUMAN = "human"


class CheckStatusEnum(str, Enum):
    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"
    SKIPPED = "skipped"


class VerificationRejectionReasonEnum(str, Enum):
    UNREADABLE = "unreadable"
    WRONG_DOCUMENT = "wrong_document"
    EXPIRED = "expired"
    NAME_MISMATCH = "name_mismatch"
    NUMBER_MISMATCH = "number_mismatch"
    CONTAINERS_MISMATCH = "containers_mismatch"
    AMOUNT_MISMATCH = "amount_mismatch"
    SUSPECTED_FRAUD = "suspected_fraud"
    DUPLICATE = "duplicate"
    OTHER = "other"


REJECTION_REASON_LABELS_EN = {
    VerificationRejectionReasonEnum.UNREADABLE: "Unreadable",
    VerificationRejectionReasonEnum.WRONG_DOCUMENT: "Wrong document",
    VerificationRejectionReasonEnum.EXPIRED: "Expired",
    VerificationRejectionReasonEnum.NAME_MISMATCH: "Name does not match",
    VerificationRejectionReasonEnum.NUMBER_MISMATCH: "Number does not match",
    VerificationRejectionReasonEnum.CONTAINERS_MISMATCH: "Containers do not match",
    VerificationRejectionReasonEnum.AMOUNT_MISMATCH: "Amount does not match",
    VerificationRejectionReasonEnum.SUSPECTED_FRAUD: "Suspected fraud",
    VerificationRejectionReasonEnum.DUPLICATE: "Duplicate",
    VerificationRejectionReasonEnum.OTHER: "Other",
}


class ReceiptBankEnum(str, Enum):
    CBE = "cbe"
    TELEBIRR = "telebirr"
    CBE_BIRR = "cbe_birr"
    AWASH = "awash"
    DASHEN = "dashen"
    ABYSSINIA = "abyssinia"
    OTHER = "other"


class VerificationQueueTabEnum(str, Enum):
    QUEUE = "queue"
    SPOT_CHECKS = "spot_checks"
    DECIDED = "decided"


class AssignedFilterEnum(str, Enum):
    ME = "me"
    UNASSIGNED = "unassigned"
    ANY = "any"
