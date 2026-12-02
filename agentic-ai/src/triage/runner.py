"""Triage entry points. The developer CLI lives in scripts/, not here."""

from __future__ import annotations

from typing import Any

from .payloads import normalize_payload
from .pipeline import (
    EXTRACTABLE_TYPES,
    build_triage_result,
    determine_document_type,
    extract_detailed_fields,
    review_node,
    validate_extraction,
)
from .state import initial_state


def run_triage(
    *,
    classification_extraction: list[dict[str, Any]],
    detailed_extraction: list[dict[str, Any]] | None = None,
    line_items: list[dict[str, Any]] | None = None,
    file_name: str = "",
    ai_core_classification: dict[str, Any] | None = None,
) -> dict[str, Any]:
    state = initial_state(
        file_name=file_name,
        classification_extraction=classification_extraction,
        detailed_extraction=detailed_extraction or classification_extraction,
        line_items=line_items,
        ai_core_classification=ai_core_classification,
    )
    state = determine_document_type(state)
    if state.get("document_type") in EXTRACTABLE_TYPES:
        state = extract_detailed_fields(state)
        state = validate_extraction(state)
    else:
        state = review_node(state)
    state = build_triage_result(state)
    return state["triage_result"]


def run_triage_from_payload(
    raw_data: dict[str, Any], doc_index: int = 0
) -> dict[str, Any]:
    normalized = normalize_payload(raw_data, doc_index)
    invoice_source = normalized["invoice_source"]
    return run_triage(
        classification_extraction=normalized["classification_extraction"],
        detailed_extraction=normalized["detailed_extraction"],
        line_items=normalized.get("line_items", []),
        file_name=invoice_source.get("file_name", ""),
        ai_core_classification=normalized.get("ai_core_classification"),
    )
