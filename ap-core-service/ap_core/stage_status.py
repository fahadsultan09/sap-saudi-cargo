"""AP Core: computes and saves each case's stage status from what AP Core already stores.

Stage logic lives in stage_status_core.py (copied from ap_stage_status/stage_status.py).
This module reads the saved case and writes validation["stage_status"] back into it.
"""
from __future__ import annotations

from typing import Any

from .db import dumps, loads
from .stage_status_core import apply_agent, new_status, update_stage

# Case status -> approve stage. Set by AP Core's approval routes and read here on every refresh.
APPROVE_OUTCOME = {
    "APPROVED": "PASS",
    "POSTED": "PASS",
    "READY_FOR_APPROVAL": "REVIEW",
    "PENDING_APPROVAL": "REVIEW",
    "RETURNED": "REVIEW",
    "REJECTED": "FAIL",
}


def build_stage_status(case_id: str, case_status: str, validation: dict[str, Any]) -> dict[str, Any]:
    status = new_status(case_id)
    matching = validation.get("matching") or validation.get("verifier_matching") or {}

    for entry in validation.get("agent_trace") or []:
        name = entry.get("agent", "")
        details = entry.get("details") or {}
        trace_status = entry.get("status", "completed")
        if name == "CLASSIFIER":
            output: dict[str, Any] = {}
        elif name == "SCANNER":
            output = {"status": "completed" if trace_status == "completed" else "failed"}
        elif name == "FINANCE_RULES":
            output = {
                "review_required": details.get("review_required"),
                "finance_rules": details.get("rules", []),
                "missing_fields": details.get("missing_fields", []),
            }
        elif name == "VERIFIER":
            output = matching
        elif name == "SOURCE_CHECK":
            output = validation.get("source_verdict") or {}
        elif name == "RECONCILER":
            output = validation.get("investigation") or {}
        elif name == "PLUMB":
            output = {}
        else:
            continue
        try:
            apply_agent(status, name, trace_status, output)
        except ValueError:
            continue  # an agent name this module does not know: skip it, do not fail the case

    # AP Core's own checks can block a case even when every agent passed (missing fields, duplicates).
    blocking = list(validation.get("blocking") or [])
    if (validation.get("missing_fields") or blocking) and status["stages"]["decide"]["outcome"] == "PASS":
        update_stage(status, "decide", completed=True, outcome="REVIEW",
                     detail="; ".join(blocking) or "required fields missing")

    if validation.get("processor_review"):
        update_stage(status, "confirm", completed=True, outcome="PASS", detail="Reviewed by processor")

    approve = APPROVE_OUTCOME.get(case_status)
    if approve:
        update_stage(status, "approve", completed=approve == "PASS", outcome=approve, detail=case_status)

    return status


def refresh_stage_status(c, case_id: str) -> dict[str, Any]:
    """Recompute and save the stage status. Call inside the same transaction as the change it reflects."""
    row = c.execute("SELECT status, validation_json FROM cases WHERE id=?", (case_id,)).fetchone()
    if not row:
        return {}
    validation = loads(row["validation_json"], {})
    stage = build_stage_status(case_id, row["status"], validation)
    validation["stage_status"] = stage
    c.execute("UPDATE cases SET validation_json=? WHERE id=?", (dumps(validation), case_id))
    return stage
