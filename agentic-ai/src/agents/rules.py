from __future__ import annotations

from typing import Any

from shared.statuses import COMPLETED


class DeterministicTriageRules:
    """FINANCE_RULES: deterministic rules. Not an LLM agent."""

    name = "FINANCE_RULES"

    def run(
        self,
        *,
        file_name: str,
        classification: dict[str, Any],
        converted: dict[str, Any],
    ) -> dict[str, Any]:
        from triage.runner import run_triage

        output = dict(
            run_triage(
                classification_extraction=converted.get(
                    "classification_extraction", []
                ),
                detailed_extraction=converted.get("detailed_extraction", []),
                line_items=converted.get("line_items", []),
                file_name=file_name,
                ai_core_classification=classification,
            )
        )
        output["status"] = COMPLETED
        output["review_required"] = bool(output.get("review_required", False))
        output.setdefault("review_reason", None)
        output.setdefault("finance_rules", [])
        output.setdefault("missing_fields", [])
        output.setdefault("low_confidence_fields", [])
        output.setdefault("advisory_notes", [])
        output.setdefault("confidence", None)
        return output
