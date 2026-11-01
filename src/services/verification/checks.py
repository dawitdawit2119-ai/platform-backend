"""
Pure check functions for document verification (no database, no I/O).

Every check returns a dict:
    {"code": str, "status": "pass"|"warn"|"fail"|"skipped", "message": str, "details": {}}

`message` is English; frontends translate by code + status and fall back to message.
Details never name other organizations (callers pass counts / booleans, not names).
"""
from __future__ import annotations

import re
import string
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

PASS = "pass"
WARN = "warn"
FAIL = "fail"
SKIPPED = "skipped"

# --- check codes -------------------------------------------------------------------------
REQUIRED_FIELDS = "required_fields"
EXPIRY_VALID = "expiry_valid"
TIN_FORMAT = "tin_format"
TIN_MATCHES_ORG = "tin_matches_org"
NAME_MATCHES_ORG = "name_matches_org"
NAME_MATCHES_PERSON = "name_matches_person"
LICENCE_UNIQUE = "licence_unique"
CONTAINER_CHECK_DIGIT = "container_check_digit"
CONTAINERS_MATCH_SHIP = "containers_match_ship"
BL_UNIQUE = "bl_unique"
WEIGHTS_MATCH_SHIP = "weights_match_ship"
PLATE_VIN_MATCH_TRUCK = "plate_vin_match_truck"
AMOUNT_MATCHES_PAYMENT = "amount_matches_payment"
REFERENCE_UNIQUE = "reference_unique"
PAYMENT_DATE_PLAUSIBLE = "payment_date_plausible"
FILE_DUPLICATE = "file_duplicate"
EXTERNAL_BANK_LOOKUP = "external_bank_lookup"
EXTERNAL_CARRIER_LOOKUP = "external_carrier_lookup"

EXTERNAL_CHECKS = {EXTERNAL_BANK_LOOKUP, EXTERNAL_CARRIER_LOOKUP}

# "Soft" checks: fuzzy or third-party. A failing soft check still means high risk / review,
# but CS may approve without `override`, and it does not trigger verification_failed_checks.
SOFT_CHECKS = {NAME_MATCHES_ORG, NAME_MATCHES_PERSON} | EXTERNAL_CHECKS

# --- declared fields per doc type ----------------------------------------------------------
# kind: str | date | list | number | bank ; trailing "?" = optional
FIELD_SPECS: Dict[str, Dict[str, str]] = {
    "trade_licence": {"licence_number": "str", "tin": "str", "registered_name": "str", "expiry_date": "date"},
    "authorised_contact_person_company_id": {"id_number": "str", "full_name": "str", "expiry_date": "date?"},
    "driver_id": {"id_number": "str", "full_name": "str", "expiry_date": "date?"},
    "driver_license": {"licence_number": "str", "licence_class": "str", "expiry_date": "date"},
    "libre": {"plate_number": "str", "vin": "str", "owner_name": "str"},
    "bill_of_lading": {
        "bl_number": "str", "container_numbers": "list", "consignee_name": "str",
        "vessel_name": "str?", "port_of_loading": "str?",
    },
    "packing_list": {"container_numbers": "list", "total_gross_weight_kg": "number"},
    "commission_receipt": {
        "reference_id": "str", "amount": "number", "bank": "bank", "account_suffix": "str?", "paid_on": "date",
    },
}

BANKS = ("cbe", "telebirr", "cbe_birr", "awash", "dashen", "abyssinia", "other")

# Checks that must not be `skipped` for a doc type to be auto-approvable (and whose skip makes
# the risk at least medium). Optional context checks (e.g. tin_matches_org when no TIN is on
# file, external lookups when disabled) are deliberately not required.
REQUIRED_CHECKS: Dict[str, Tuple[str, ...]] = {
    "trade_licence": (REQUIRED_FIELDS, EXPIRY_VALID, TIN_FORMAT, NAME_MATCHES_ORG, LICENCE_UNIQUE),
    "authorised_contact_person_company_id": (REQUIRED_FIELDS, NAME_MATCHES_PERSON),
    "driver_id": (REQUIRED_FIELDS, NAME_MATCHES_PERSON),
    "driver_license": (REQUIRED_FIELDS, EXPIRY_VALID, LICENCE_UNIQUE),
    "libre": (REQUIRED_FIELDS, PLATE_VIN_MATCH_TRUCK, NAME_MATCHES_ORG),
    "bill_of_lading": (REQUIRED_FIELDS, CONTAINER_CHECK_DIGIT, CONTAINERS_MATCH_SHIP, BL_UNIQUE, NAME_MATCHES_ORG),
    "packing_list": (REQUIRED_FIELDS, CONTAINER_CHECK_DIGIT, CONTAINERS_MATCH_SHIP, WEIGHTS_MATCH_SHIP),
    "commission_receipt": (REQUIRED_FIELDS, AMOUNT_MATCHES_PAYMENT, REFERENCE_UNIQUE, PAYMENT_DATE_PLAUSIBLE),
    "other": (),
}


def result(code: str, status: str, message: str, **details: Any) -> Dict[str, Any]:
    return {"code": code, "status": status, "message": message, "details": details}


def skipped(code: str, message: str, **details: Any) -> Dict[str, Any]:
    return result(code, SKIPPED, message, **details)


# ===========================================================================================
# Field parsing
# ===========================================================================================
def parse_date(value: Any) -> Optional[date]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def parse_number(value: Any) -> Optional[Decimal]:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        d = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def parse_list(value: Any) -> Optional[List[str]]:
    if value is None:
        return None
    if isinstance(value, str):
        items = [p for p in re.split(r"[,;\s]+", value) if p]
    elif isinstance(value, (list, tuple)):
        items = [str(p).strip() for p in value if p is not None and str(p).strip()]
    else:
        return None
    return items


def parse_fields(doc_type: str, fields: Optional[Dict[str, Any]]) -> Tuple[Dict[str, Any], List[str], Dict[str, str]]:
    """
    -> (values, missing, invalid). `values` holds parsed values for known keys only
    (date -> date, number -> Decimal, list -> list[str], str -> stripped str, bank -> lower str).
    """
    spec = FIELD_SPECS.get(doc_type, {})
    fields = fields or {}
    values: Dict[str, Any] = {}
    missing: List[str] = []
    invalid: Dict[str, str] = {}
    for key, kind in spec.items():
        optional = kind.endswith("?")
        kind = kind.rstrip("?")
        raw = fields.get(key)
        if raw is None or (isinstance(raw, str) and not raw.strip()) or (isinstance(raw, (list, tuple)) and not raw):
            if not optional:
                missing.append(key)
            continue
        if kind == "date":
            parsed = parse_date(raw)
            if parsed is None:
                invalid[key] = "expected a date YYYY-MM-DD"
                continue
        elif kind == "number":
            parsed = parse_number(raw)
            if parsed is None:
                invalid[key] = "expected a number"
                continue
        elif kind == "list":
            parsed = parse_list(raw)
            if not parsed:
                invalid[key] = "expected a list of strings"
                continue
        elif kind == "bank":
            parsed = str(raw).strip().lower()
            if parsed not in BANKS:
                invalid[key] = "expected one of " + ", ".join(BANKS)
                continue
        else:
            if isinstance(raw, (dict, list)):
                invalid[key] = "expected a string"
                continue
            parsed = str(raw).strip()
        values[key] = parsed
    return values, missing, invalid


def has_any_declared(fields: Optional[Dict[str, Any]]) -> bool:
    if not fields:
        return False
    return any(v not in (None, "", [], {}) for v in fields.values())


# ===========================================================================================
# Normalizers
# ===========================================================================================
def normalize_code(value: Any) -> str:
    """Upper-case, letters and digits only (licence / BL / reference / plate numbers)."""
    return re.sub(r"[^A-Za-z0-9]", "", str(value or "")).upper()


_PUNCT_TABLE = str.maketrans({c: " " for c in string.punctuation})
# Longest first; matched as whole words anywhere in the name
COMPANY_SUFFIXES = (
    "private limited company", "private limited co", "share company", "limited company",
    "private limited", "pvt ltd co", "pvt ltd", "p l c", "s c", "plc", "sc", "llc", "ltd",
    "limited", "pvt", "inc", "corp", "corporation", "company", "co",
)
_SUFFIX_RE = re.compile(r"\b(" + "|".join(re.escape(s) for s in COMPANY_SUFFIXES) + r")\b")


def normalize_name(value: Any) -> str:
    s = str(value or "").lower().replace("&", " and ")
    s = s.translate(_PUNCT_TABLE)
    s = " ".join(s.split())
    s = _SUFFIX_RE.sub(" ", s)
    return " ".join(s.split())


def name_match_ratio(a: Any, b: Any) -> float:
    """SequenceMatcher ratio on normalized names; also tries token-sorted order (best wins)."""
    na, nb = normalize_name(a), normalize_name(b)
    if not na or not nb:
        return 0.0
    direct = SequenceMatcher(None, na, nb).ratio()
    sa, sb = " ".join(sorted(na.split())), " ".join(sorted(nb.split()))
    return round(max(direct, SequenceMatcher(None, sa, sb).ratio()), 3)


# ===========================================================================================
# ISO 6346 container numbers
# ===========================================================================================
_CONTAINER_RE = re.compile(r"^[A-Z]{3}[UJZ][0-9]{7}$")


def _iso6346_letter_values() -> Dict[str, int]:
    values: Dict[str, int] = {}
    v = 10
    for ch in string.ascii_uppercase:
        if v % 11 == 0:
            v += 1
        values[ch] = v
        v += 1
    return values


ISO6346_LETTER_VALUES = _iso6346_letter_values()


def normalize_container_number(value: Any) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", str(value or "")).upper()


def iso6346_check_digit(first_ten: str) -> int:
    """Check digit for the first 10 characters (owner code + category + 6-digit serial)."""
    s = first_ten.upper()
    if len(s) != 10:
        raise ValueError("need exactly 10 characters")
    total = 0
    for i, ch in enumerate(s):
        if ch.isdigit():
            val = int(ch)
        elif ch in ISO6346_LETTER_VALUES:
            val = ISO6346_LETTER_VALUES[ch]
        else:
            raise ValueError(f"invalid character {ch!r}")
        total += val * (2 ** i)
    return total % 11 % 10


def container_number_problem(value: Any) -> Optional[str]:
    """None when valid; otherwise "format" or "check_digit"."""
    n = normalize_container_number(value)
    if not _CONTAINER_RE.match(n):
        return "format"
    if iso6346_check_digit(n[:10]) != int(n[10]):
        return "check_digit"
    return None


def is_valid_container_number(value: Any) -> bool:
    return container_number_problem(value) is None


# ===========================================================================================
# VIN / TIN
# ===========================================================================================
_VIN_RE = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")


def is_valid_vin(value: Any) -> bool:
    return bool(_VIN_RE.match(str(value or "").strip().upper()))


def normalize_tin(value: Any) -> str:
    return re.sub(r"[\s-]", "", str(value or ""))


# ===========================================================================================
# Checks
# ===========================================================================================
def check_required_fields(doc_type: str, fields: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if doc_type not in FIELD_SPECS:
        return skipped(REQUIRED_FIELDS, "No declared fields are defined for this document type")
    if not has_any_declared(fields):
        return skipped(REQUIRED_FIELDS, "No declared fields were sent")
    _, missing, invalid = parse_fields(doc_type, fields)
    if missing or invalid:
        parts = []
        if missing:
            parts.append("missing: " + ", ".join(missing))
        if invalid:
            parts.append("invalid: " + ", ".join(sorted(invalid)))
        return result(REQUIRED_FIELDS, FAIL, "Declared fields incomplete (" + "; ".join(parts) + ")",
                      missing=missing, invalid=invalid)
    return result(REQUIRED_FIELDS, PASS, "All required fields were declared")


def check_expiry(expiry: Optional[date], today: date, warn_days: int = 30, optional: bool = False) -> Dict[str, Any]:
    if expiry is None:
        return skipped(EXPIRY_VALID, "No expiry date given" if optional else "Expiry date not declared")
    days_left = (expiry - today).days
    details = {"expiry_date": expiry.isoformat(), "days_left": days_left}
    if days_left < 0:
        return result(EXPIRY_VALID, FAIL, f"Document expired on {expiry.isoformat()}", **details)
    if days_left <= warn_days:
        return result(EXPIRY_VALID, WARN, f"Document expires in {days_left} day(s)", **details)
    return result(EXPIRY_VALID, PASS, "Document is valid", **details)


def check_tin_format(tin: Any) -> Dict[str, Any]:
    if tin in (None, ""):
        return skipped(TIN_FORMAT, "TIN not declared")
    t = normalize_tin(tin)
    if re.fullmatch(r"\d{10}", t):
        return result(TIN_FORMAT, PASS, "TIN has 10 digits")
    return result(TIN_FORMAT, FAIL, "TIN must be exactly 10 digits", length=len(t))


def check_tin_matches_org(tin: Any, tin_on_file: Optional[str]) -> Dict[str, Any]:
    if tin in (None, ""):
        return skipped(TIN_MATCHES_ORG, "TIN not declared")
    if not tin_on_file:
        return skipped(TIN_MATCHES_ORG, "No TIN on file for this organization")
    if normalize_tin(tin) == normalize_tin(tin_on_file):
        return result(TIN_MATCHES_ORG, PASS, "TIN matches the one given at sign-up")
    return result(TIN_MATCHES_ORG, FAIL, "TIN does not match the one given at sign-up",
                  on_file_last4=normalize_tin(tin_on_file)[-4:])


def check_name_match(code: str, declared: Any, references: Sequence[Tuple[str, Optional[str]]],
                     pass_ratio: float = 0.80, warn_ratio: float = 0.60, label: str = "name") -> Dict[str, Any]:
    """
    references: [(kind, name)], e.g. [("organization", "Abc Trading PLC")]. Best ratio wins.
    Only pass the uploader's own organization / driver / users (they appear in details).
    """
    if declared in (None, ""):
        return skipped(code, f"{label.capitalize()} not declared")
    refs = [(k, n) for k, n in references if n and str(n).strip()]
    if not refs:
        return skipped(code, "Nothing on file to compare the name with")
    best_kind, best_name, best = refs[0][0], refs[0][1], -1.0
    for kind, name in refs:
        r = name_match_ratio(declared, name)
        if r > best:
            best_kind, best_name, best = kind, name, r
    details = {"ratio": best, "compared_with": best_kind, "reference_name": best_name}
    if best >= pass_ratio:
        return result(code, PASS, f"{label.capitalize()} matches ({best:.2f})", **details)
    if best >= warn_ratio:
        return result(code, WARN, f"{label.capitalize()} is similar but not the same ({best:.2f})", **details)
    return result(code, FAIL, f"{label.capitalize()} does not match ({best:.2f})", **details)


def check_licence_unique(number: Any, conflicts_other_org: int, conflicts_other_driver: int = 0,
                         driver_record_number: Optional[str] = None) -> Dict[str, Any]:
    if number in (None, ""):
        return skipped(LICENCE_UNIQUE, "Licence number not declared")
    if conflicts_other_org:
        return result(LICENCE_UNIQUE, FAIL, "This licence number is already registered to another organization",
                      other_organization=True)
    if conflicts_other_driver:
        return result(LICENCE_UNIQUE, FAIL, "This licence number is already registered to another driver",
                      other_driver=True)
    if driver_record_number and normalize_code(driver_record_number) != normalize_code(number):
        return result(LICENCE_UNIQUE, WARN, "Licence number differs from the one on the driver record",
                      matches_driver_record=False)
    return result(LICENCE_UNIQUE, PASS, "Licence number is not used elsewhere")


def check_container_digits(containers: Optional[Iterable[Any]]) -> Dict[str, Any]:
    items = list(containers or [])
    if not items:
        return skipped(CONTAINER_CHECK_DIGIT, "No container numbers declared")
    invalid = []
    for c in items:
        problem = container_number_problem(c)
        if problem:
            invalid.append({"container_number": normalize_container_number(c) or str(c), "problem": problem})
    if invalid:
        first = invalid[0]
        what = "has an invalid check digit" if first["problem"] == "check_digit" else "is not a valid container number"
        more = f" (+{len(invalid) - 1} more)" if len(invalid) > 1 else ""
        return result(CONTAINER_CHECK_DIGIT, FAIL, f"Container {first['container_number']} {what}{more}",
                      invalid=invalid, checked=len(items))
    return result(CONTAINER_CHECK_DIGIT, PASS, "All container numbers are valid", checked=len(items))


def check_containers_match(declared: Optional[Iterable[Any]], on_ship: Iterable[Any]) -> Dict[str, Any]:
    d = {normalize_container_number(c) for c in (declared or []) if normalize_container_number(c)}
    s = {normalize_container_number(c) for c in on_ship if normalize_container_number(c)}
    if not d:
        return skipped(CONTAINERS_MATCH_SHIP, "No container numbers declared")
    if not s:
        return result(CONTAINERS_MATCH_SHIP, WARN, "The shipment has no containers yet",
                      missing=[], extra=sorted(d))
    missing, extra = sorted(s - d), sorted(d - s)
    if missing or extra:
        parts = []
        if missing:
            parts.append(f"{len(missing)} on the shipment but not on the document")
        if extra:
            parts.append(f"{len(extra)} on the document but not on the shipment")
        return result(CONTAINERS_MATCH_SHIP, FAIL, "Containers differ: " + "; ".join(parts),
                      missing=missing, extra=extra)
    return result(CONTAINERS_MATCH_SHIP, PASS, "Containers match the shipment", missing=[], extra=[])


def check_bl_unique(bl_number: Any, conflicts_same_org_ship_ids: Sequence[int], conflicts_other_org: int) -> Dict[str, Any]:
    if bl_number in (None, ""):
        return skipped(BL_UNIQUE, "BL number not declared")
    if conflicts_other_org:
        return result(BL_UNIQUE, FAIL, "This BL number is already used on another organization's shipment",
                      other_organization=True)
    if conflicts_same_org_ship_ids:
        return result(BL_UNIQUE, FAIL, "This BL number is already used on another of your shipments",
                      ship_ids=sorted(set(conflicts_same_org_ship_ids)))
    return result(BL_UNIQUE, PASS, "BL number is not used on another shipment")


def check_weights(declared_total: Optional[Decimal], ship_total: Optional[Decimal], tolerance: float = 0.05) -> Dict[str, Any]:
    if declared_total is None:
        return skipped(WEIGHTS_MATCH_SHIP, "Total gross weight not declared")
    if not ship_total:
        return result(WEIGHTS_MATCH_SHIP, WARN, "The shipment's containers have no gross weight yet",
                      declared_kg=float(declared_total), ship_kg=0.0)
    diff = abs(Decimal(declared_total) - Decimal(ship_total)) / Decimal(ship_total)
    details = {"declared_kg": float(declared_total), "ship_kg": float(ship_total), "difference_ratio": round(float(diff), 4)}
    if diff <= Decimal(str(tolerance)):
        return result(WEIGHTS_MATCH_SHIP, PASS, "Total weight matches the containers", **details)
    return result(WEIGHTS_MATCH_SHIP, FAIL,
                  f"Total weight differs from the containers by {float(diff) * 100:.1f}%", **details)


def check_plate_vin(plate: Any, vin: Any, truck_plate: Optional[str], truck_vin: Optional[str]) -> Dict[str, Any]:
    if plate in (None, "") and vin in (None, ""):
        return skipped(PLATE_VIN_MATCH_TRUCK, "Plate number and VIN not declared")
    if truck_plate is None and truck_vin is None:
        return skipped(PLATE_VIN_MATCH_TRUCK, "No truck record to compare with")
    vin_format_ok = is_valid_vin(vin) if vin not in (None, "") else None
    plate_ok = normalize_code(plate) == normalize_code(truck_plate) if plate not in (None, "") else None
    vin_ok = normalize_code(vin) == normalize_code(truck_vin) if vin not in (None, "") else None
    details = {"plate_matches": plate_ok, "vin_matches": vin_ok, "vin_format_valid": vin_format_ok}
    problems = []
    if vin_format_ok is False:
        problems.append("VIN must be 17 characters without I, O or Q")
    if plate_ok is False:
        problems.append("plate number does not match the truck")
    if vin_ok is False:
        problems.append("VIN does not match the truck")
    if problems:
        msg = "; ".join(problems)
        return result(PLATE_VIN_MATCH_TRUCK, FAIL, msg[0].upper() + msg[1:], **details)
    if plate_ok is None or vin_ok is None:
        return result(PLATE_VIN_MATCH_TRUCK, WARN, "Only part of plate / VIN could be compared", **details)
    return result(PLATE_VIN_MATCH_TRUCK, PASS, "Plate number and VIN match the truck", **details)


def check_amount(amount: Optional[Decimal], payment_total: Optional[Decimal], tolerance: float = 1.0) -> Dict[str, Any]:
    if amount is None:
        return skipped(AMOUNT_MATCHES_PAYMENT, "Amount not declared")
    if payment_total is None:
        return skipped(AMOUNT_MATCHES_PAYMENT, "No payment total to compare with")
    diff = abs(Decimal(amount) - Decimal(payment_total))
    details = {"declared": float(amount), "expected": float(payment_total), "difference": float(diff)}
    if diff <= Decimal(str(tolerance)):
        return result(AMOUNT_MATCHES_PAYMENT, PASS, "Amount matches the commission due", **details)
    return result(AMOUNT_MATCHES_PAYMENT, FAIL,
                  f"Amount {float(amount):,.2f} ETB does not match the {float(payment_total):,.2f} ETB due", **details)


def check_reference_unique(reference: Any, conflicts: int) -> Dict[str, Any]:
    if reference in (None, ""):
        return skipped(REFERENCE_UNIQUE, "Reference not declared")
    if conflicts:
        return result(REFERENCE_UNIQUE, FAIL, "This reference is already used on another payment")
    return result(REFERENCE_UNIQUE, PASS, "Reference is not used on another payment")


def check_payment_date(paid_on: Optional[date], today: date, payment_created: Optional[date]) -> Dict[str, Any]:
    if paid_on is None:
        return skipped(PAYMENT_DATE_PLAUSIBLE, "Payment date not declared")
    details = {"paid_on": paid_on.isoformat()}
    if paid_on > today:
        return result(PAYMENT_DATE_PLAUSIBLE, FAIL, "Payment date is in the future", **details)
    if payment_created is not None:
        details["payment_created_on"] = payment_created.isoformat()
        if (payment_created - paid_on).days > 1:
            return result(PAYMENT_DATE_PLAUSIBLE, FAIL, "Payment date is before the commission was billed", **details)
    return result(PAYMENT_DATE_PLAUSIBLE, PASS, "Payment date is plausible", **details)


def check_file_duplicate(sha256: Optional[str], other_org_count: int, same_org_count: int) -> Dict[str, Any]:
    if not sha256:
        return skipped(FILE_DUPLICATE, "File fingerprint not available")
    if other_org_count:
        return result(FILE_DUPLICATE, FAIL, "The same file was uploaded by another organization",
                      other_organization=True)
    if same_org_count:
        return result(FILE_DUPLICATE, WARN, "The same file was already uploaded for another record",
                      same_organization_records=same_org_count)
    return result(FILE_DUPLICATE, PASS, "File has not been uploaded before")


# ===========================================================================================
# Aggregates
# ===========================================================================================
def failed_codes(checks: Iterable[Dict[str, Any]]) -> List[str]:
    return [c["code"] for c in checks or [] if c.get("status") == FAIL]


def hard_failed_codes(checks: Iterable[Dict[str, Any]]) -> List[str]:
    return [c["code"] for c in checks or [] if c.get("status") == FAIL and c.get("code") not in SOFT_CHECKS]


def required_checks_for(doc_type: str) -> Tuple[str, ...]:
    return REQUIRED_CHECKS.get(doc_type, ())


def compute_risk_level(checks: Iterable[Dict[str, Any]], required_codes: Iterable[str]) -> str:
    """high if any fail; medium if any warn or a required check skipped (or missing); else low."""
    checks = list(checks or [])
    required = set(required_codes)
    by_code = {c.get("code"): c.get("status") for c in checks}
    if any(s == FAIL for s in by_code.values()):
        return "high"
    if any(s == WARN for s in by_code.values()):
        return "medium"
    if any(by_code.get(code, SKIPPED) == SKIPPED for code in required):
        return "medium"
    return "low"
