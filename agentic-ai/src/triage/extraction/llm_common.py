"""Shared pieces for LLM-based engines (Gemini, Anthropic, OpenAI, Groq)."""

from __future__ import annotations

import json
import os
import random
import time
from abc import abstractmethod
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, field_validator

from .base import CanonicalEngine, ExtractionError
from .documents import LoadedDocument
from .schema import FieldValue, InvoiceExtraction, LineItem, to_date, to_number, to_text

SYSTEM = (
    "You are an expert accounts-payable data extraction engine. Reply with JSON only."
)
PROMPT = """Extract these fields from the invoice. Use null when a field is not printed on the document.
Never guess, infer or compute a value that is not on the document.

{
  "invoice_number": string,
  "invoice_date": "YYYY-MM-DD",
  "supply_date": "YYYY-MM-DD",              // date goods or services were supplied, if shown separately
  "due_date": "YYYY-MM-DD",
  "payment_terms": string,
  "payment_method": string,                 // e.g. "cash", "bank transfer", "card"
  "reference_invoice_number": string,       // for a credit or debit note: the invoice it refers to
  "supplier_name": string,                  // seller / vendor issuing the invoice
  "supplier_address": string,
  "supplier_vat_number": string,            // seller's VAT or tax registration number
  "supplier_registration_number": string,   // seller's company registration number (e.g. CRN)
  "company_name": string,                   // buyer / bill-to party
  "company_code": string,                   // buyer's SAP company code, only when printed, e.g. "Company Code: 1000"
  "company_address": string,
  "customer_number": string,                // buyer's customer or account number
  "company_vat_number": string,             // buyer's VAT or tax number
  "po_number": string,                      // purchase order number shown at header level
  "vendor_number": string,                  // supplier's SAP vendor number, only when printed, e.g. "Vendor No: 100001"
  "service_entry_sheet": string,            // SAP service entry sheet number, only when printed, e.g. "SES No: 1000001234"
  "bank_name": string,
  "iban": string,
  "bank_account": string,                   // supplier's bank account number, if printed apart from the IBAN
  "bank_key": string,                       // supplier's bank key, SWIFT/BIC or routing code
  "currency": "ISO 4217 code, e.g. EUR, USD, INR",
  "net_amount": number,                     // total before tax
  "tax_amount": number,
  "tax_rate": number,                       // percentage, e.g. 15 for 15%
  "discount_amount": number,
  "shipping_amount": number,
  "total_amount": number,                   // gross amount payable
  "line_items": [ {"item_number": string, "description": string, "po_number": string,
                   "quantity": number, "unit": string, "unit_price": number,
                   "tax_rate": number, "tax_amount": number, "total_amount": number} ],
  "confidence": { "<field name>": number }  // 0 to 1 for each header field above, and one entry "line_items"; how sure you are the value matches the document exactly. Use 0 when the field is not on the document.
Use null for dashes, hyphens or other placeholder characters.
Do not fill payment_terms unless the document states terms in words or numbers, such as "net 30" or "due in 30 days".
Amounts are plain numbers (no currency symbols or thousand separators). Include EVERY line item.
A line item's total_amount is its amount BEFORE tax; when the line shows both, use the taxable (pre-tax) value and put the tax in tax_amount. Keep text exactly as printed, in its original language."""

RETRY_CODES = {429, 500, 502, 503, 504}


def is_transient(e: Exception) -> bool:
    msg = str(e)
    if (
        "PerDay" in msg or "daily" in msg.lower()
    ):  # daily quota gone: retrying is pointless
        return False
    code = (
        getattr(e, "status_code", None)
        or getattr(e, "code", None)
        or getattr(getattr(e, "response", None), "status_code", None)
    )
    name = type(e).__name__
    return (
        code in RETRY_CODES
        or "Timeout" in name
        or "ConnectError" in name
        or "overloaded" in msg
    )


def with_retry(fn, tries: int = 4, base: float = 2.0):
    for i in range(tries):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            if not is_transient(e) or i == tries - 1:
                raise
            time.sleep(base * 2**i + random.random())


# ── response schema ────────────────────────────────────────────────────────
class _LLMLine(BaseModel):
    model_config = ConfigDict(extra="ignore")
    item_number: Optional[str] = None
    description: Optional[str] = None
    po_number: Optional[str] = None
    quantity: Optional[float] = None
    unit: Optional[str] = None
    unit_price: Optional[float] = None
    tax_rate: Optional[float] = None
    tax_amount: Optional[float] = None
    total_amount: Optional[float] = None

    @field_validator(
        "quantity",
        "unit_price",
        "tax_rate",
        "tax_amount",
        "total_amount",
        mode="before",
    )
    @classmethod
    def _n(cls, v: Any) -> Any:
        return to_number(v)

    @field_validator("item_number", "description", "po_number", "unit", mode="before")
    @classmethod
    def _t(cls, v: Any) -> Any:
        return to_text(v)


TEXT_FIELDS = (
    "invoice_number",
    "payment_terms",
    "payment_method",
    "reference_invoice_number",
    "supplier_name",
    "supplier_address",
    "supplier_vat_number",
    "supplier_registration_number",
    "company_name",
    "company_code",
    "company_address",
    "customer_number",
    "company_vat_number",
    "po_number",
    "vendor_number",
    "service_entry_sheet",
    "bank_name",
    "iban",
    "bank_account",
    "bank_key",
    "currency",
)
DATE_FIELDS = ("invoice_date", "supply_date", "due_date")
NUMBER_FIELDS = (
    "net_amount",
    "tax_amount",
    "tax_rate",
    "discount_amount",
    "shipping_amount",
    "total_amount",
)


class LLMInvoice(BaseModel):
    model_config = ConfigDict(extra="ignore")
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    supply_date: Optional[str] = None
    due_date: Optional[str] = None
    payment_terms: Optional[str] = None
    payment_method: Optional[str] = None
    reference_invoice_number: Optional[str] = None
    supplier_name: Optional[str] = None
    supplier_address: Optional[str] = None
    supplier_vat_number: Optional[str] = None
    supplier_registration_number: Optional[str] = None
    company_name: Optional[str] = None
    company_code: Optional[str] = None
    company_address: Optional[str] = None
    customer_number: Optional[str] = None
    company_vat_number: Optional[str] = None
    po_number: Optional[str] = None
    bank_name: Optional[str] = None
    iban: Optional[str] = None
    vendor_number: Optional[str] = None
    service_entry_sheet: Optional[str] = None
    bank_account: Optional[str] = None
    bank_key: Optional[str] = None
    currency: Optional[str] = None
    net_amount: Optional[float] = None
    tax_amount: Optional[float] = None
    tax_rate: Optional[float] = None
    discount_amount: Optional[float] = None
    shipping_amount: Optional[float] = None
    total_amount: Optional[float] = None
    line_items: list[_LLMLine] = []
    confidence: dict[str, float] = {}

    @field_validator(*NUMBER_FIELDS, mode="before")
    @classmethod
    def _n(cls, v: Any) -> Any:
        return to_number(v)

    @field_validator(*DATE_FIELDS, mode="before")
    @classmethod
    def _d(cls, v: Any) -> Any:
        return to_date(v)

    @field_validator(*TEXT_FIELDS, mode="before")
    @classmethod
    def _t(cls, v: Any) -> Any:
        return to_text(v)

    @field_validator("line_items", mode="before")
    @classmethod
    def _l(cls, v: Any) -> Any:
        return v or []

    @field_validator("confidence", mode="before")
    @classmethod
    def _c(cls, v: Any) -> Any:
        # Keep only numeric scores; a bad entry should not fail the whole extraction.
        out: dict[str, float] = {}
        for k, val in (v or {}).items():
            try:
                out[str(k)] = min(1.0, max(0.0, float(val)))
            except (TypeError, ValueError):
                continue
        return out

    def to_canonical(self) -> InvoiceExtraction:
        def fv(name: str) -> FieldValue:
            return FieldValue(
                value=getattr(self, name),
                basis="unverified",
                confidence=self.confidence.get(
                    name
                ),  # None when the model did not score it
            )

        header = {k: fv(k) for k in (*TEXT_FIELDS, *DATE_FIELDS, *NUMBER_FIELDS)}
        if header["currency"].value:
            header["currency"].value = str(header["currency"].value).upper()
        line_conf = self.confidence.get("line_items")
        return InvoiceExtraction(
            header=header,
            line_items=[
                LineItem(**li.model_dump(), confidence=line_conf)
                for li in self.line_items
            ],
        )


def parse_llm_json(text: str) -> LLMInvoice:
    if not text or not text.strip():
        raise ValueError("empty model output")
    s = text.strip()
    a, b = s.find("{"), s.rfind("}")
    if a < 0 or b < a:
        raise ValueError(f"no JSON object in model output: {s[:120]!r}")
    return LLMInvoice.model_validate(json.loads(s[a : b + 1]))


class LLMEngine(CanonicalEngine):
    """Subclasses implement complete(doc) -> raw JSON text."""

    native_confidence = False

    def __init__(self, mode: str | None = None) -> None:
        self.mode = (
            mode or os.getenv("EXTRACTION_LLM_MODE", "auto")
        ).lower()  # auto | text | image

    def use_text(self, doc: LoadedDocument) -> bool:
        if self.mode == "text":
            if not doc.has_text_layer:
                raise ExtractionError(
                    "mode=text but the document has no text layer (scan?). Use auto or image."
                )
            return True
        if self.mode == "image":
            return False
        return doc.has_text_layer

    def text_prompt(self, doc: LoadedDocument) -> str:
        return f"{PROMPT}\n\nINVOICE TEXT:\n{doc.text[:30000]}"

    @abstractmethod
    def complete(self, doc: LoadedDocument) -> str: ...

    def extract(self, doc: LoadedDocument) -> InvoiceExtraction:
        raw = self.complete(doc)
        try:
            return parse_llm_json(raw).to_canonical()
        except Exception as e:  # noqa: BLE001
            raise ExtractionError(
                f"[{self.name}] could not parse model output: {e}"
            ) from e
