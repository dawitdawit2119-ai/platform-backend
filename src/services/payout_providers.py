"""
Provider-agnostic payout layer.

Status flow:  pending -> processing -> sent | failed
    - manual:     send() leaves the payout PENDING; CS transfers the money outside the system and
                  confirms with `POST /finance/cs/payouts/{id}/mark-sent` (or mark-failed).
    - mock:       instantly SENT (LOCAL/DEV demos; refused in PROD by settlement_service).
    - bank_file:  send() leaves it PENDING ("awaiting batch"); generating a bank batch file moves it to
                  PROCESSING; CS marks it sent with the bank reference after the portal upload.
    - telebirr / cbe_birr (remote APIs): the payout is set PROCESSING and COMMITTED before the HTTP call
                  (payout_rails_service.submit_payout), then the result is applied. Timeouts and 5xx
                  are ambiguous and leave it PROCESSING; reconciliation / signed callbacks resolve it.
                  A PROCESSING or SENT payout is never submitted again.

Idempotency: our payout reference (e.g. "PO-000123") is sent as the provider's merchant order id, so a
retried request can never create a second transfer on a provider that de-duplicates by order id.

Real credentials missing -> a simulated provider ("telebirr_sim", "cbe_birr_sim") in LOCAL/DEV, and a
ProviderConfigurationError in PROD (we never fake a payout in production).

SECURITY: never log account numbers, phone numbers, tokens, keys or signatures. Log the payout
reference and statuses only.

Every detail that must be confirmed against the provider's merchant integration document is marked
`TODO(telebirr-spec)` / `TODO(cbe-birr-spec)`. The structure (token, canonical string, signer, field
map, status map, callback parser) is in place so the confirmed values drop in.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Mapping, Optional, Tuple, Type

import httpx

from src.core.settings.finance_settings import FinanceSettings, finance_settings
from src.domain.enums.finance import PayoutMethodEnum, PayoutStatusEnum


def _log():
    from src.core.app_logging import logger

    return logger


# ---------------------------------------------------------------------------
# Data passed to / returned by providers
# ---------------------------------------------------------------------------
@dataclass
class PayoutDestination:
    """Full (unmasked) destination, resolved from the payout account at send time. Never log it."""

    method: PayoutMethodEnum
    account_holder_name: Optional[str] = None
    account_number: Optional[str] = None
    bank_code: Optional[str] = None
    bank_name: Optional[str] = None
    phone: Optional[str] = None

    def __repr__(self) -> str:  # keep secrets out of tracebacks / debug logs
        return f"PayoutDestination(method={self.method.value}, ...)"


@dataclass
class PayoutResult:
    status: PayoutStatusEnum
    provider_reference: Optional[str] = None
    failure_reason: Optional[str] = None
    provider_status: Optional[str] = None
    # query_status only: False when the provider has no record of our reference
    found: bool = True


@dataclass
class CallbackEvent:
    payout_reference: str
    status: PayoutStatusEnum            # SENT, FAILED or PROCESSING
    nonce: str
    timestamp: Optional[datetime] = None
    provider_reference: Optional[str] = None
    provider_status: Optional[str] = None
    failure_reason: Optional[str] = None


class CallbackVerificationError(Exception):
    """Signature / format problem with a callback. The message is safe to log (no secrets)."""


class ProviderConfigurationError(Exception):
    """Provider not configured (or not allowed in this environment)."""


class ProviderTransportError(Exception):
    """Network error / timeout / 5xx: the request may or may not have been processed (ambiguous)."""


# ---------------------------------------------------------------------------
# Signing (pluggable)
# ---------------------------------------------------------------------------
class Signer:
    def sign(self, message: bytes) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def verify(self, message: bytes, signature: str) -> bool:  # pragma: no cover - interface
        raise NotImplementedError


class HmacSha256Signer(Signer):
    """HMAC-SHA256, hex (default) or base64 output. Verification is constant time."""

    def __init__(self, secret: bytes, output: str = "hex"):
        if not secret:
            raise ProviderConfigurationError("HMAC secret is empty")
        self._secret = secret
        self._output = output

    def _digest(self, message: bytes) -> str:
        mac = hmac.new(self._secret, message, hashlib.sha256).digest()
        return mac.hex() if self._output == "hex" else base64.b64encode(mac).decode("ascii")

    def sign(self, message: bytes) -> str:
        return self._digest(message)

    def verify(self, message: bytes, signature: str) -> bool:
        if not signature:
            return False
        expected = self._digest(message)
        given = signature.strip()
        if self._output == "hex":
            given = given.lower()
        return hmac.compare_digest(expected.encode("ascii"), given.encode("ascii", errors="replace"))


class RsaSha256Signer(Signer):
    """
    RSA with SHA-256, base64 signature. padding="pss" (RSA-PSS, MGF1-SHA256) or "pkcs1v15".
    Sign with our private key; verify with the provider's public key.
    """

    def __init__(self, private_key_pem: Optional[str] = None, public_key_pem: Optional[str] = None,
                 padding: str = "pss", pss_salt_length: Optional[int] = None):
        from cryptography.hazmat.primitives import serialization

        self._padding_name = padding
        self._salt = pss_salt_length
        self._private = (
            serialization.load_pem_private_key(_pem(private_key_pem).encode(), password=None)
            if private_key_pem else None
        )
        self._public = (
            serialization.load_pem_public_key(_pem(public_key_pem).encode()) if public_key_pem else None
        )

    def _padding(self, for_verify: bool):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding

        if self._padding_name == "pkcs1v15":
            return padding.PKCS1v15()
        if self._salt is not None:
            salt = self._salt
        else:
            salt = padding.PSS.AUTO if for_verify else padding.PSS.MAX_LENGTH
        return padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=salt)

    def sign(self, message: bytes) -> str:
        from cryptography.hazmat.primitives import hashes

        if self._private is None:
            raise ProviderConfigurationError("RSA private key not configured")
        return base64.b64encode(self._private.sign(message, self._padding(False), hashes.SHA256())).decode("ascii")

    def verify(self, message: bytes, signature: str) -> bool:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes

        if self._public is None:
            raise ProviderConfigurationError("RSA public key not configured")
        try:
            raw = base64.b64decode(signature, validate=True)
            self._public.verify(raw, message, self._padding(True), hashes.SHA256())
            return True
        except (InvalidSignature, ValueError, TypeError):
            return False


def _pem(value: Optional[str]) -> str:
    """PEMs from env / Secrets Manager often arrive with literal '\\n'."""
    return (value or "").replace("\\n", "\n").strip()


def canonical_kv_string(params: Mapping[str, Any], exclude: Tuple[str, ...] = ("sign", "sign_type"),
                        flatten: Tuple[str, ...] = ("biz_content",)) -> str:
    """
    "k1=v1&k2=v2" sorted by key, skipping `exclude` and empty values; keys of the dicts named in
    `flatten` are merged into the top level (Telebirr C2B convention).
    TODO(telebirr-spec): confirm for B2C - which fields are excluded, whether biz_content is
    flattened, whether empty values are skipped, and whether values are URL-encoded.
    """
    flat: Dict[str, Any] = {}
    for key, value in params.items():
        if key in exclude:
            continue
        if key in flatten and isinstance(value, Mapping):
            for k2, v2 in value.items():
                if k2 not in exclude:
                    flat[k2] = v2
        else:
            flat[key] = value
    parts = []
    for key in sorted(flat):
        value = flat[key]
        if value is None or value == "":
            continue
        if isinstance(value, (dict, list)):
            value = json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False)
        parts.append(f"{key}={value}")
    return "&".join(parts)


def canonical_json(obj: Any) -> bytes:
    return json.dumps(obj, separators=(",", ":"), sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")


def _header(headers: Mapping[str, str], name: str) -> Optional[str]:
    lname = name.lower()
    for k, v in headers.items():
        if k.lower() == lname:
            return v
    return None


def _parse_ts(value: Any) -> Optional[datetime]:
    """Unix seconds / milliseconds or ISO-8601 -> aware datetime; None if absent/invalid."""
    if value in (None, ""):
        return None
    try:
        num = float(value)
        if num > 1e11:  # milliseconds
            num /= 1000.0
        return datetime.fromtimestamp(num, tz=timezone.utc)
    except (TypeError, ValueError):
        pass
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _json_body(body: bytes) -> Dict[str, Any]:
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise CallbackVerificationError("Callback body is not valid JSON")
    if not isinstance(data, dict):
        raise CallbackVerificationError("Callback body must be a JSON object")
    return data


# ---------------------------------------------------------------------------
# Provider interface + simple providers
# ---------------------------------------------------------------------------
class PayoutProvider:
    name: str = "base"
    # Remote providers make network calls: they are submitted outside the DB transaction
    is_remote: bool = False
    supports_status_query: bool = False
    supports_callbacks: bool = False
    # Methods this provider can pay; empty = any
    methods: Tuple[PayoutMethodEnum, ...] = ()

    def send(self, payout, destination: Optional[PayoutDestination] = None) -> PayoutResult:  # pragma: no cover
        raise NotImplementedError

    def query_status(self, payout) -> PayoutResult:
        return PayoutResult(status=PayoutStatusEnum.PROCESSING, provider_status="query_not_supported")

    def parse_callback(self, headers: Mapping[str, str], body: bytes) -> CallbackEvent:
        raise CallbackVerificationError(f"Provider {self.name} does not accept callbacks")


class ManualPayoutProvider(PayoutProvider):
    """CS sends the money outside the system (bank transfer, Telebirr app, cash) and confirms it."""

    name = "manual"

    def send(self, payout, destination: Optional[PayoutDestination] = None) -> PayoutResult:
        return PayoutResult(status=PayoutStatusEnum.PENDING)


class MockPayoutProvider(PayoutProvider):
    """Instantly succeeds. For LOCAL/DEV and demos only."""

    name = "mock"

    def send(self, payout, destination: Optional[PayoutDestination] = None) -> PayoutResult:
        return PayoutResult(
            status=PayoutStatusEnum.SENT,
            provider_reference=f"MOCK-{uuid.uuid4().hex[:12].upper()}",
        )


class BankFilePayoutProvider(PayoutProvider):
    """
    Bank transfers through a batch file uploaded to the debit bank's corporate portal.
    send() only parks the payout; see payout_rails_service.create_bank_batch and payout_bank_file.
    """

    name = "bank_file"
    methods = (PayoutMethodEnum.BANK_TRANSFER,)

    def send(self, payout, destination: Optional[PayoutDestination] = None) -> PayoutResult:
        return PayoutResult(status=PayoutStatusEnum.PENDING, provider_status="awaiting_batch")


# ---------------------------------------------------------------------------
# HTTP base for remote providers
# ---------------------------------------------------------------------------
# Tests (or a custom transport) can install a factory: lambda timeout: httpx.Client(transport=...)
HTTP_CLIENT_FACTORY: Optional[Callable[[float], httpx.Client]] = None


class _HttpPayoutProvider(PayoutProvider):
    is_remote = True
    supports_status_query = True
    supports_callbacks = True
    timeout_seconds: float = 20.0

    def __init__(self, cfg: Optional[FinanceSettings] = None, client: Optional[httpx.Client] = None):
        self.cfg = cfg or finance_settings
        self._client = client

    def _http(self) -> Tuple[httpx.Client, bool]:
        if self._client is not None:
            return self._client, False
        if HTTP_CLIENT_FACTORY is not None:
            return HTTP_CLIENT_FACTORY(self.timeout_seconds), True
        return httpx.Client(timeout=self.timeout_seconds), True

    def _post(self, url: str, body: Dict[str, Any], headers: Dict[str, str]) -> Tuple[int, Dict[str, Any]]:
        """POST JSON. Raises ProviderTransportError on network errors, timeouts and 5xx."""
        client, owned = self._http()
        try:
            resp = client.post(url, content=canonical_json(body), headers={"Content-Type": "application/json", **headers})
        except httpx.HTTPError as exc:
            # Do not include exc text: it can contain the URL / headers
            raise ProviderTransportError(f"{self.name}: {type(exc).__name__}") from None
        finally:
            if owned:
                client.close()
        if resp.status_code >= 500:
            raise ProviderTransportError(f"{self.name}: HTTP {resp.status_code}")
        try:
            data = resp.json()
        except ValueError:
            data = {}
        return resp.status_code, data if isinstance(data, dict) else {"_raw": data}

    @staticmethod
    def order_id(payout) -> str:
        """Our idempotency key / merchant order id. TODO(spec): confirm allowed characters / length."""
        return str(payout.reference)

    def send(self, payout, destination: Optional[PayoutDestination] = None) -> PayoutResult:
        if destination is None:
            return PayoutResult(PayoutStatusEnum.FAILED, failure_reason="No payout destination")
        try:
            return self._send(payout, destination)
        except ProviderTransportError as exc:
            _log().warning(f"payout {payout.reference}: ambiguous provider response ({exc}); left processing")
            return PayoutResult(PayoutStatusEnum.PROCESSING, provider_status="transport_error")

    def query_status(self, payout) -> PayoutResult:
        try:
            return self._query(payout)
        except ProviderTransportError as exc:
            _log().warning(f"payout {payout.reference}: status query failed ({exc})")
            return PayoutResult(PayoutStatusEnum.PROCESSING, provider_status="query_error")

    def _send(self, payout, destination: PayoutDestination) -> PayoutResult:  # pragma: no cover
        raise NotImplementedError

    def _query(self, payout) -> PayoutResult:  # pragma: no cover
        raise NotImplementedError

    @staticmethod
    def _map_status(raw: Any, status_map: Mapping[str, PayoutStatusEnum]) -> PayoutStatusEnum:
        return status_map.get(str(raw or "").strip().upper(), PayoutStatusEnum.PROCESSING)


# ---------------------------------------------------------------------------
# Telebirr B2C (Ethio Telecom)
# ---------------------------------------------------------------------------
class TelebirrSpec:
    """
    Every value here must be confirmed against Ethio Telecom's merchant B2C integration document.
    The defaults follow the public telebirr "Fabric" C2B (H5/in-app) conventions; B2C is a separate
    product and may differ. Override by subclassing or by editing the values once confirmed.
    """

    token_path = "/payment/v1/token"                 # TODO(telebirr-spec)
    payout_path = "/payment/v1/merchant/b2c"         # TODO(telebirr-spec): B2C transfer endpoint
    query_path = "/payment/v1/merchant/b2c/query"    # TODO(telebirr-spec): status query endpoint
    method_payout = "payment.b2c"                    # TODO(telebirr-spec): "method" value for B2C
    method_query = "payment.queryb2c"                # TODO(telebirr-spec)
    version = "1.0"
    sign_type = "SHA256WithRSA"                      # TODO(telebirr-spec): confirm label
    rsa_padding = "pss"                              # TODO(telebirr-spec): C2B samples use PSS; confirm for B2C
    # Request field names (TODO(telebirr-spec) every one)
    f_order_id = "merch_order_id"
    f_amount = "amount"
    f_currency = "trans_currency"
    f_payee = "payee_identifier"                     # recipient MSISDN
    f_payee_type = "payee_identifier_type"
    payee_type_msisdn = "01"                         # TODO(telebirr-spec)
    f_payee_name = "payee_name"
    f_short_code = "short_code"
    f_appid = "appid"
    f_merch_code = "merch_code"
    f_notify_url = "notify_url"
    f_remark = "remark"
    # Response / callback field names
    r_code = "code"                                  # top-level result code
    r_code_ok = ("0", "200")                         # TODO(telebirr-spec)
    r_biz = "biz_content"
    r_order_id = "merch_order_id"
    r_trans_id = "trans_id"                          # Ethio Telecom transaction id
    r_status = "trans_status"
    r_error = "msg"
    r_not_found_codes = ("ORDER_NOT_EXIST",)         # TODO(telebirr-spec)
    cb_timestamp = "timestamp"
    cb_nonce = "nonce_str"
    cb_sign = "sign"
    # Status values -> our status (TODO(telebirr-spec))
    status_map: Dict[str, PayoutStatusEnum] = {
        "SUCCESS": PayoutStatusEnum.SENT,
        "COMPLETED": PayoutStatusEnum.SENT,
        "PAY_SUCCESS": PayoutStatusEnum.SENT,
        "FAILED": PayoutStatusEnum.FAILED,
        "FAIL": PayoutStatusEnum.FAILED,
        "PAY_FAILED": PayoutStatusEnum.FAILED,
        "PROCESSING": PayoutStatusEnum.PROCESSING,
        "PENDING": PayoutStatusEnum.PROCESSING,
        "ACCEPTED": PayoutStatusEnum.PROCESSING,
    }


class TelebirrB2CProvider(_HttpPayoutProvider):
    name = "telebirr"
    methods = (PayoutMethodEnum.TELEBIRR,)
    spec = TelebirrSpec

    def __init__(self, cfg: Optional[FinanceSettings] = None, client: Optional[httpx.Client] = None):
        super().__init__(cfg, client)
        self.timeout_seconds = self.cfg.telebirr_timeout_seconds
        self._token: Optional[str] = None

    @staticmethod
    def is_configured(cfg: FinanceSettings) -> bool:
        return bool(
            cfg.telebirr_base_url and cfg.telebirr_app_id and cfg.telebirr_app_secret.get_secret_value()
            and cfg.telebirr_private_key_pem.get_secret_value() and cfg.telebirr_public_key_pem.get_secret_value()
        )

    def _signer(self) -> RsaSha256Signer:
        return RsaSha256Signer(
            self.cfg.telebirr_private_key_pem.get_secret_value() or None,
            self.cfg.telebirr_public_key_pem.get_secret_value() or None,
            padding=self.spec.rsa_padding,
        )

    def _url(self, path: str) -> str:
        return self.cfg.telebirr_base_url.rstrip("/") + path

    def _fabric_token(self) -> str:
        """TODO(telebirr-spec): token request/response shape and lifetime (cache it if long-lived)."""
        if self._token:
            return self._token
        code, data = self._post(
            self._url(self.spec.token_path),
            {"appSecret": self.cfg.telebirr_app_secret.get_secret_value()},
            {"X-APP-Key": self.cfg.telebirr_app_id},
        )
        token = data.get("token")
        if code >= 400 or not token:
            raise ProviderTransportError(f"telebirr: token request failed (HTTP {code})")
        self._token = str(token)
        return self._token

    def _envelope(self, method: str, biz: Dict[str, Any]) -> Dict[str, Any]:
        req = {
            "timestamp": str(int(time.time())),
            "nonce_str": secrets.token_hex(16),
            "method": method,
            "version": self.spec.version,
            "biz_content": biz,
        }
        req["sign"] = self._signer().sign(canonical_kv_string(req).encode("utf-8"))
        req["sign_type"] = self.spec.sign_type
        return req

    def _headers(self) -> Dict[str, str]:
        return {"X-APP-Key": self.cfg.telebirr_app_id, "Authorization": self._fabric_token()}

    def build_payout_request(self, payout, destination: PayoutDestination) -> Dict[str, Any]:
        s = self.spec
        biz = {
            s.f_appid: self.cfg.telebirr_merchant_app_id,
            s.f_merch_code: self.cfg.telebirr_short_code,
            s.f_short_code: self.cfg.telebirr_short_code,
            s.f_order_id: self.order_id(payout),
            s.f_amount: f"{payout.amount:.2f}",
            s.f_currency: payout.currency or "ETB",
            s.f_payee: destination.phone,
            s.f_payee_type: s.payee_type_msisdn,
            s.f_payee_name: destination.account_holder_name,
            s.f_notify_url: self.cfg.telebirr_callback_url,
            s.f_remark: f"Payout {payout.reference}",
        }
        return self._envelope(s.method_payout, biz)

    def _result_from(self, code: int, data: Dict[str, Any], query: bool) -> PayoutResult:
        s = self.spec
        biz = data.get(s.r_biz) if isinstance(data.get(s.r_biz), dict) else data
        top_code = str(data.get(s.r_code, "")).strip()
        trans_id = biz.get(s.r_trans_id)
        raw_status = biz.get(s.r_status)
        if query and (top_code in s.r_not_found_codes or code == 404):
            return PayoutResult(PayoutStatusEnum.PROCESSING, provider_status="not_found", found=False)
        if code >= 400 or (top_code and top_code not in s.r_code_ok):
            # TODO(telebirr-spec): which error codes guarantee "nothing was transferred"? Until confirmed,
            # only HTTP 4xx on submit (request rejected before processing) is treated as a definite failure.
            if not query and 400 <= code < 500 and code != 409:
                return PayoutResult(PayoutStatusEnum.FAILED, failure_reason=f"telebirr rejected: {top_code or code}",
                                    provider_status=top_code or str(code))
            return PayoutResult(PayoutStatusEnum.PROCESSING, provider_status=top_code or str(code))
        status = self._map_status(raw_status, s.status_map) if raw_status else PayoutStatusEnum.PROCESSING
        reason = str(biz.get(s.r_error) or data.get(s.r_error) or "")[:300] if status == PayoutStatusEnum.FAILED else None
        return PayoutResult(status, provider_reference=str(trans_id) if trans_id else None,
                            provider_status=str(raw_status or top_code or code), failure_reason=reason)

    def _send(self, payout, destination: PayoutDestination) -> PayoutResult:
        if not destination.phone:
            return PayoutResult(PayoutStatusEnum.FAILED, failure_reason="Telebirr payout needs a phone number")
        req = self.build_payout_request(payout, destination)
        code, data = self._post(self._url(self.spec.payout_path), req, self._headers())
        return self._result_from(code, data, query=False)

    def _query(self, payout) -> PayoutResult:
        req = self._envelope(self.spec.method_query, {
            self.spec.f_appid: self.cfg.telebirr_merchant_app_id,
            self.spec.f_merch_code: self.cfg.telebirr_short_code,
            self.spec.f_order_id: self.order_id(payout),
        })
        code, data = self._post(self._url(self.spec.query_path), req, self._headers())
        return self._result_from(code, data, query=True)

    def parse_callback(self, headers: Mapping[str, str], body: bytes) -> CallbackEvent:
        """
        TODO(telebirr-spec): confirm the callback is a JSON body carrying `sign` over the same canonical
        string as requests, signed with Ethio Telecom's private key (we verify with their public key).
        """
        s = self.spec
        data = _json_body(body)
        signature = data.get(s.cb_sign)
        if not signature or not isinstance(signature, str):
            raise CallbackVerificationError("Missing signature")
        if not self._signer().verify(canonical_kv_string(data).encode("utf-8"), signature):
            raise CallbackVerificationError("Invalid signature")
        biz = data.get(s.r_biz) if isinstance(data.get(s.r_biz), dict) else data
        reference = biz.get(s.r_order_id)
        if not reference:
            raise CallbackVerificationError("Missing order id")
        nonce = str(data.get(s.cb_nonce) or "") or hashlib.sha256(body).hexdigest()
        raw_status = biz.get(s.r_status)
        status = self._map_status(raw_status, s.status_map)
        return CallbackEvent(
            payout_reference=str(reference),
            status=status,
            nonce=nonce[:128],
            timestamp=_parse_ts(data.get(s.cb_timestamp)),
            provider_reference=str(biz.get(s.r_trans_id)) if biz.get(s.r_trans_id) else None,
            provider_status=str(raw_status or ""),
            failure_reason=str(biz.get(s.r_error) or "")[:300] or None,
        )


# ---------------------------------------------------------------------------
# CBE Birr (Commercial Bank of Ethiopia wallet)
# ---------------------------------------------------------------------------
class CbeBirrSpec:
    """
    CBE Birr has no public merchant B2C specification. Everything below is a placeholder shape
    (HMAC-SHA256 over "<timestamp>.<nonce>.<canonical JSON body>") so the integration document's real
    values can drop in. TODO(cbe-birr-spec) applies to every attribute.
    """

    payout_path = "/api/v1/disbursements"            # TODO(cbe-birr-spec)
    query_path = "/api/v1/disbursements/{order_id}/status"  # TODO(cbe-birr-spec) (POST with signed body)
    h_merchant = "X-Merchant-Id"
    h_api_key = "X-Api-Key"
    h_timestamp = "X-Timestamp"
    h_nonce = "X-Nonce"
    h_signature = "X-Signature"
    signature_output = "hex"                         # TODO(cbe-birr-spec): hex | base64
    f_order_id = "merchantOrderId"
    f_amount = "amount"
    f_currency = "currency"
    f_msisdn = "msisdn"
    f_name = "beneficiaryName"
    f_callback = "callbackUrl"
    f_narration = "narration"
    r_status = "status"
    r_txn = "transactionId"
    r_error = "message"
    r_not_found = ("NOT_FOUND",)
    status_map: Dict[str, PayoutStatusEnum] = {
        "SUCCESS": PayoutStatusEnum.SENT,
        "COMPLETED": PayoutStatusEnum.SENT,
        "FAILED": PayoutStatusEnum.FAILED,
        "REJECTED": PayoutStatusEnum.FAILED,
        "PENDING": PayoutStatusEnum.PROCESSING,
        "PROCESSING": PayoutStatusEnum.PROCESSING,
    }


class CbeBirrProvider(_HttpPayoutProvider):
    name = "cbe_birr"
    methods = (PayoutMethodEnum.CBE_BIRR,)
    spec = CbeBirrSpec

    def __init__(self, cfg: Optional[FinanceSettings] = None, client: Optional[httpx.Client] = None):
        super().__init__(cfg, client)
        self.timeout_seconds = self.cfg.cbe_birr_timeout_seconds

    @staticmethod
    def is_configured(cfg: FinanceSettings) -> bool:
        return bool(cfg.cbe_birr_base_url and cfg.cbe_birr_merchant_id and cfg.cbe_birr_hmac_secret.get_secret_value())

    def _signer(self) -> HmacSha256Signer:
        return HmacSha256Signer(self.cfg.cbe_birr_hmac_secret.get_secret_value().encode(), self.spec.signature_output)

    @staticmethod
    def signing_string(timestamp: str, nonce: str, body: bytes) -> bytes:
        """TODO(cbe-birr-spec): exact string to sign."""
        return timestamp.encode() + b"." + nonce.encode() + b"." + body

    def _signed_headers(self, body: Dict[str, Any]) -> Dict[str, str]:
        ts, nonce = str(int(time.time())), secrets.token_hex(16)
        s = self.spec
        headers = {
            s.h_merchant: self.cfg.cbe_birr_merchant_id,
            s.h_timestamp: ts,
            s.h_nonce: nonce,
            s.h_signature: self._signer().sign(self.signing_string(ts, nonce, canonical_json(body))),
        }
        api_key = self.cfg.cbe_birr_api_key.get_secret_value()
        if api_key:
            headers[s.h_api_key] = api_key
        return headers

    def _url(self, path: str) -> str:
        return self.cfg.cbe_birr_base_url.rstrip("/") + path

    def build_payout_request(self, payout, destination: PayoutDestination) -> Dict[str, Any]:
        s = self.spec
        return {
            s.f_order_id: self.order_id(payout),
            s.f_amount: f"{payout.amount:.2f}",
            s.f_currency: payout.currency or "ETB",
            s.f_msisdn: destination.phone,
            s.f_name: destination.account_holder_name,
            s.f_callback: self.cfg.cbe_birr_callback_url,
            s.f_narration: f"Payout {payout.reference}",
        }

    def _result_from(self, code: int, data: Dict[str, Any], query: bool) -> PayoutResult:
        s = self.spec
        raw = str(data.get(s.r_status) or "").upper()
        if query and (code == 404 or raw in s.r_not_found):
            return PayoutResult(PayoutStatusEnum.PROCESSING, provider_status="not_found", found=False)
        if code >= 400:
            if not query and code != 409:  # TODO(cbe-birr-spec): which 4xx guarantee no transfer
                return PayoutResult(PayoutStatusEnum.FAILED, failure_reason=f"cbe_birr rejected: HTTP {code}",
                                    provider_status=str(code))
            return PayoutResult(PayoutStatusEnum.PROCESSING, provider_status=str(code))
        status = self._map_status(raw, s.status_map) if raw else PayoutStatusEnum.PROCESSING
        txn = data.get(s.r_txn)
        reason = str(data.get(s.r_error) or "")[:300] if status == PayoutStatusEnum.FAILED else None
        return PayoutResult(status, provider_reference=str(txn) if txn else None,
                            provider_status=raw or str(code), failure_reason=reason)

    def _send(self, payout, destination: PayoutDestination) -> PayoutResult:
        if not destination.phone:
            return PayoutResult(PayoutStatusEnum.FAILED, failure_reason="CBE Birr payout needs a phone number")
        body = self.build_payout_request(payout, destination)
        code, data = self._post(self._url(self.spec.payout_path), body, self._signed_headers(body))
        return self._result_from(code, data, query=False)

    def _query(self, payout) -> PayoutResult:
        order_id = self.order_id(payout)
        body = {self.spec.f_order_id: order_id}
        code, data = self._post(self._url(self.spec.query_path.format(order_id=order_id)), body,
                                self._signed_headers(body))
        return self._result_from(code, data, query=True)

    def parse_callback(self, headers: Mapping[str, str], body: bytes) -> CallbackEvent:
        s = self.spec
        ts = _header(headers, s.h_timestamp)
        nonce = _header(headers, s.h_nonce)
        signature = _header(headers, s.h_signature)
        if not (ts and nonce and signature):
            raise CallbackVerificationError("Missing signature headers")
        if not self._signer().verify(self.signing_string(ts, nonce, body), signature):
            raise CallbackVerificationError("Invalid signature")
        data = _json_body(body)
        reference = data.get(s.f_order_id)
        if not reference:
            raise CallbackVerificationError("Missing order id")
        raw = str(data.get(s.r_status) or "").upper()
        return CallbackEvent(
            payout_reference=str(reference),
            status=self._map_status(raw, s.status_map),
            nonce=nonce[:128],
            timestamp=_parse_ts(ts),
            provider_reference=str(data.get(s.r_txn)) if data.get(s.r_txn) else None,
            provider_status=raw,
            failure_reason=str(data.get(s.r_error) or "")[:300] or None,
        )


# ---------------------------------------------------------------------------
# Simulated remote provider (LOCAL/DEV when credentials are absent)
# ---------------------------------------------------------------------------
class SimulatedRemotePayoutProvider(PayoutProvider):
    """
    Follows the remote flow without network: send -> PROCESSING (deterministic reference derived from
    our payout reference, i.e. idempotent), query -> SENT. Callbacks are HMAC-SHA256 (hex) over
    "<X-Sim-Timestamp>.<body>" with FINANCE_PAYOUT_SIM_CALLBACK_SECRET, nonce in X-Sim-Nonce.
    Body: {"reference": "PO-000123", "status": "SUCCESS|FAILED|PROCESSING", "provider_reference": ..., "reason": ...}
    """

    is_remote = True
    supports_status_query = True
    supports_callbacks = True
    status_map = {"SUCCESS": PayoutStatusEnum.SENT, "FAILED": PayoutStatusEnum.FAILED,
                  "PROCESSING": PayoutStatusEnum.PROCESSING}

    def __init__(self, rail: str, method: PayoutMethodEnum, cfg: Optional[FinanceSettings] = None):
        self.name = f"{rail}_sim"
        self.methods = (method,)
        self.cfg = cfg or finance_settings

    def _ref(self, payout) -> str:
        return "SIM-" + hashlib.sha256(str(payout.reference).encode()).hexdigest()[:12].upper()

    def send(self, payout, destination: Optional[PayoutDestination] = None) -> PayoutResult:
        if destination is None or not (destination.phone or destination.account_number):
            return PayoutResult(PayoutStatusEnum.FAILED, failure_reason="No payout destination")
        return PayoutResult(PayoutStatusEnum.PROCESSING, provider_reference=self._ref(payout), provider_status="ACCEPTED")

    def query_status(self, payout) -> PayoutResult:
        return PayoutResult(PayoutStatusEnum.SENT, provider_reference=self._ref(payout), provider_status="SUCCESS")

    def signer(self) -> HmacSha256Signer:
        return HmacSha256Signer(self.cfg.payout_sim_callback_secret.get_secret_value().encode())

    def parse_callback(self, headers: Mapping[str, str], body: bytes) -> CallbackEvent:
        ts = _header(headers, "X-Sim-Timestamp")
        nonce = _header(headers, "X-Sim-Nonce")
        signature = _header(headers, "X-Sim-Signature")
        if not (ts and nonce and signature):
            raise CallbackVerificationError("Missing signature headers")
        if not self.signer().verify(ts.encode() + b"." + body, signature):
            raise CallbackVerificationError("Invalid signature")
        data = _json_body(body)
        if not data.get("reference"):
            raise CallbackVerificationError("Missing reference")
        raw = str(data.get("status") or "").upper()
        return CallbackEvent(
            payout_reference=str(data["reference"]),
            status=self.status_map.get(raw, PayoutStatusEnum.PROCESSING),
            nonce=nonce[:128],
            timestamp=_parse_ts(ts),
            provider_reference=data.get("provider_reference"),
            provider_status=raw,
            failure_reason=(str(data.get("reason"))[:300] if data.get("reason") else None),
        )


# ---------------------------------------------------------------------------
# Registry / factory
# ---------------------------------------------------------------------------
_SIMPLE: Dict[str, Type[PayoutProvider]] = {
    ManualPayoutProvider.name: ManualPayoutProvider,
    MockPayoutProvider.name: MockPayoutProvider,
    BankFilePayoutProvider.name: BankFilePayoutProvider,
}
_REMOTE = {
    "telebirr": (TelebirrB2CProvider, PayoutMethodEnum.TELEBIRR),
    "cbe_birr": (CbeBirrProvider, PayoutMethodEnum.CBE_BIRR),
}
KNOWN_PROVIDERS = tuple(_SIMPLE) + tuple(_REMOTE) + tuple(f"{n}_sim" for n in _REMOTE)


def _is_prod() -> bool:
    from src.core.settings.env import Environment
    from src.core.settings.settings import settings

    return settings.env == Environment.PROD


def _method_default(method: PayoutMethodEnum, cfg: FinanceSettings) -> str:
    per_method = {
        PayoutMethodEnum.BANK_TRANSFER: cfg.payout_provider_bank_transfer,
        PayoutMethodEnum.TELEBIRR: cfg.payout_provider_telebirr,
        PayoutMethodEnum.CBE_BIRR: cfg.payout_provider_cbe_birr,
    }.get(method) or ""
    return per_method or cfg.payout_provider or "manual"


def get_provider_by_name(name: str, cfg: Optional[FinanceSettings] = None,
                         client: Optional[httpx.Client] = None) -> PayoutProvider:
    """
    Provider instance for a stored `payout.provider` / webhook path name. Remote names without
    credentials resolve to the simulator outside PROD; in PROD they (and *_sim) raise.
    """
    cfg = cfg or finance_settings
    name = (name or "").lower()
    if name == MockPayoutProvider.name and _is_prod():
        raise ProviderConfigurationError("Mock payouts are disabled in production")
    if name in _SIMPLE:
        return _SIMPLE[name]()
    if name.endswith("_sim") and name[:-4] in _REMOTE:
        if _is_prod():
            raise ProviderConfigurationError("Simulated payout providers are disabled in production")
        return SimulatedRemotePayoutProvider(name[:-4], _REMOTE[name[:-4]][1], cfg)
    if name in _REMOTE:
        cls, method = _REMOTE[name]
        if cls.is_configured(cfg):
            return cls(cfg, client)
        if _is_prod():
            raise ProviderConfigurationError(f"Payout provider {name} is not configured")
        return SimulatedRemotePayoutProvider(name, method, cfg)
    raise ProviderConfigurationError(f"Unknown payout provider '{name}'")


def get_payout_provider(method: PayoutMethodEnum, provider_name: Optional[str] = None,
                        cfg: Optional[FinanceSettings] = None) -> PayoutProvider:
    """
    Method MOCK always uses the mock provider and CASH the manual one. Otherwise the explicit
    provider name, else FINANCE_PAYOUT_PROVIDER_<METHOD>, else FINANCE_PAYOUT_PROVIDER (default
    manual). The provider must support the method.
    """
    cfg = cfg or finance_settings
    if method == PayoutMethodEnum.MOCK:
        return MockPayoutProvider()
    if method == PayoutMethodEnum.CASH:
        return ManualPayoutProvider()
    provider = get_provider_by_name(provider_name or _method_default(method, cfg), cfg)
    if provider.methods and method not in provider.methods:
        raise ProviderConfigurationError(f"Provider {provider.name} cannot pay by {method.value}")
    return provider
