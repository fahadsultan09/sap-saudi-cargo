"""Deterministic finance rules for AP triage. No HTTP, no database, no LLM."""

from __future__ import annotations

import json
import logging
import math
from functools import lru_cache
from typing import Any

from messages import say

from .config import (
    DOCUMENT_TYPES_FILE,
    MIN_CONFIDENCE_THRESHOLD,
    MIN_REQUIRED_FIELD_CONFIDENCE,
)
from .types import DocumentType, TriageResult

logger = logging.getLogger("triage_agent")

EXTRACTABLE_TYPES = frozenset(
    {DocumentType.INVOICE.value, DocumentType.CREDIT_NOTE.value}
)
AI_CORE_TYPES: dict[str, DocumentType] = {t.value: t for t in DocumentType}

CATEGORY_TO_TYPE: dict[str, DocumentType] = {
    "Invoice": DocumentType.INVOICE,
    "Credit Note": DocumentType.CREDIT_NOTE,
    "Statement of Account": DocumentType.STATEMENT,
    "Supporting Document": DocumentType.SUPPORTING_DOCUMENT,
    "Reconciliation": DocumentType.RECONCILIATION,
    "Purchase Order List": DocumentType.PURCHASE_ORDER_LIST,
    "General Correspondence": DocumentType.GENERAL_CORRESPONDENCE,
}

REQUIRED_FIELDS: tuple[str, ...] = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "total_amount",
    "currency",
)
ADVISORY_FIELDS: tuple[str, ...] = ("po_number",)
DEFAULT_REQUIRED_FIELDS = (
    REQUIRED_FIELDS  # the fields every invoice must have unless a client sets its own
)

DOX_FIELD_ALIASES: dict[str, str] = {
    "documentNumber": "invoice_number",
    "documentDate": "invoice_date",
    "senderName": "supplier_name",
    "receiverName": "company_name",
    "grossAmount": "total_amount",
    "netAmount": "net_amount",
    "taxAmount": "tax_amount",
    "currencyCode": "currency",
    "purchaseOrderNumber": "po_number",
    "paymentTerms": "payment_terms",
}


def _normalize_type(value: Any) -> str:
    return str(value or "").strip().lower().replace("-", "_").replace(" ", "_")


@lru_cache(maxsize=1)
def _keyword_categories() -> tuple[tuple[str, tuple[str, ...]], ...]:
    """Loaded on first use. Failures are not cached, so a fixed file is picked up on the next call."""
    with open(DOCUMENT_TYPES_FILE, encoding="utf-8") as f:
        data = json.load(f)
    return tuple(
        (item["category"], tuple(item["document_type"])) for item in data["categories"]
    )


def extract_value(entity: dict[str, Any]) -> str:
    """First non-blank value, checked in order. Zero is a real value."""
    for key in ("stringValue", "numberValue", "dateValue", "rawValue"):
        value = entity.get(key)
        if value is None or isinstance(value, bool):
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _confidence(raw: Any) -> tuple[float | None, bool]:
    """Return (confidence, was_clamped). None means the engine reported no usable score."""
    if raw is None or isinstance(raw, bool):
        return None, False
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None, False
    if math.isnan(value):
        return None, False
    clamped = min(max(value, 0.0), 1.0)
    return clamped, clamped != value


def _best(a: float | None, b: float | None) -> float | None:
    values = [x for x in (a, b) if x is not None]
    return max(values) if values else None


def build_lookup(extraction: list[dict[str, Any]]) -> dict[str, str]:
    lookup: dict[str, str] = {}
    for entity in extraction:
        name = entity.get("name", "")
        value = extract_value(entity)
        if name and value:
            lookup[name] = value
            alias = DOX_FIELD_ALIASES.get(name)
            if alias and alias not in lookup:
                lookup[alias] = value
    return lookup


def _rule(
    rule_id: str,
    description: str,
    observed: str,
    outcome: str,
    *,
    blocking: bool,
    parameter: str | None = None,
) -> dict[str, Any]:
    """One row of the rules table. observed and outcome are always at the top level: the review screen reads them
    there. `parameter` states the limit the row was checked against, when there is one.
    """
    rule = {
        "rule_id": rule_id,
        "description": description,
        "observed": observed,
        "outcome": outcome,  # PASS | FAIL | UNKNOWN | WARNING
        "blocking": blocking,
    }
    if parameter is not None:
        rule["parameter"] = parameter
    return rule


# ── Step 1: document type ──────────────────────────────────────────────────


def _keyword_document_type(state: dict[str, Any]) -> tuple[DocumentType, str | None]:
    try:
        categories = _keyword_categories()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return DocumentType.OTHER, f"keyword rules unavailable ({type(exc).__name__})"

    extracted = build_lookup(state.get("classification_extraction", []))
    search_text = (
        " ".join(
            str(v)
            for v in (extracted.get("document_type", ""), state.get("file_name", ""))
            if v
        )
        .lower()
        .replace("_", " ")
    )
    for category, keywords in categories:
        mapped = CATEGORY_TO_TYPE.get(category)
        if mapped and any(
            str(k).lower().replace("_", " ") in search_text for k in keywords
        ):
            return mapped, None
    return DocumentType.OTHER, None


def determine_document_type(state: dict[str, Any]) -> dict[str, Any]:
    evidence = list(state.get("evidence", []))
    ai = state.get("ai_core_classification") or {}
    ai_type = _normalize_type(ai.get("document_type"))
    ai_failed = ai.get("ai_parse_status") == "failed"

    # The AI result is authoritative for every known type, including "other".
    if ai_type in AI_CORE_TYPES and not ai_failed:
        doc_type = AI_CORE_TYPES[ai_type]
        evidence.append(f"Document type: {doc_type.value} (AI classification)")
    else:
        if ai_failed:
            evidence.append(
                f"AI classification failed ({ai.get('error') or 'invalid reply'}); using keyword fallback."
            )
        elif ai_type:
            evidence.append(
                f"AI classification '{ai_type}' is not recognized; using keyword fallback."
            )
        doc_type, note = _keyword_document_type(state)
        if note:
            evidence.append(f"Keyword fallback: {note}; document treated as other.")
        evidence.append(f"Document type: {doc_type.value} (keyword fallback)")

    eligible = doc_type.value in EXTRACTABLE_TYPES
    evidence.append(
        f"Document type '{doc_type.value}' is {'eligible' if eligible else 'not eligible'} for invoice processing."
    )
    return {
        **state,
        "document_type": doc_type.value,
        "should_process_invoice": eligible,
        "evidence": evidence,
    }


# ── Step 2: header fields and line items ───────────────────────────────────


def extract_detailed_fields(state: dict[str, Any]) -> dict[str, Any]:
    evidence = list(state.get("evidence", []))
    header_fields: dict[str, str] = {}
    confidences: dict[str, float | None] = {}
    conflicts: list[str] = []
    clamped: list[str] = []

    for entity in state.get("detailed_extraction", []):
        raw_name = entity.get("name", "")
        if (
            not raw_name
            or raw_name == "line_items"
            or entity.get("type") == "collection"
        ):
            continue
        name = DOX_FIELD_ALIASES.get(raw_name, raw_name)
        value = extract_value(entity)
        confidence, was_clamped = _confidence(entity.get("confidence"))
        if was_clamped:
            clamped.append(name)

        if name in header_fields:
            if header_fields[name] == value:
                # Same value from two sources is not a conflict. Keep the best confidence.
                confidences[name] = _best(confidences.get(name), confidence)
                continue
            conflicts.append(name)
            keep_existing = (
                bool(header_fields[name]),
                confidences.get(name) or 0.0,
            ) >= (bool(value), confidence or 0.0)
            if keep_existing:
                continue

        header_fields[name] = value
        confidences[name] = confidence

    # Line items come only from the source. Nothing is invented here.
    line_items = list(state.get("line_items") or [])
    evidence.append(
        f"Detailed extraction: {len(header_fields)} header fields, {len(line_items)} line items"
    )
    return {
        **state,
        "header_fields": header_fields,
        "field_confidences": confidences,
        "line_items": line_items,
        "duplicate_fields": sorted(set(conflicts)),
        "clamped_confidences": sorted(set(clamped)),
        "evidence": evidence,
    }


# ── Step 3: validation ─────────────────────────────────────────────────────


def validate_extraction(state: dict[str, Any]) -> dict[str, Any]:
    evidence = list(state.get("evidence", []))
    header = state.get("header_fields", {})
    confidences: dict[str, float | None] = state.get("field_confidences", {})
    line_items = state.get("line_items", [])
    doc_type = _normalize_type(state.get("document_type"))
    conflicts = state.get("duplicate_fields", [])
    clamped = state.get("clamped_confidences", [])

    missing_required = [f for f in REQUIRED_FIELDS if not header.get(f)]

    known = {name: conf for name, conf in confidences.items() if conf is not None}

    # Flags cover every extracted field with a value. Low confidence is advisory.
    field_flags: dict[str, dict[str, Any]] = {}
    for name, value in header.items():
        if not value:
            continue
        conf = known.get(name)
        field_flags[name] = {
            "confidence": conf,
            "confidence_reported": conf is not None,
            "is_low_confidence": conf is not None
            and conf < MIN_REQUIRED_FIELD_CONFIDENCE,
        }
    low_confidence = sorted(n for n, f in field_flags.items() if f["is_low_confidence"])
    unreported = sorted(
        n for n, f in field_flags.items() if not f["confidence_reported"]
    )

    scored = [known[f] for f in REQUIRED_FIELDS if f in known]
    if not scored:
        scored = list(known.values())
    overall: float | None = sum(scored) / len(scored) if scored else None

    blocking: list[str] = []
    advisory: list[str] = []

    if missing_required:
        blocking.append(
            say(
                "REVIEW_MISSING_REQUIRED",
                "Missing required fields: {fields}",
                fields=", ".join(missing_required),
            )
        )
    if overall is None:
        blocking.append(
            say("REVIEW_NO_CONFIDENCE", "Extraction reported no confidence scores")
        )
    elif overall < MIN_CONFIDENCE_THRESHOLD:
        blocking.append(
            say(
                "REVIEW_LOW_OVERALL_CONFIDENCE",
                "Overall confidence {overall} below threshold {threshold}",
                overall=f"{overall:.2f}",
                threshold=MIN_CONFIDENCE_THRESHOLD,
            )
        )
    if not line_items:
        blocking.append(say("REVIEW_NO_LINE_ITEMS", "No line items extracted"))

    if low_confidence:
        advisory.append(
            say(
                "REVIEW_LOW_FIELD_CONFIDENCE",
                "Low-confidence fields: {fields}",
                fields=", ".join(low_confidence),
            )
        )
    if unreported:
        advisory.append(
            say(
                "REVIEW_CONFIDENCE_NOT_REPORTED",
                "Confidence not reported for: {fields}",
                fields=", ".join(unreported),
            )
        )
    if conflicts:
        advisory.append(
            say(
                "REVIEW_CONFLICTING_VALUES",
                "Conflicting values for: {fields} (highest-confidence value kept)",
                fields=", ".join(conflicts),
            )
        )
    if clamped:
        advisory.append(
            say(
                "REVIEW_CONFIDENCE_CLAMPED",
                "Confidence out of range and clamped: {fields}",
                fields=", ".join(clamped),
            )
        )
    if doc_type in EXTRACTABLE_TYPES:
        missing_advisory = [f for f in ADVISORY_FIELDS if not header.get(f)]
        if missing_advisory:
            advisory.append(
                say(
                    "REVIEW_ADVISORY_MISSING",
                    "Advisory fields missing: {fields}",
                    fields=", ".join(missing_advisory),
                )
            )

    rules: list[dict[str, Any]] = []
    # Two rows per required field: is it there (blocking), and how sure was the reading (advisory).
    for name in REQUIRED_FIELDS:
        missing = name in missing_required
        rules.append(
            _rule(
                f"REQUIRED_FIELD:{name}",
                say("RULE_FIELD_PRESENT", "{field} must be present", field=name),
                "Missing" if missing else "Present",
                "FAIL" if missing else "PASS",
                blocking=True,
            )
        )
        conf = known.get(name)
        limit = f"Minimum confidence: {MIN_REQUIRED_FIELD_CONFIDENCE}"
        description = say(
            "RULE_FIELD_CONFIDENCE", "Confidence of {field} (advisory)", field=name
        )
        if conf is None:
            rules.append(
                _rule(
                    f"FIELD_CONFIDENCE:{name}",
                    description,
                    "Not reported",
                    "UNKNOWN",
                    blocking=False,
                    parameter=limit,
                )
            )
        else:
            rules.append(
                _rule(
                    f"FIELD_CONFIDENCE:{name}",
                    description,
                    f"{conf:.2f}",
                    "WARNING" if conf < MIN_REQUIRED_FIELD_CONFIDENCE else "PASS",
                    blocking=False,
                    parameter=limit,
                )
            )

    if overall is None:
        rules.append(
            _rule(
                "OVERALL_CONFIDENCE",
                say(
                    "RULE_OVERALL_CONFIDENCE",
                    "Overall confidence at least {threshold}",
                    threshold=MIN_CONFIDENCE_THRESHOLD,
                ),
                "Not reported",
                "UNKNOWN",
                blocking=True,
                parameter=f"Minimum confidence: {MIN_CONFIDENCE_THRESHOLD}",
            )
        )
    else:
        rules.append(
            _rule(
                "OVERALL_CONFIDENCE",
                say(
                    "RULE_OVERALL_CONFIDENCE",
                    "Overall confidence at least {threshold}",
                    threshold=MIN_CONFIDENCE_THRESHOLD,
                ),
                f"{overall:.2f}",
                "FAIL" if overall < MIN_CONFIDENCE_THRESHOLD else "PASS",
                blocking=True,
                parameter=f"Minimum confidence: {MIN_CONFIDENCE_THRESHOLD}",
            )
        )
    rules.append(
        _rule(
            "LINE_ITEMS_PRESENT",
            say("RULE_LINE_ITEMS", "At least one line item"),
            str(len(line_items)),
            "PASS" if line_items else "FAIL",
            blocking=True,
        )
    )
    if doc_type in EXTRACTABLE_TYPES:
        for name in ADVISORY_FIELDS:
            missing = not header.get(name)
            rules.append(
                _rule(
                    f"CONDITIONAL_FIELD:{name}",
                    say(
                        "RULE_PO_ADVISORY",
                        "{field} should be present (advisory)",
                        field=name,
                    ),
                    "Missing" if missing else "Present",
                    "WARNING" if missing else "PASS",
                    blocking=False,
                )
            )

    review_required = bool(blocking)
    review_reason = "; ".join(blocking) if blocking else None
    result_confidence = overall if overall is not None else 0.0

    evidence.append(
        f"Validation: overall={result_confidence:.2f}, blocking={len(blocking)}, "
        f"advisory={len(advisory)}, review_required={review_required}"
    )
    evidence.extend(f"Advisory: {note}" for note in advisory)
    if review_required:
        evidence.append(f"Review reason: {review_reason}")

    return {
        **state,
        "finance_rules": rules,
        "confidence": result_confidence,
        "missing_required_fields": missing_required,
        "low_confidence_fields": low_confidence,
        "field_flags": field_flags,
        "advisory_notes": advisory,
        "review_required": review_required,
        "review_reason": review_reason,
        "evidence": evidence,
    }


# ── Step 4: result ─────────────────────────────────────────────────────────


def review_node(state: dict[str, Any]) -> dict[str, Any]:
    """Documents that are not invoices or credit notes go straight to review."""
    doc_type = state.get("document_type", DocumentType.OTHER.value)
    if doc_type == DocumentType.OTHER.value:
        reason = say("DOCTYPE_UNKNOWN", "Document type could not be determined")
    else:
        reason = say(
            "DOCTYPE_NOT_INVOICE",
            "Document type '{doc_type}' is not an invoice or credit note; not sent to invoice extraction",
            doc_type=doc_type,
        )
    evidence = list(state.get("evidence", [])) + [
        say("REVIEW_REQUIRED", "Review required: {reason}", reason=reason)
    ]
    return {
        **state,
        "review_required": True,
        "review_reason": reason,
        "evidence": evidence,
    }


def build_triage_result(state: dict[str, Any]) -> dict[str, Any]:
    result = TriageResult(
        document_type=_normalize_type(state.get("document_type"))
        or DocumentType.OTHER.value,
        extracted_header_fields=state.get("header_fields", {}),
        field_flags=state.get("field_flags", {}),
        line_items=state.get("line_items", []),
        confidence=state.get("confidence", 0.0),
        evidence=state.get("evidence", []),
        review_required=state.get("review_required", True),
        review_reason=state.get("review_reason"),
        missing_fields=state.get("missing_required_fields", []),
        low_confidence_fields=state.get("low_confidence_fields", []),
        advisory_notes=state.get("advisory_notes", []),
        finance_rules=state.get("finance_rules", []),
    )
    return {**state, "triage_result": result.to_dict()}
