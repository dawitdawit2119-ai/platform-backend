"""
Saved payout accounts of transporters (bank account, Telebirr, CBE Birr) and how a payout resolves
its destination.

Rules
- Accounts are immutable: no edit, only add + disable. Details of a VERIFIED account can never change.
- New accounts start PENDING_VERIFICATION. CS verifies them (four-eyes: an account created by a CS
  user cannot be verified by that same user).
- Only VERIFIED accounts receive payouts. The first verified account becomes the default; at most one
  default per organization (also enforced by a partial unique index).
- Account numbers / phones are returned masked in every list response; only the CS detail endpoint
  shows them in full. Never log them.
- Functions only flush; the caller owns the transaction.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import status
from sqlalchemy import select
from sqlalchemy.orm import Session

from src.core.exceptions import CustomHTTPException
from src.domain.enums.finance import (
    ETHIOPIAN_BANK_NAMES,
    PAYOUT_ACCOUNT_METHODS,
    EthiopianBankEnum,
    PayoutAccountStatusEnum,
    PayoutMethodEnum,
)
from src.domain.enums.organization import OrganizationTypeEnum
from src.domain.enums.user import UserTypeEnum
from src.models.finance import PayoutAccount
from src.models.models import Organization
from src.services.payout_providers import PayoutDestination

CS_ROLE = UserTypeEnum.CUSTOMER_SUPPORT.value
_DIGITS = re.compile(r"^\d{6,20}$")


def _err(code_http: int, message: str, code: str) -> CustomHTTPException:
    return CustomHTTPException(code_http, message, code=code)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Normalisation + masking
# ---------------------------------------------------------------------------
def normalize_phone(phone: Optional[str]) -> Optional[str]:
    """Ethiopian mobile -> 2519XXXXXXXX / 2517XXXXXXXX; None when not a valid mobile number."""
    if not phone:
        return None
    digits = re.sub(r"[\s\-().+]", "", phone)
    if not digits.isdigit():
        return None
    if digits.startswith("251") and len(digits) == 12:
        local = digits[3:]
    elif digits.startswith("0") and len(digits) == 10:
        local = digits[1:]
    elif len(digits) == 9:
        local = digits
    else:
        return None
    if local[0] not in ("9", "7"):
        return None
    return "251" + local


def normalize_account_number(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    digits = re.sub(r"[\s\-]", "", value)
    return digits if _DIGITS.match(digits) else None


def mask_tail(value: Optional[str], keep: int = 4) -> Optional[str]:
    if not value:
        return None
    return "*" * max(len(value) - keep, 4) + value[-keep:]


def mask_account_number(last4: Optional[str]) -> Optional[str]:
    return f"****{last4}" if last4 else None


def mask_phone(phone: Optional[str]) -> Optional[str]:
    if not phone:
        return None
    return phone[:4] + "****" + phone[-4:] if len(phone) > 8 else mask_tail(phone)


def mask_destination(dest: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Mask account numbers / phones in a payout.destination dict (for API responses)."""
    if not dest:
        return dest
    out = dict(dest)
    if out.get("account_number"):
        out["account_number"] = mask_tail(str(out["account_number"]))
    if out.get("phone"):
        out["phone"] = mask_phone(str(out["phone"]))
    return out


def bank_display_name(code: Optional[EthiopianBankEnum]) -> Optional[str]:
    return ETHIOPIAN_BANK_NAMES.get(code) if code else None


# ---------------------------------------------------------------------------
# Validation of account details (shared by saved accounts and CS overrides)
# ---------------------------------------------------------------------------
def validate_details(
    method: PayoutMethodEnum,
    account_holder_name: Optional[str],
    bank_code: Optional[EthiopianBankEnum],
    account_number: Optional[str],
    phone: Optional[str],
) -> Dict[str, Any]:
    """Normalised fields or 400. Bank: bank_code + account_number. Wallets: phone."""
    if method not in PAYOUT_ACCOUNT_METHODS:
        raise _err(status.HTTP_400_BAD_REQUEST, f"Method {method.value} cannot be a payout account",
                   "PAYOUT_ACCOUNT_METHOD_INVALID")
    name = (account_holder_name or "").strip()
    if len(name) < 2:
        raise _err(status.HTTP_400_BAD_REQUEST, "Account holder name is required", "PAYOUT_ACCOUNT_NAME_REQUIRED")
    out: Dict[str, Any] = {"method": method, "account_holder_name": name[:255],
                           "bank_code": None, "bank_name": None, "account_number": None, "phone": None}
    if method == PayoutMethodEnum.BANK_TRANSFER:
        if bank_code is None:
            raise _err(status.HTTP_400_BAD_REQUEST, "bank_code is required for bank transfers",
                       "PAYOUT_ACCOUNT_BANK_REQUIRED")
        number = normalize_account_number(account_number)
        if number is None:
            raise _err(status.HTTP_400_BAD_REQUEST, "Account number must be 6-20 digits",
                       "PAYOUT_ACCOUNT_NUMBER_INVALID")
        out.update(bank_code=bank_code, bank_name=bank_display_name(bank_code), account_number=number)
        if phone:
            out["phone"] = normalize_phone(phone)
    else:
        normalized = normalize_phone(phone)
        if normalized is None:
            raise _err(status.HTTP_400_BAD_REQUEST, "A valid Ethiopian mobile number is required",
                       "PAYOUT_ACCOUNT_PHONE_INVALID")
        if method == PayoutMethodEnum.TELEBIRR and not normalized.startswith("2519"):
            raise _err(status.HTTP_400_BAD_REQUEST, "Telebirr needs an Ethio Telecom (09) number",
                       "PAYOUT_ACCOUNT_PHONE_INVALID")
        out["phone"] = normalized
    return out


# ---------------------------------------------------------------------------
# Account lifecycle
# ---------------------------------------------------------------------------
def _lock_account(db: Session, account_id: int, organization_id: Optional[int] = None) -> PayoutAccount:
    stmt = (
        select(PayoutAccount)
        .where(PayoutAccount.id == account_id, PayoutAccount.deleted.is_(False))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if organization_id is not None:
        stmt = stmt.where(PayoutAccount.organization_id == organization_id)
    account = db.scalars(stmt).one_or_none()
    if account is None:  # same 404 for "missing" and "not yours"
        raise _err(status.HTTP_404_NOT_FOUND, "Payout account not found", "PAYOUT_ACCOUNT_NOT_FOUND")
    return account


def _lock_org_accounts(db: Session, organization_id: int) -> List[PayoutAccount]:
    return list(db.scalars(
        select(PayoutAccount)
        .where(PayoutAccount.organization_id == organization_id, PayoutAccount.deleted.is_(False))
        .order_by(PayoutAccount.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all())


def create_account(
    db: Session,
    organization_id: int,
    method: PayoutMethodEnum,
    account_holder_name: str,
    bank_code: Optional[EthiopianBankEnum],
    account_number: Optional[str],
    phone: Optional[str],
    user_id: Optional[int],
    role: Optional[str],
) -> PayoutAccount:
    org = db.get(Organization, organization_id)
    if org is None or org.deleted or org.type != OrganizationTypeEnum.TRANSPORTER:
        raise _err(status.HTTP_404_NOT_FOUND, "Transporter not found", "TRANSPORTER_NOT_FOUND")
    fields = validate_details(method, account_holder_name, bank_code, account_number, phone)

    existing = _lock_org_accounts(db, organization_id)  # serialises adds per organization
    for acc in existing:
        if acc.status == PayoutAccountStatusEnum.DISABLED or acc.method != method:
            continue
        same = (acc.bank_code == fields["bank_code"] and acc.account_number == fields["account_number"]) \
            if method == PayoutMethodEnum.BANK_TRANSFER else acc.phone == fields["phone"]
        if same:
            raise _err(status.HTTP_409_CONFLICT, f"This account already exists (id {acc.id})",
                       "PAYOUT_ACCOUNT_DUPLICATE")

    number = fields["account_number"]
    account = PayoutAccount(
        organization_id=organization_id,
        method=method,
        bank_code=fields["bank_code"],
        bank_name=fields["bank_name"],
        account_number=number,
        account_last4=(number[-4:] if number else (fields["phone"] or "")[-4:] or None),
        account_holder_name=fields["account_holder_name"],
        phone=fields["phone"],
        is_default=False,
        status=PayoutAccountStatusEnum.PENDING_VERIFICATION,
        created_by_user_id=user_id,
        created_by_role=role,
    )
    db.add(account)
    db.flush()
    return account


def verify_account(db: Session, account_id: int, verifier_user_id: Optional[int],
                   note: Optional[str] = None) -> PayoutAccount:
    account = _lock_account(db, account_id)
    if account.status != PayoutAccountStatusEnum.PENDING_VERIFICATION:
        raise _err(status.HTTP_409_CONFLICT, f"Payout account {account_id} is {account.status.value}",
                   "PAYOUT_ACCOUNT_NOT_PENDING")
    if verifier_user_id is None:
        raise _err(status.HTTP_403_FORBIDDEN, "Verifier unknown", "FOUR_EYES_VIOLATION")
    # Four-eyes: whoever created the account (CS on behalf of a transporter) cannot verify it
    if account.created_by_user_id is not None and account.created_by_user_id == verifier_user_id:
        raise _err(status.HTTP_403_FORBIDDEN, "An account must be verified by a different CS user than the one "
                   "who created it", "FOUR_EYES_VIOLATION")
    accounts = _lock_org_accounts(db, account.organization_id)
    account.status = PayoutAccountStatusEnum.VERIFIED
    account.verified_by_user_id = verifier_user_id
    account.verified_at = utcnow()
    account.verification_note = (note or None) and note[:500]
    if not any(a.is_default for a in accounts if a.id != account.id):
        account.is_default = True
    db.flush()
    return account


def disable_account(db: Session, account_id: int, user_id: Optional[int], reason: Optional[str],
                    organization_id: Optional[int] = None) -> PayoutAccount:
    """organization_id set = transporter call (own accounts only). Pending payouts to it will fail on submit."""
    account = _lock_account(db, account_id, organization_id)
    if account.status == PayoutAccountStatusEnum.DISABLED:
        return account
    account.status = PayoutAccountStatusEnum.DISABLED
    account.is_default = False
    account.disabled_by_user_id = user_id
    account.disabled_at = utcnow()
    account.disabled_reason = (reason or None) and reason[:500]
    db.flush()
    return account


def set_default_account(db: Session, account_id: int, organization_id: int) -> PayoutAccount:
    accounts = _lock_org_accounts(db, organization_id)
    target = next((a for a in accounts if a.id == account_id), None)
    if target is None:
        raise _err(status.HTTP_404_NOT_FOUND, "Payout account not found", "PAYOUT_ACCOUNT_NOT_FOUND")
    if target.status != PayoutAccountStatusEnum.VERIFIED:
        raise _err(status.HTTP_409_CONFLICT, "Only a verified account can be the default",
                   "PAYOUT_ACCOUNT_NOT_VERIFIED")
    for a in accounts:
        if a.is_default and a.id != target.id:
            a.is_default = False
    db.flush()  # clear the old default first: the partial unique index allows only one
    target.is_default = True
    db.flush()
    return target


# ---------------------------------------------------------------------------
# Payout destination resolution
# ---------------------------------------------------------------------------
def default_verified_account(db: Session, organization_id: int) -> Optional[PayoutAccount]:
    return db.scalars(select(PayoutAccount).where(
        PayoutAccount.organization_id == organization_id,
        PayoutAccount.deleted.is_(False),
        PayoutAccount.status == PayoutAccountStatusEnum.VERIFIED,
        PayoutAccount.is_default.is_(True),
    )).first()


def resolve_payout_account(
    db: Session, organization_id: int, method: Optional[PayoutMethodEnum], account_id: Optional[int] = None
) -> PayoutAccount:
    """
    The VERIFIED account a payout goes to: the given account_id, else the default account (when its
    method matches or no method is given), else the newest verified account of that method.
    """
    if account_id is not None:
        account = db.scalars(select(PayoutAccount).where(
            PayoutAccount.id == account_id, PayoutAccount.organization_id == organization_id,
            PayoutAccount.deleted.is_(False))).one_or_none()
        if account is None:
            raise _err(status.HTTP_404_NOT_FOUND, f"Payout account {account_id} not found for transporter "
                       f"{organization_id}", "PAYOUT_ACCOUNT_NOT_FOUND")
        if account.status != PayoutAccountStatusEnum.VERIFIED:
            raise _err(status.HTTP_409_CONFLICT, f"Payout account {account_id} is {account.status.value}",
                       "PAYOUT_ACCOUNT_NOT_VERIFIED")
        if method is not None and account.method != method:
            raise _err(status.HTTP_400_BAD_REQUEST, f"Payout account {account_id} is {account.method.value}, "
                       f"not {method.value}", "PAYOUT_ACCOUNT_METHOD_MISMATCH")
        return account
    default = default_verified_account(db, organization_id)
    if default is not None and (method is None or default.method == method):
        return default
    if method is not None:
        other = db.scalars(select(PayoutAccount).where(
            PayoutAccount.organization_id == organization_id,
            PayoutAccount.deleted.is_(False),
            PayoutAccount.status == PayoutAccountStatusEnum.VERIFIED,
            PayoutAccount.method == method,
        ).order_by(PayoutAccount.verified_at.desc(), PayoutAccount.id.desc())).first()
        if other is not None:
            return other
    what = f"verified {method.value} " if method is not None else "verified default "
    raise _err(status.HTTP_409_CONFLICT, f"Transporter {organization_id} has no {what}payout account",
               "PAYOUT_ACCOUNT_MISSING")


def account_snapshot(account: PayoutAccount) -> Dict[str, Any]:
    """Masked copy stored in payout.destination (full details stay on the account row only)."""
    return {
        "source": "payout_account",
        "payout_account_id": account.id,
        "method": account.method.value,
        "bank_code": account.bank_code.value if account.bank_code else None,
        "bank_name": account.bank_name,
        "account_holder_name": account.account_holder_name,
        "account_number_masked": mask_account_number(account.account_last4) if account.account_number else None,
        "phone_masked": mask_phone(account.phone),
    }


def override_destination(method: PayoutMethodEnum, raw: Dict[str, Any]) -> Dict[str, Any]:
    """Validated CS override (stored in full in payout.destination; masked in responses)."""
    bank = raw.get("bank_code")
    try:
        bank_enum = EthiopianBankEnum(str(bank).upper()) if bank else None
    except ValueError:
        raise _err(status.HTTP_400_BAD_REQUEST, f"Unknown bank_code {bank}", "PAYOUT_ACCOUNT_BANK_INVALID")
    f = validate_details(method, raw.get("account_holder_name"), bank_enum, raw.get("account_number"),
                         raw.get("phone"))
    return {
        "source": "cs_override",
        "method": method.value,
        "bank_code": bank_enum.value if bank_enum else None,
        "bank_name": f["bank_name"],
        "account_holder_name": f["account_holder_name"],
        "account_number": f["account_number"],
        "phone": f["phone"],
    }


class DestinationUnavailable(Exception):
    """The payout's account was disabled / unverified after the payout was created."""


def destination_for_payout(db: Session, payout) -> Optional[PayoutDestination]:
    """Full destination for a provider call / bank file. Raises DestinationUnavailable."""
    if payout.payout_account_id:
        account = db.get(PayoutAccount, payout.payout_account_id)
        if account is None or account.deleted or account.status != PayoutAccountStatusEnum.VERIFIED:
            raise DestinationUnavailable("Payout account is no longer verified")
        return PayoutDestination(
            method=account.method,
            account_holder_name=account.account_holder_name,
            account_number=account.account_number,
            bank_code=account.bank_code.value if account.bank_code else None,
            bank_name=account.bank_name,
            phone=account.phone,
        )
    dest = payout.destination or {}
    if dest.get("source") == "cs_override" or dest.get("account_number") or dest.get("phone"):
        return PayoutDestination(
            method=payout.method,
            account_holder_name=dest.get("account_holder_name"),
            account_number=dest.get("account_number"),
            bank_code=dest.get("bank_code"),
            bank_name=dest.get("bank_name"),
            phone=dest.get("phone"),
        )
    return None
