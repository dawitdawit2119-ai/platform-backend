"""
Bank batch files for bank_transfer payouts (uploaded by CS to the debit bank's corporate portal).

Two formats, chosen per batch (default FINANCE_BANK_BATCH_FORMAT):
    csv          - header row + one row per payout (UTF-8, CRLF, CSV-injection safe).
    fixed_width  - H(eader) / D(etail) / T(railer) records, space/zero padded.

TODO(bank-spec): every portal has its own template. Confirm with the debit bank (CBE / Awash / ...):
column order and names, whether a header row is allowed, beneficiary bank identifier (our internal
EthiopianBankEnum code vs. SWIFT / EthSwitch participant code), amount format (decimal vs. cents),
date format, character set (ASCII-only? Ge'ez names?), record widths and line endings. The layouts
below are defined as data (CSV_COLUMNS, FIXED_WIDTH_*) so the confirmed template drops in.

Pure functions: no DB, no I/O. The same input always produces byte-identical output.
"""
from __future__ import annotations

import csv
import hashlib
import io
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Callable, List, Optional, Sequence, Tuple

from src.domain.enums.finance import BankBatchFormatEnum


@dataclass(frozen=True)
class BankFileRow:
    seq: int
    payout_reference: str
    beneficiary_name: str
    beneficiary_bank_code: str
    beneficiary_bank_name: str
    beneficiary_account: str
    amount: Decimal
    currency: str
    narration: str

    def __repr__(self) -> str:  # never print account numbers
        return f"BankFileRow(seq={self.seq}, ref={self.payout_reference}, amount={self.amount})"


@dataclass(frozen=True)
class BankFileHeader:
    batch_reference: str
    generated_at: datetime
    debit_account: str = ""
    debit_bank: str = ""
    currency: str = "ETB"


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------
CSV_COLUMNS: Sequence[Tuple[str, Callable[[BankFileRow], str]]] = (
    ("seq", lambda r: str(r.seq)),
    ("payout_reference", lambda r: r.payout_reference),
    ("beneficiary_name", lambda r: r.beneficiary_name),
    ("beneficiary_bank_code", lambda r: r.beneficiary_bank_code),
    ("beneficiary_bank_name", lambda r: r.beneficiary_bank_name),
    ("beneficiary_account", lambda r: r.beneficiary_account),
    ("amount", lambda r: f"{r.amount:.2f}"),
    ("currency", lambda r: r.currency),
    ("narration", lambda r: r.narration),
)

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe(value: str) -> str:
    """Neutralise spreadsheet formula injection (names / narration typed by users)."""
    value = (value or "").replace("\r", " ").replace("\n", " ")
    return "'" + value if value.startswith(_FORMULA_PREFIXES) else value


def render_csv(header: BankFileHeader, rows: Sequence[BankFileRow]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow([name for name, _ in CSV_COLUMNS])
    for row in rows:
        writer.writerow([_csv_safe(fn(row)) for _, fn in CSV_COLUMNS])
    return buf.getvalue().encode("utf-8")


# ---------------------------------------------------------------------------
# Fixed width
# ---------------------------------------------------------------------------
# (field, width, align "L"/"R", pad char)
FIXED_WIDTH_HEADER = (("record_type", 1, "L", " "), ("batch_reference", 20, "L", " "), ("date", 8, "L", " "),
                      ("debit_bank", 10, "L", " "), ("debit_account", 20, "L", " "), ("count", 6, "R", "0"),
                      ("total_cents", 15, "R", "0"), ("currency", 3, "L", " "))
FIXED_WIDTH_DETAIL = (("record_type", 1, "L", " "), ("seq", 6, "R", "0"), ("payout_reference", 20, "L", " "),
                      ("beneficiary_account", 20, "L", " "), ("beneficiary_bank_code", 20, "L", " "),
                      ("beneficiary_name", 35, "L", " "), ("amount_cents", 15, "R", "0"),
                      ("narration", 30, "L", " "))
FIXED_WIDTH_TRAILER = (("record_type", 1, "L", " "), ("count", 6, "R", "0"), ("total_cents", 15, "R", "0"))


def _ascii(value: str) -> str:
    """TODO(bank-spec): confirm charset. Strips accents; non-Latin characters become '?'."""
    norm = unicodedata.normalize("NFKD", value or "")
    return "".join(ch if 32 <= ord(ch) < 127 else ("" if unicodedata.combining(ch) else "?") for ch in norm)


def _field(value: str, width: int, align: str, pad: str) -> str:
    value = _ascii(str(value))[:width]
    return value.rjust(width, pad) if align == "R" else value.ljust(width, pad)


def _record(layout, values: dict) -> str:
    return "".join(_field(values.get(name, ""), width, align, pad) for name, width, align, pad in layout)


def _cents(amount: Decimal) -> str:
    return str(int((Decimal(amount) * 100).to_integral_value()))


def render_fixed_width(header: BankFileHeader, rows: Sequence[BankFileRow]) -> bytes:
    total = sum((Decimal(r.amount) for r in rows), Decimal("0"))
    lines: List[str] = [_record(FIXED_WIDTH_HEADER, {
        "record_type": "H",
        "batch_reference": header.batch_reference,
        "date": header.generated_at.strftime("%Y%m%d"),
        "debit_bank": header.debit_bank,
        "debit_account": header.debit_account,
        "count": str(len(rows)),
        "total_cents": _cents(total),
        "currency": header.currency,
    })]
    for r in rows:
        lines.append(_record(FIXED_WIDTH_DETAIL, {
            "record_type": "D",
            "seq": str(r.seq),
            "payout_reference": r.payout_reference,
            "beneficiary_account": r.beneficiary_account,
            "beneficiary_bank_code": r.beneficiary_bank_code,
            "beneficiary_name": r.beneficiary_name,
            "amount_cents": _cents(r.amount),
            "narration": r.narration,
        }))
    lines.append(_record(FIXED_WIDTH_TRAILER, {"record_type": "T", "count": str(len(rows)), "total_cents": _cents(total)}))
    return ("\r\n".join(lines) + "\r\n").encode("ascii")


def render_bank_file(fmt: BankBatchFormatEnum, header: BankFileHeader,
                     rows: Sequence[BankFileRow]) -> Tuple[bytes, str, str]:
    """(content, media_type, file_extension)."""
    if fmt == BankBatchFormatEnum.FIXED_WIDTH:
        return render_fixed_width(header, rows), "text/plain", "txt"
    return render_csv(header, rows), "text/csv", "csv"


def sha256_hex(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def parse_format(value: Optional[str]) -> BankBatchFormatEnum:
    try:
        return BankBatchFormatEnum((value or "csv").lower())
    except ValueError:
        return BankBatchFormatEnum.CSV
