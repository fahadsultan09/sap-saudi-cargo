from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_TEXT = 2000

DocumentKind = Literal[
    "invoice",
    "credit_note",
    "payment_advice",
    "supporting_document",
    "reconciliation",
    "statement_of_account",
    "purchase_order_list",
    "general_correspondence",
    "other",
]
AgentStatus = Literal["completed", "skipped", "failed", "pending", "waiting"]
CheckState = Literal["PASS", "FAIL", "UNKNOWN", "NOT_RUN", "NOT_IMPLEMENTED"]
AgentName = Literal[
    "classifier",
    "scanner",
    "finance_rules",
    "verifier",
    "source_check",
    "reconciler",
    "plumb",
]


class ClassificationDecision(BaseModel):
    """Validated CLASSIFIER result. It is evidence, not an authorization decision."""

    model_config = ConfigDict(extra="allow")
    document_type: DocumentKind
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str = Field(default="", max_length=MAX_TEXT)

    @field_validator("document_type", mode="before")
    @classmethod
    def normalize_document_type(cls, value: Any) -> str:
        value = (
            str(value or "other").strip().lower().replace("-", "_").replace(" ", "_")
        )
        aliases = {"statement": "statement_of_account"}
        value = aliases.get(value, value)
        return value if value in DocumentKind.__args__ else "other"


class AgentTrace(BaseModel):
    agent: str
    status: AgentStatus
    duration_ms: int = Field(ge=0)
    summary: str = ""
    skip_reason: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)

    @field_validator("summary", mode="before")
    @classmethod
    def clip_summary(cls, value: Any) -> str:
        return "" if value is None else str(value)[:MAX_TEXT]

    @field_validator("skip_reason", mode="before")
    @classmethod
    def clip_skip_reason(cls, value: Any) -> str | None:
        return None if value is None else str(value)[:MAX_TEXT]


class Checks(BaseModel):
    vendor: CheckState = "NOT_RUN"
    po: CheckState = "NOT_RUN"
    tax: CheckState = "NOT_IMPLEMENTED"
    duplicate: CheckState = "NOT_IMPLEMENTED"


class AgentOutputs(BaseModel):
    """Full, unmodified output of each agent. None means the agent did not produce output."""

    model_config = ConfigDict(extra="allow")
    classifier: dict[str, Any] | None = None
    scanner: dict[str, Any] | None = None
    finance_rules: dict[str, Any] | None = None
    verifier: dict[str, Any] | None = None
    source_check: dict[str, Any] | None = None
    reconciler: dict[str, Any] | None = None
    plumb: dict[str, Any] | None = None


class ErrorInfo(BaseModel):
    stage: str
    message: str
    trace: list[AgentTrace] = Field(default_factory=list)


class AgentWorkflowResult(BaseModel):
    ok: bool = True
    error: ErrorInfo | None = None
    checks: Checks = Field(default_factory=Checks)
    agents: AgentOutputs = Field(default_factory=AgentOutputs)

    # Kept for compatibility. Migrate callers to `agents` and `checks`, then remove.
    classification: dict[str, Any] = Field(default_factory=dict)
    extraction: dict[str, Any] = Field(default_factory=dict)
    triage: dict[str, Any] = Field(default_factory=dict)
    agent_trace: list[AgentTrace] = Field(default_factory=list)
    validation: dict[str, Any] = Field(default_factory=dict)
    matching: dict[str, Any] = Field(default_factory=dict)
    investigation: dict[str, Any] = Field(default_factory=dict)
    reconciliation: dict[str, Any] = Field(default_factory=dict)


# Stream events. Validate each one before sending it to the frontend.
class StepEvent(BaseModel):
    type: Literal["step"] = "step"
    step: AgentTrace


class OutputEvent(BaseModel):
    type: Literal["output"] = "output"
    agent: AgentName
    output: dict[str, Any]


class CheckEvent(BaseModel):
    type: Literal["check"] = "check"
    check: dict[str, Any]
