"""Confidence for engines that have none (LLMs).

This is NOT a probability. It is evidence-based: a value is trusted only if it can be found
in the document's own text layer AND the numbers/dates are internally consistent.
Thresholds are tunable defaults - calibrate them on a labelled set before relying on them
to auto-post (see README)."""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from .documents import LoadedDocument
from .schema import AMOUNT_FIELDS, DATE_FIELDS, FieldValue, InvoiceExtraction, to_number

_MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]
_NUM_RE = re.compile(
    r"\d{1,3}(?:[ ,.'\u202f]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
)
_SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£", "INR": "₹", "JPY": "¥"}


def _squash(s: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s).casefold())


def _numbers_in(text: str) -> set[float]:
    out: set[float] = set()
    for m in _NUM_RE.finditer(text):
        tok = m.group(0)
        v = to_number(tok)
        if v is not None:
            out.add(round(v, 2))
        digits = re.sub(r"\D", "", tok)  # "1.234" may be thousands, not a decimal
        if digits and len(digits) < 13:
            out.add(float(int(digits)))
    return out


def _date_variants(iso: str) -> set[str]:
    try:
        y, m, d = (int(p) for p in str(iso).split("-"))
    except ValueError:
        return set()
    full = _MONTHS[m - 1]
    names = {full, full[:3], "sept" if m == 9 else full[:3]}
    v: set[str] = set()
    for dd in (f"{d:02d}", str(d)):
        for yr in (str(y), f"{y % 100:02d}"):
            for mm in (f"{m:02d}", str(m)):
                v.update({dd + mm + yr, mm + dd + yr, yr + mm + dd})
            for mn in names:
                v.update({dd + mn + yr, mn + dd + yr})
    return {x for x in v if len(x) >= 6}


def _name_grounded(name: str, text: str, corpus: str) -> bool:
    s = _squash(name)
    if not s:
        return False
    if s in corpus:
        return True
    for line in text.splitlines():
        ln = _squash(line)
        if ln and (
            SequenceMatcher(None, ln, s).ratio() >= 0.85 or (len(ln) >= 5 and ln in s)
        ):
            return True
    return False


def _field_grounded(
    key: str, value: Any, text: str, corpus: str, nums: set[float]
) -> bool:
    if key in AMOUNT_FIELDS:
        v = to_number(value)
        return v is not None and round(v, 2) in nums
    if key in DATE_FIELDS:
        return any(var in corpus for var in _date_variants(str(value)))
    if key == "currency":
        code = str(value).upper()
        return (
            code in re.findall(r"[A-Z]{3}", text.upper())
            or _SYMBOLS.get(code, "\0") in text
        )
    if key in ("supplier_name", "company_name"):
        return _name_grounded(str(value), text, corpus)
    s = _squash(value)
    return len(s) >= 2 and s in corpus


def score_confidence(
    doc: LoadedDocument,
    ex: InvoiceExtraction,
    *,
    grounded: float = 0.95,
    ungrounded: float = 0.50,
    check_failed: float = 0.40,
    no_text: float = 0.70,
    soft: float = 0.60,
    arithmetic_pass: float = 0.85,
) -> tuple[InvoiceExtraction, dict[str, Any]]:
    has_text = doc.has_text_layer
    corpus = _squash(doc.text) if has_text else ""
    nums = _numbers_in(doc.text) if has_text else set()
    checks: dict[str, Any] = {}

    def cap(fv: FieldValue | None, c: float, basis: str) -> None:
        if fv is not None:
            fv.confidence, fv.basis = min(fv.confidence, c), basis

    def lift(fv: FieldValue | None, c: float) -> None:
        if fv is not None and fv.basis != "ungrounded" and fv.confidence < c:
            fv.confidence, fv.basis = c, "arithmetic_consistent"

    # 1. field-level: found in the document's own text?
    for key, fv in ex.header.items():
        if fv.value in (None, ""):
            fv.confidence, fv.basis = 0.0, "missing"
        elif not has_text:
            fv.confidence, fv.basis = no_text, "no_text_layer"
        elif _field_grounded(key, fv.value, doc.text, corpus, nums):
            fv.confidence, fv.basis = grounded, "grounded"
        else:
            fv.confidence, fv.basis = ungrounded, "ungrounded"

    def num(k: str) -> float | None:
        fv = ex.header.get(k)
        return fv.value if fv and isinstance(fv.value, (int, float)) else None

    # 2. net + tax == gross
    net, tax, gross = num("net_amount"), num("tax_amount"), num("total_amount")
    if None not in (net, tax, gross):
        ok = abs(net + tax - gross) <= max(0.02, 0.001 * abs(gross))
        checks["net_plus_tax_equals_gross"] = ok
        for k in AMOUNT_FIELDS:
            if ok:
                lift(ex.header.get(k), arithmetic_pass)
            else:
                cap(ex.header.get(k), check_failed, "failed_check")
    else:
        checks["net_plus_tax_equals_gross"] = None

    # 3. line items
    for li in ex.line_items:
        if li.total_amount is None and not li.description:
            li.confidence = 0.0
            continue
        if not has_text:
            li.confidence = no_text
        else:
            amt_ok = li.total_amount is not None and round(li.total_amount, 2) in nums
            desc_ok = not li.description or _squash(li.description)[:25] in corpus
            li.confidence = grounded if (amt_ok and desc_ok) else ungrounded
        if li.quantity and li.unit_price and li.total_amount is not None:
            if abs(li.quantity * li.unit_price - li.total_amount) > max(
                0.02, 0.01 * abs(li.total_amount)
            ):
                li.confidence = min(li.confidence, check_failed)
    amounts = [li.total_amount for li in ex.line_items]
    if ex.line_items and net is not None and all(a is not None for a in amounts):
        ok = abs(sum(amounts) - net) <= max(
            0.02 + 0.01 * len(amounts), 0.001 * abs(net)
        )
        checks["line_items_sum_equals_net"] = ok
        if (
            not ok
        ):  # discounts/freight can legitimately explain this, so only a soft cap
            cap(ex.header.get("net_amount"), soft, "failed_check")
            for li in ex.line_items:
                li.confidence = min(li.confidence, soft)
    else:
        checks["line_items_sum_equals_net"] = None

    # 4. dates and currency
    inv, due = ex.header.get("invoice_date"), ex.header.get("due_date")
    if inv and due and inv.value and due.value:
        ok = str(due.value) >= str(inv.value)
        checks["due_not_before_invoice"] = ok
        if not ok:
            cap(inv, check_failed, "failed_check")
            cap(due, check_failed, "failed_check")
    cur = ex.header.get("currency")
    if cur and cur.value and not re.fullmatch(r"[A-Z]{3}", str(cur.value).upper()):
        cap(cur, check_failed, "failed_check")

    report = {
        "has_text_layer": has_text,
        "checks": checks,
        "fields": {k: fv.basis for k, fv in ex.header.items()},
    }
    return ex, report
