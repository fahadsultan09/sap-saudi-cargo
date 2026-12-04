"""Uniform result shape for every agent.

Layers:
  AgentResult  - the whole agent (status derived from its steps)
    Step       - one functionality shown in the UI (its own status)
      Issue    - one finding inside a step (severity drives the case)

Each agent defines an outcome enum and a map from outcome to Status. make_step()
uses that map, so a step can never carry a status that contradicts its outcome.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any

from shared.status import Severity, Status


@dataclass(frozen=True)
class Issue:
    code: str  # stable, e.g. "GROSS_MISMATCH", "POSSIBLE_DUPLICATE"
    severity: Severity
    message: str = ""


@dataclass(frozen=True)
class Step:
    code: str  # stable, e.g. "NET_AMOUNT", "DUPLICATE_CHECK"
    label: str  # shown in the UI, e.g. "Net amount"
    status: Status
    outcome: StrEnum  # agent-specific outcome this status came from
    mandatory: bool
    reason: str  # one line under the label; always set, even when skipped
    needs_review: bool = False  # amber "!" in the UI
    issues: tuple[Issue, ...] = ()
    detail_ref: str | None = None  # which "See ..." panel to open; None = no link
    detail: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AgentResult:
    agent: str
    status: Status
    reason: str
    steps: tuple[Step, ...] = ()
    data: Mapping[str, Any] = field(default_factory=dict)
    duration_ms: int = 0

    @property
    def issues(self) -> tuple[Issue, ...]:
        return tuple(issue for step in self.steps for issue in step.issues)

    @property
    def blocking_issues(self) -> tuple[Issue, ...]:
        return tuple(
            issue
            for step in self.steps
            if step.mandatory
            for issue in step.issues
            if issue.severity is Severity.BLOCKING
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def make_step(
    *,
    code: str,
    label: str,
    outcome: StrEnum,
    outcome_status: Mapping[StrEnum, Status],
    mandatory: bool,
    reason: str,
    **extra: Any,
) -> Step:
    """Build a Step whose status comes from its outcome. Fails loudly on an unmapped outcome."""
    try:
        status = outcome_status[outcome]
    except KeyError as exc:
        raise ValueError(f"{code}: outcome {outcome!r} has no status mapping") from exc
    return Step(
        code=code,
        label=label,
        status=status,
        outcome=outcome,
        mandatory=mandatory,
        reason=reason,
        **extra,
    )


def derive_status(steps: tuple[Step, ...], *, gate_open: bool = False) -> Status:
    """Agent status from its steps. Only mandatory steps decide it; optional steps never do.

    FAILED   any mandatory step failed
    WAITING  a mandatory step is waiting, needs a DECISION issue, or a human gate is open
    PROCESSING any mandatory step is running
    SKIPPED  every step was skipped (agent does not apply)
    SUCCESS  every mandatory step is SUCCESS or SKIPPED
    """
    if not steps:
        return Status.SKIPPED

    mandatory = [step for step in steps if step.mandatory]

    if any(step.status is Status.FAILED for step in mandatory):
        return Status.FAILED

    needs_decision = any(
        issue.severity is Severity.DECISION
        for step in mandatory
        for issue in step.issues
    )
    if (
        gate_open
        or needs_decision
        or any(step.status is Status.WAITING for step in mandatory)
    ):
        return Status.WAITING

    if any(step.status is Status.PROCESSING for step in mandatory):
        return Status.PROCESSING

    if all(step.status is Status.SKIPPED for step in steps):
        return Status.SKIPPED

    return Status.SUCCESS


def build_result(
    *,
    agent: str,
    steps: tuple[Step, ...],
    reason: str,
    data: Mapping[str, Any] | None = None,
    duration_ms: int = 0,
    gate_open: bool = False,
) -> AgentResult:
    """Assemble an AgentResult with its status derived from the steps."""
    return AgentResult(
        agent=agent,
        status=derive_status(steps, gate_open=gate_open),
        reason=reason,
        steps=steps,
        data=dict(data or {}),
        duration_ms=duration_ms,
    )
