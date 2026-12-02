"""Per-invoice stage status, updated one agent at a time.

Typical use inside the orchestrator:

    status = new_status(invoice_id)
    ...
    # after each agent finishes (e.g. inside record()):
    apply_agent(status, entry.agent, entry.status, agent_output)

Backend steps (approval, posting, reconciliation) call update_stage directly:

    update_stage(status, "post", completed=True, outcome="PASS", detail="SAP doc 5100012345")

Only this module decides stage outcomes. Nothing else should compute them.
"""
from __future__ import annotations

from typing import Any

STAGES = (
    "receive", "acquire", "secure",             # intake, set by the backend
    "classify", "extract", "observe_sap",       # agents
    "match", "decide", "investigate",
    "confirm", "approve", "post", "reconcile", "inform",
)

OUTCOMES = ("PASS", "FAIL", "REVIEW", "UNKNOWN", "NOT_RUN", "NOT_FOUND_COMPLETE")

# Every stage here must be PASS before an invoice can be posted.
POSTABLE_REQUIRES = ("observe_sap", "match", "decide", "investigate", "approve")

# Agent name in lowercase -> stage. Trace names such as "CLASSIFIER" are lowercased before lookup.
AGENT_TO_STAGE = {
    "classifier": "classify",
    "scanner": "extract",
    "source_check": "observe_sap",
    "verifier": "match",
    "finance_rules": "decide",
    "reconciler": "investigate",
    "plumb": "reconcile",
}

# Agents whose failure is a hard FAIL. Other agents' failures are UNKNOWN (we don't know the answer).
HARD_FAIL_AGENTS = {"classifier", "scanner", "finance_rules"}


def _blank() -> dict[str, Any]:
    return {"completed": False, "outcome": "NOT_RUN", "detail": None}


def new_status(invoice_id: str) -> dict[str, Any]:
    status: dict[str, Any] = {
        "invoice_id": invoice_id,
        "current_stage": None,
        "stages": {name: _blank() for name in STAGES},
        "summary": {},
    }
    status["summary"] = recompute_summary(status)
    return status


def update_stage(
    status: dict[str, Any],
    stage: str,
    *,
    completed: bool,
    outcome: str,
    detail: str | None = None,
) -> dict[str, Any]:
    """Overwrite one stage and recompute the summary. Calling it twice replaces the first result."""
    if stage not in STAGES:
        raise ValueError(f"unknown stage: {stage}")
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown outcome: {outcome}")
    status["stages"][stage] = {"completed": completed, "outcome": outcome, "detail": detail}
    status["current_stage"] = stage
    status["summary"] = recompute_summary(status)
    return status


def recompute_summary(status: dict[str, Any]) -> dict[str, Any]:
    outcomes = {name: s["outcome"] for name, s in status["stages"].items()}
    values = outcomes.values()
    has_failure = "FAIL" in values
    review_required = "REVIEW" in values
    not_found = "NOT_FOUND_COMPLETE" in values
    posted = outcomes["post"] == "PASS"
    can_post = (
        not posted
        and not has_failure
        and not review_required
        and not not_found
        and all(outcomes[s] == "PASS" for s in POSTABLE_REQUIRES)
    )
    return {
        "has_failure": has_failure,
        "review_required": review_required,
        "blocked": has_failure or review_required or not_found,
        "can_post": can_post,
        "posted": posted,
    }


def apply_agent(
    status: dict[str, Any],
    agent: str,
    trace_status: str,
    output: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Update the stage for one finished agent. `output` is that agent's result dict."""
    name = agent.lower()
    stage = AGENT_TO_STAGE.get(name)
    if stage is None:
        raise ValueError(f"no stage for agent: {agent}")
    output = output or {}
    outcome, detail = _outcome_for(name, trace_status, output)
    return update_stage(
        status,
        stage,
        completed=trace_status == "completed",
        outcome=outcome,
        detail=detail,
    )


def _outcome_for(name: str, trace_status: str, output: dict[str, Any]) -> tuple[str, str | None]:
    if trace_status == "skipped":
        return "NOT_RUN", output.get("skip_reason")
    if trace_status == "failed":
        fail = "FAIL" if name in HARD_FAIL_AGENTS else "UNKNOWN"
        return fail, output.get("error_type")

    if name == "classifier":
        return "PASS", None

    if name == "scanner":
        return ("PASS" if output.get("status", "completed") == "completed" else "FAIL"), None

    if name == "finance_rules":
        return _rule_outcome(output), None

    if name == "source_check":
        outcome = {"MATCH": "PASS", "MISMATCH": "FAIL", "NOT_FOUND": "NOT_FOUND_COMPLETE"}.get(
            output.get("status"), "UNKNOWN"
        )
        return outcome, output.get("summary")

    if name == "verifier":
        result = output.get("result")
        return (result if result in {"PASS", "FAIL"} else "UNKNOWN"), None

    if name == "reconciler":
        state = output.get("status")
        if state == "NEEDS_INVESTIGATION":
            return "REVIEW", None
        if state in (None, "ERROR"):
            return "UNKNOWN", None
        return "PASS", None

    if name == "plumb":
        state = output.get("status")
        if state == "INSUFFICIENT_INPUT":
            return "NOT_RUN", None
        if state == "ERROR":
            return "FAIL", None
        return "PASS", None

    raise ValueError(f"no outcome rule for agent: {name}")


def _rule_outcome(output: dict[str, Any]) -> str:
    """A failed rule is FAIL. Missing required fields or a review request is REVIEW. Otherwise PASS."""
    outcomes = []
    for rule in output.get("finance_rules", output.get("rules", [])):
        outcomes.append(rule.get("outcome") or (rule.get("present") or {}).get("outcome"))
    if "FAIL" in outcomes:
        return "FAIL"
    if output.get("review_required") or output.get("missing_fields"):
        return "REVIEW"
    return "PASS"
