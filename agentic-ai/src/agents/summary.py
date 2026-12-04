"""Derivations shared by the final result and the progress stream, so they cannot disagree."""

from __future__ import annotations

from typing import Any, Mapping

from shared.statuses import (
    COMPARISON_TO_CHECK,
    COMPLETED,
    FAIL,
    NOT_IMPLEMENTED,
    NOT_RUN,
    PASS,
    UNKNOWN,
)

INVOICE_KINDS = frozenset({"invoice", "credit_note"})


def compute_blocking(
    classification: Mapping[str, Any],
    extraction: Mapping[str, Any],
    triage: Mapping[str, Any],
) -> list[str]:
    blocking: list[str] = []
    if triage.get("review_required"):
        blocking.append("TRIAGE_REVIEW_REQUIRED")
    if (
        classification.get("document_type") in INVOICE_KINDS
        and extraction.get("status") != COMPLETED
    ):
        blocking.append("EXTRACTION_NOT_COMPLETED")
    return blocking


def compute_checks(
    matching: Mapping[str, Any] | None, source_verdict: Mapping[str, Any] | None
) -> dict[str, str]:
    checks = {
        "vendor": NOT_RUN,
        "po": NOT_RUN,
        "tax": NOT_IMPLEMENTED,
        "duplicate": NOT_IMPLEMENTED,
    }
    if matching:
        checks["po"] = matching.get("result", UNKNOWN)
    if source_verdict:
        # SAP comparison overrides the verifier only when it is decisive (PASS or FAIL).
        verdict = COMPARISON_TO_CHECK.get(source_verdict.get("status"), UNKNOWN)
        if verdict in (PASS, FAIL):
            checks["po"] = verdict
        supplier = next(
            (
                row
                for row in source_verdict.get("comparisons", [])
                if row.get("check") == "supplier"
            ),
            None,
        )
        checks["vendor"] = (
            COMPARISON_TO_CHECK.get(supplier.get("result"), UNKNOWN)
            if supplier
            else UNKNOWN
        )
    return checks
