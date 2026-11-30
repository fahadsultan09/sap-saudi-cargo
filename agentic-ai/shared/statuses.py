"""One status vocabulary for every agent, engine, and API response.

status : StepStatus  - did this step, job, or agent run finish? (completed | skipped | failed)
result : CheckState  - what did a check decide?                  (PASS | FAIL | UNKNOWN | NOT_RUN | NOT_IMPLEMENTED)
"""
from __future__ import annotations

from typing import Final, Literal

COMPLETED: Final = "completed"
SKIPPED: Final = "skipped"
FAILED: Final = "failed"
StepStatus = Literal["completed", "skipped", "failed"]

PASS: Final = "PASS"
FAIL: Final = "FAIL"
UNKNOWN: Final = "UNKNOWN"
NOT_RUN: Final = "NOT_RUN"
NOT_IMPLEMENTED: Final = "NOT_IMPLEMENTED"
WARNING: Final = "WARNING"  # rule outcome only: advisory, never blocks
CheckState = Literal["PASS", "FAIL", "UNKNOWN", "NOT_RUN", "NOT_IMPLEMENTED"]

# SAP comparison results mapped onto CheckState.
COMPARISON_TO_CHECK: Final = {
    "MATCH": PASS,
    "MISMATCH": FAIL,
    "NOT_FOUND": UNKNOWN,
    "NOT_ON_INVOICE": UNKNOWN,
    "ERROR": UNKNOWN,
}

