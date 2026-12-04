"""Common status vocabulary shared by every agent and every step.

Agents and steps use the same Status constants so the orchestrator, the API and
the UI can read any of them the same way. Agent-specific labels live in each
agent's own outcome enum, which maps onto these constants.

This is the only status module. Check verdicts and engine job states are defined here too.
"""

from __future__ import annotations

from enum import StrEnum

# Check verdicts (returned by triage.checks and the finance rules).
PASS = "PASS"
FAIL = "FAIL"
UNKNOWN = "UNKNOWN"
NOT_CHECKED = "NOT_CHECKED"
NOT_APPLICABLE = "NOT_APPLICABLE"

# Engine job state (returned by the extraction engine, not an agent status).
COMPLETED = "COMPLETED"
JOB_FAILED = "JOB_FAILED"
JOB_UNKNOWN = "JOB_UNKNOWN"


class Status(StrEnum):
    WAITING = "WAITING"  # not finished: needs input, a decision, approval or a retry
    PROCESSING = "PROCESSING"  # running now
    SUCCESS = "SUCCESS"  # ran, no blocking issue
    FAILED = "FAILED"  # could not run, or has a blocking issue
    SKIPPED = "SKIPPED"  # not applicable to this document


# Only these feed the case decision. Anything else means the case is still open.
TERMINAL = frozenset({Status.SUCCESS, Status.FAILED, Status.SKIPPED})


class Severity(StrEnum):
    BLOCKING = "BLOCKING"  # the invoice cannot proceed until fixed
    DECISION = "DECISION"  # a person must decide before the case can continue
    REVIEW = "REVIEW"  # worth a look, does not stop the case
    INFO = "INFO"  # context only


def job_state(raw: object) -> str:
    """Map an engine's raw job status to a shared job state."""
    value = str(raw or "").strip().lower()
    if value in {"completed", "complete", "succeeded", "done"}:
        return COMPLETED
    if value in {"failed", "error", "cancelled"}:
        return JOB_FAILED
    return JOB_UNKNOWN
