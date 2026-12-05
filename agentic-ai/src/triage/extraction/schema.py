"""Provider-neutral (canonical) invoice model + value normalisers.

Every engine, whatever it is, produces an InvoiceExtraction. Only converter.py knows
how to turn that into the format the triage pipeline consumes."""

from __future__ import annotations

import re
from typing import Any, Optional, Union

from dateutil import parser as _dateparser
from pydantic import BaseModel, Field

EXTRA_HEADER_FIELDS = (
    "supply_date",
    "payment_terms",
    "payment_method",
    "reference_invoice_number",
    "supplier_address",
    "supplier_vat_number",
    "supplier_registration_number",
    "company_address",
    "customer_number",
    "company_vat_number",
    "bank_name",
    "iban",
    "bank_account",
    "bank_key",
    "service_entry_sheet",
    "tax_rate",
    "discount_amount",
    "shipping_amount",
)

HEADER_FIELDS = (
    "invoice_number",
    "invoice_date",
    "due_date",
    "supplier_name",
    "company_name",
    "company_code",
    "vendor_number",
    "po_number",
    "currency",
    "net_amount",
    "tax_amount",
    "total_amount",
)
AMOUNT_FIELDS = ("net_amount", "tax_amount", "total_amount")
DATE_FIELDS = ("invoice_date", "due_date")


class FieldValue(BaseModel):
    value: Optional[Union[float, str]] = None
    confidence: Optional[float] = None  # None = model did not report a score
    page: Optional[int] = None
    box: Optional[tuple[float, float, float, float]] = None
    basis: str = "native"


class LineItem(BaseModel):
    description: Optional[str] = None
    quantity: Optional[float] = None
    unit: Optional[str] = None
    unit_price: Optional[float] = None
    tax_rate: Optional[float] = None
    tax_amount: Optional[float] = None
    total_amount: Optional[float] = None
    po_number: Optional[str] = None
    item_number: Optional[str] = None
    gl_account: Optional[str] = None
    cost_center: Optional[str] = None
    tax_code: Optional[str] = None
    confidence: Optional[float] = None


class InvoiceExtraction(BaseModel):
    header: dict[str, FieldValue] = Field(default_factory=dict)
    line_items: list[LineItem] = Field(default_factory=list)


# ── normalisers ────────────────────────────────────────────────────────────
def to_number(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool) or v == "":
        return None
    if isinstance(v, (int, float)):
        return round(float(v), 6)
    s = re.sub(r"[^\d,.\-]", "", str(v))
    if not s or s in {"-", ".", ","}:
        return None
    if "," in s and "." in s:
        s = (
            s.replace(".", "").replace(",", ".")
            if s.rfind(",") > s.rfind(".")
            else s.replace(",", "")
        )
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = s.replace(",", "") if len(tail) == 3 else head.replace(",", "") + "." + tail
    try:
        return round(float(s), 6)
    except ValueError:
        return None


def to_date(v: Any) -> Optional[str]:
    if not v:
        return None
    try:
        return _dateparser.parse(str(v).strip()).date().isoformat()
    except (ValueError, OverflowError):
        return None


def to_text(v: Any) -> Optional[str]:
    if v is None:
        return None
    s = str(v).strip()
    return s or None
