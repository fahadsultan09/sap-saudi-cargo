from __future__ import annotations

import json
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class DocumentType(str, Enum):
    """Values match the shared DocumentKind values exactly."""

    INVOICE = "invoice"
    CREDIT_NOTE = "credit_note"
    PAYMENT_ADVICE = "payment_advice"
    STATEMENT = "statement_of_account"
    SUPPORTING_DOCUMENT = "supporting_document"
    RECONCILIATION = "reconciliation"
    PURCHASE_ORDER_LIST = "purchase_order_list"
    GENERAL_CORRESPONDENCE = "general_correspondence"
    OTHER = "other"


class TriageResult(BaseModel):
    """Result of the deterministic finance rules."""

    model_config = ConfigDict(use_enum_values=True)

    document_type: DocumentType
    extracted_header_fields: dict[str, Any] = Field(default_factory=dict)
    field_flags: dict[str, dict[str, Any]] = Field(default_factory=dict)
    line_items: list[dict[str, Any]] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    evidence: list[str] = Field(default_factory=list)
    review_required: bool
    review_reason: Optional[str] = None
    missing_fields: list[str] = Field(default_factory=list)
    low_confidence_fields: list[str] = Field(default_factory=list)
    advisory_notes: list[str] = Field(default_factory=list)
    finance_rules: list[dict[str, Any]] = Field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, default=str, ensure_ascii=False)
