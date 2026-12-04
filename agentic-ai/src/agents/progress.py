"""Read-only progress snapshot for the live stream.

Built from the same shared functions as the final result (summary.py), so the
stream and the final output cannot disagree. Agent outputs arrive separately as
output events. AP Core still decides the final invoice route.
"""

from __future__ import annotations

from typing import Any, Mapping

from .summary import compute_blocking, compute_checks


def progress_snapshot(
    classification: Mapping[str, Any],
    extraction: Mapping[str, Any],
    triage: Mapping[str, Any],
    matching: Mapping[str, Any] | None,
    source_verdict: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Return only the sections whose producing step has run. Missing keys mean "not yet"."""
    snapshot: dict[str, Any] = {"type": "data"}

    if classification:
        snapshot["document"] = {
            "document_type": classification.get("document_type"),
            "classification_confidence": classification.get("confidence"),
        }

    if extraction:
        converted = (extraction.get("data") or {}).get("converted") or {}
        invoice = dict(converted.get("invoice_source") or {})
        invoice["supplier_id"] = (
            invoice.get("vendor_number") or invoice.get("supplier_id") or ""
        )
        snapshot["extraction_status"] = extraction.get("status")
        snapshot["fields"] = {
            **invoice,
            "line_items": converted.get("line_items", []),
            "field_locations": converted.get("field_locations", {}),
        }

    if triage:
        snapshot["review_required"] = bool(triage.get("review_required"))
        snapshot["missing_fields"] = triage.get("missing_fields", [])
        snapshot["blocking"] = compute_blocking(classification, extraction, triage)

    if matching or source_verdict:
        snapshot["checks"] = compute_checks(matching, source_verdict)

    if source_verdict:
        snapshot["sap"] = {
            "status": source_verdict.get("status"),
            "comparisons": source_verdict.get("comparisons", []),
            "discrepancies": source_verdict.get("discrepancies", []),
        }

    return snapshot
