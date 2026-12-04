"""Finance rules for the SCANNER: the deterministic header and line rules from triage.pipeline.

The rules themselves are unchanged. This adapter runs the pure pipeline functions on the
scanner's output and returns the findings, so the scanner can turn each one into a step.
The FINANCE_RULES agent is removed; these checks are part of SCANNER.

Pure: no HTTP, no database, no LLM.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from triage.pipeline import extract_detailed_fields, validate_extraction
from triage.state import initial_state


@dataclass(frozen=True)
class FinanceFindings:
    missing_fields: tuple[str, ...]  # required header fields with no value
    low_confidence_fields: tuple[str, ...]  # REVIEW: the "N to review" in the UI
    advisory_notes: tuple[
        str, ...
    ]  # REVIEW or INFO: conflicts, clamped or unreported confidence
    rules: tuple[dict[str, Any], ...]  # the full rules table, one row per rule
    blocking_rules: tuple[
        dict[str, Any], ...
    ]  # rows that are blocking and FAIL or UNKNOWN
    confidence: float


def evaluate_finance_rules(
    converted: Mapping[str, Any],
    classification: Mapping[str, Any],
    file_name: str,
) -> FinanceFindings:
    state = initial_state(
        file_name=file_name,
        classification_extraction=list(converted.get("classification_extraction", [])),
        detailed_extraction=list(
            converted.get("detailed_extraction")
            or converted.get("classification_extraction", [])
        ),
        line_items=list(converted.get("line_items", [])),
        ai_core_classification=dict(classification),
    )
    state = {
        **state,
        "document_type": str(classification.get("document_type") or "other"),
    }
    state = extract_detailed_fields(state)
    state = validate_extraction(state)

    rules = tuple(state.get("finance_rules", []))
    blocking = tuple(
        row
        for row in rules
        if row.get("blocking") and row.get("outcome") in {"FAIL", "UNKNOWN"}
    )
    return FinanceFindings(
        missing_fields=tuple(state.get("missing_required_fields", [])),
        low_confidence_fields=tuple(state.get("low_confidence_fields", [])),
        advisory_notes=tuple(state.get("advisory_notes", [])),
        rules=rules,
        blocking_rules=blocking,
        confidence=float(state.get("confidence") or 0.0),
    )
