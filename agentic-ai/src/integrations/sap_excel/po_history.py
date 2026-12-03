"""PO history (EKBE) summary for PO discovery.

Event-type and history-category codes differ between SAP systems and exports, and the sample
export has too few values to say which codes mean receipt or invoice. The codes are therefore
read from a config file (env EKBE_CODES_FILE, default config/ekbe_codes.json).

With no codes configured, every row is UNCLASSIFIED and has_receipt is None. A None means
"not checked", never "no receipt": discovery must not treat it as evidence either way.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

DEFAULT_CODES_FILE = "config/ekbe_codes.json"

RECEIPT = "RECEIPT"
INVOICE = "INVOICE"
OTHER = "OTHER"
UNCLASSIFIED = "UNCLASSIFIED"


@dataclass(frozen=True)
class EkbeCodes:
    receipt_event_types: frozenset[str] = frozenset()
    invoice_event_types: frozenset[str] = frozenset()
    receipt_categories: frozenset[str] = frozenset()
    invoice_categories: frozenset[str] = frozenset()
    source: str = ""  # file the codes came from; empty when none were loaded

    @property
    def configured(self) -> bool:
        return any(
            (
                self.receipt_event_types,
                self.invoice_event_types,
                self.receipt_categories,
                self.invoice_categories,
            )
        )


def _codes(value: object) -> frozenset[str]:
    if not isinstance(value, list):
        return frozenset()
    return frozenset(str(v).strip() for v in value if str(v).strip())


def load_codes(path: str | Path | None) -> EkbeCodes:
    """Read the codes file. A missing file gives no codes; a malformed file raises."""
    if not path or not Path(path).is_file():
        return EkbeCodes()
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return EkbeCodes(
        receipt_event_types=_codes(data.get("receipt_event_types")),
        invoice_event_types=_codes(data.get("invoice_event_types")),
        receipt_categories=_codes(data.get("receipt_categories")),
        invoice_categories=_codes(data.get("invoice_categories")),
        source=str(path),
    )


def load_codes_from_env() -> EkbeCodes:
    return load_codes(os.environ.get("EKBE_CODES_FILE", DEFAULT_CODES_FILE))


def classify(row: Mapping[str, str], codes: EkbeCodes) -> str:
    if not codes.configured:
        return UNCLASSIFIED
    event = row.get("event_type", "").strip()
    category = row.get("history_category", "").strip()
    if event in codes.receipt_event_types or category in codes.receipt_categories:
        return RECEIPT
    if event in codes.invoice_event_types or category in codes.invoice_categories:
        return INVOICE
    return OTHER


def _dec(value: object) -> Decimal | None:
    text = str(value or "").strip().replace(",", "")
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def summarise_history(
    rows: Iterable[Mapping[str, str]], codes: EkbeCodes
) -> dict[str, Any]:
    """Counts and totals for one PO. Codes that do not match are listed so they can be confirmed."""
    counts = {RECEIPT: 0, INVOICE: 0, OTHER: 0, UNCLASSIFIED: 0}
    received = Decimal("0")
    invoiced = Decimal("0")
    to_confirm: set[tuple[str, str]] = set()
    rows = list(rows)

    for row in rows:
        kind = classify(row, codes)
        counts[kind] += 1
        if kind == RECEIPT and (qty := _dec(row.get("quantity"))) is not None:
            received += qty
        if kind == INVOICE and (amount := _dec(row.get("amount"))) is not None:
            invoiced += amount
        if kind in (OTHER, UNCLASSIFIED):
            to_confirm.add((row.get("event_type", ""), row.get("history_category", "")))

    return {
        "codes_configured": codes.configured,
        "codes_source": codes.source,
        "row_count": len(rows),
        "receipt_count": counts[RECEIPT],
        "invoice_count": counts[INVOICE],
        "other_count": counts[OTHER],
        "unclassified_count": counts[UNCLASSIFIED],
        # None when codes are not configured: the question cannot be answered yet.
        "has_receipt": (counts[RECEIPT] > 0) if codes.configured else None,
        "has_invoice": (counts[INVOICE] > 0) if codes.configured else None,
        "received_quantity": str(received) if counts[RECEIPT] else None,
        "invoiced_amount": str(invoiced) if counts[INVOICE] else None,
        "codes_to_confirm": [
            {"event_type": event, "history_category": category}
            for event, category in sorted(to_confirm)
        ],
    }
