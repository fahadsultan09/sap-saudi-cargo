from __future__ import annotations

from typing import Any


class TriageState(dict):
    """Pipeline state with attribute-style access."""

    def __getattr__(self, key: str) -> Any:
        try:
            return self[key]
        except KeyError:
            raise AttributeError(key)

    def __setattr__(self, key: str, value: Any) -> None:
        self[key] = value


def initial_state(
    *,
    file_path: str = "",
    file_name: str = "",
    classification_extraction: list[dict[str, Any]] | None = None,
    detailed_extraction: list[dict[str, Any]] | None = None,
    line_items: list[dict[str, Any]] | None = None,
    ai_core_classification: dict[str, Any] | None = None,
) -> TriageState:
    return TriageState(
        file_path=file_path,
        file_name=file_name,
        evidence=[],
        header_fields={},
        field_confidences={},
        field_flags={},
        line_items=list(line_items or []),
        missing_required_fields=[],
        low_confidence_fields=[],
        advisory_notes=[],
        duplicate_fields=[],
        review_required=False,
        review_reason=None,
        confidence=0.0,
        classification_extraction=list(classification_extraction or []),
        detailed_extraction=list(
            detailed_extraction or classification_extraction or []
        ),
        ai_core_classification=dict(ai_core_classification or {}),
    )
