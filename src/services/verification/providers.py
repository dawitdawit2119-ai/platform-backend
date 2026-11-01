"""
External lookup providers (OFF by default). Called only from the run_document_checks job.

Bank receipt lookup  (VERIFICATION_BANK_LOOKUP_PROVIDER = none | http_proxy)
    POST {VERIFICATION_BANK_LOOKUP_PROXY_URL}
    body    {"bank", "reference_id", "amount", "account_suffix", "paid_on"}
    expects {"found": bool, "amount": number?, "paid_on": "YYYY-MM-DD"?, "status": str?, "error": str?}

Carrier BL lookup    (VERIFICATION_CARRIER_LOOKUP_PROVIDER = none | http)
    GET {VERIFICATION_CARRIER_LOOKUP_URL}?bl_number=...
    expects {"found": bool, "container_numbers": [str]?, "vessel_name": str?, "error": str?}

`none` -> check skipped. Timeouts / HTTP errors / malformed answers -> `warn` with the error.
Lookups never block an upload.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, Optional

import httpx

from src.services.verification import checks as C


def _cfg():
    from src.core.settings.verification_settings import verification_settings

    return verification_settings


def _short(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {str(exc)[:200]}"


def _headers(api_key: Optional[str]) -> Dict[str, str]:
    return {"X-API-Key": api_key} if api_key else {}


async def bank_lookup(fields: Dict[str, Any], expected_total: Optional[Decimal]) -> Dict[str, Any]:
    cfg = _cfg()
    provider = (cfg.bank_lookup_provider or "none").lower()
    if provider == "none":
        return C.skipped(C.EXTERNAL_BANK_LOOKUP, "Bank lookup is disabled", provider="none")
    if provider != "http_proxy":
        return C.result(C.EXTERNAL_BANK_LOOKUP, C.WARN, f"Unknown bank lookup provider '{provider}'", provider=provider)
    if not cfg.bank_lookup_proxy_url:
        return C.result(C.EXTERNAL_BANK_LOOKUP, C.WARN, "Bank lookup proxy URL is not configured", provider=provider)

    reference = fields.get("reference_id")
    bank = fields.get("bank")
    if not reference or not bank:
        return C.skipped(C.EXTERNAL_BANK_LOOKUP, "Reference and bank are needed for the lookup", provider=provider)
    if bank == "cbe" and not fields.get("account_suffix"):
        return C.skipped(C.EXTERNAL_BANK_LOOKUP, "CBE lookup needs the last 8 digits of the account",
                         provider=provider)
    if bank == "other":
        return C.skipped(C.EXTERNAL_BANK_LOOKUP, "No lookup available for this bank", provider=provider)

    paid_on = fields.get("paid_on")
    body = {
        "bank": bank,
        "reference_id": str(reference),
        "amount": float(fields["amount"]) if fields.get("amount") is not None else None,
        "account_suffix": fields.get("account_suffix"),
        "paid_on": paid_on.isoformat() if hasattr(paid_on, "isoformat") else paid_on,
    }
    try:
        async with httpx.AsyncClient(timeout=cfg.lookup_timeout_seconds) as client:
            resp = await client.post(cfg.bank_lookup_proxy_url, json=body, headers=_headers(cfg.bank_lookup_api_key))
            resp.raise_for_status()
            data = resp.json()
        if not isinstance(data, dict):
            raise ValueError("response is not a JSON object")
    except Exception as exc:  # noqa: BLE001 - every failure is a warn, never an error
        return C.result(C.EXTERNAL_BANK_LOOKUP, C.WARN, "Bank lookup failed", provider=provider, error=_short(exc))

    if data.get("error") and not data.get("found"):
        return C.result(C.EXTERNAL_BANK_LOOKUP, C.WARN, "Bank lookup failed", provider=provider,
                        error=str(data.get("error"))[:200])
    if not data.get("found"):
        return C.result(C.EXTERNAL_BANK_LOOKUP, C.FAIL, "The bank has no transaction with this reference",
                        provider=provider)
    details: Dict[str, Any] = {"provider": provider, "found": True}
    bank_amount = C.parse_number(data.get("amount"))
    if bank_amount is not None:
        details["bank_amount"] = float(bank_amount)
        target = expected_total if expected_total is not None else C.parse_number(fields.get("amount"))
        if target is not None and abs(bank_amount - Decimal(target)) > Decimal(str(_cfg().amount_tolerance_etb)):
            return C.result(C.EXTERNAL_BANK_LOOKUP, C.FAIL, "The bank transaction amount does not match", **details)
    if data.get("status"):
        details["bank_status"] = str(data["status"])[:50]
    return C.result(C.EXTERNAL_BANK_LOOKUP, C.PASS, "Transaction found at the bank", **details)


async def carrier_lookup(fields: Dict[str, Any]) -> Dict[str, Any]:
    cfg = _cfg()
    provider = (cfg.carrier_lookup_provider or "none").lower()
    if provider == "none":
        return C.skipped(C.EXTERNAL_CARRIER_LOOKUP, "Carrier lookup is disabled", provider="none")
    if provider != "http":
        return C.result(C.EXTERNAL_CARRIER_LOOKUP, C.WARN, f"Unknown carrier lookup provider '{provider}'",
                        provider=provider)
    if not cfg.carrier_lookup_url:
        return C.result(C.EXTERNAL_CARRIER_LOOKUP, C.WARN, "Carrier lookup URL is not configured", provider=provider)
    bl = fields.get("bl_number")
    if not bl:
        return C.skipped(C.EXTERNAL_CARRIER_LOOKUP, "BL number is needed for the lookup", provider=provider)
    try:
        async with httpx.AsyncClient(timeout=cfg.lookup_timeout_seconds) as client:
            resp = await client.get(cfg.carrier_lookup_url, params={"bl_number": str(bl)},
                                    headers=_headers(cfg.carrier_lookup_api_key))
            resp.raise_for_status()
            data = resp.json()
        if not isinstance(data, dict):
            raise ValueError("response is not a JSON object")
    except Exception as exc:  # noqa: BLE001
        return C.result(C.EXTERNAL_CARRIER_LOOKUP, C.WARN, "Carrier lookup failed", provider=provider, error=_short(exc))

    if data.get("error") and not data.get("found"):
        return C.result(C.EXTERNAL_CARRIER_LOOKUP, C.WARN, "Carrier lookup failed", provider=provider,
                        error=str(data.get("error"))[:200])
    if not data.get("found"):
        return C.result(C.EXTERNAL_CARRIER_LOOKUP, C.FAIL, "The carrier does not know this BL number",
                        provider=provider)
    details: Dict[str, Any] = {"provider": provider, "found": True}
    carrier_containers = C.parse_list(data.get("container_numbers")) or []
    declared = fields.get("container_numbers") or []
    if carrier_containers and declared:
        c = {C.normalize_container_number(x) for x in carrier_containers}
        d = {C.normalize_container_number(x) for x in declared}
        details["missing"] = sorted(c - d)
        details["extra"] = sorted(d - c)
        if c != d:
            return C.result(C.EXTERNAL_CARRIER_LOOKUP, C.FAIL, "Containers differ from the carrier's record", **details)
    if data.get("vessel_name"):
        details["vessel_name"] = str(data["vessel_name"])[:100]
    return C.result(C.EXTERNAL_CARRIER_LOOKUP, C.PASS, "BL found at the carrier", **details)


def pending_placeholder(code: str) -> Dict[str, Any]:
    """Inline placeholder until the background job has run the lookup."""
    return C.skipped(code, "Lookup runs in the background", pending=True)
