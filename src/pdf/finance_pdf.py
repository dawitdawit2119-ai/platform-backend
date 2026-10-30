"""PDF rendering for finance documents (quote, shipper invoice, transporter statement)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional

from fastapi import status

from src.core.exceptions import CustomHTTPException
from src.pdf.renderer import render_pdf


def _render(template: str, title: str, context: Dict[str, Any]) -> bytes:
    ctx = {
        "content": {"type": "INVOICE", "title": title},  # INVOICE selects invoicestyle.css + base header
        "generated_at": datetime.now(timezone.utc).strftime("%d-%b-%Y %H:%M UTC"),
        **context,
    }
    try:
        return render_pdf(template, ctx)
    except RuntimeError as exc:  # WeasyPrint / GTK missing
        raise CustomHTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "PDF generation service unavailable",
            code="PDF_UNAVAILABLE",
        ) from exc


def render_quote_pdf(quote: Dict[str, Any], shipper: Any) -> bytes:
    return _render(
        "finance/quote.html",
        "QUOTATION",
        {
            "q": quote["snapshot"],
            "document_hash": quote["document_hash"],
            "valid_until": quote["valid_until"].strftime("%d-%b-%Y %H:%M UTC"),
            "shipper": shipper,
        },
    )


def render_invoice_pdf(invoice: Any, shipper: Any) -> bytes:
    return _render("finance/shipper_invoice.html", "INVOICE", {"invoice": invoice, "shipper": shipper})


def render_statement_pdf(statement: Any, transporter: Any, date_from: Optional[datetime], date_to: Optional[datetime]) -> bytes:
    return _render(
        "finance/transporter_statement.html",
        "STATEMENT",
        {
            "st": statement,
            "transporter": transporter,
            "date_from": date_from.strftime("%d-%b-%Y") if date_from else "beginning",
            "date_to": date_to.strftime("%d-%b-%Y") if date_to else "today",
        },
    )
