"""Patches AP Core's main.py to keep the case stage status up to date.

Usage:  python3 apply_stage_status.py path/to/ap_core/main.py
Checks every anchor first. If any anchor is missing or appears more than once, nothing is written.
"""
import sys
from pathlib import Path

IMPORT_ANCHOR = "from .review_checks import review_exceptions\n"
IMPORT_NEW = IMPORT_ANCHOR + "from .stage_status import refresh_stage_status\n"

# End of route_case's audit event: refresh after every routing change (extraction, corrections, review).
ROUTE_ANCHOR = (
    '        {"status": next_status, "blocking": merged_validation["blocking"]},\n'
    "        correlation_id,\n"
    "    )\n"
)
ROUTE_NEW = ROUTE_ANCHOR + "    refresh_stage_status(c, case_id)\n"

# Human approval / return / reject in decide().
DECIDE_ANCHOR = (
    "            (target, reason, stamp, case_id),\n"
    "        )\n"
)
DECIDE_NEW = DECIDE_ANCHOR + "        refresh_stage_status(c, case_id)\n"

# Processor review / flag / rerun.
PROCESSOR_ANCHOR = (
    "            (target, dumps(validation), reason, actor.user_id, now(), case_id),\n"
    "        )\n"
)
PROCESSOR_NEW = PROCESSOR_ANCHOR + "        refresh_stage_status(c, case_id)\n"

EDITS = [
    (IMPORT_ANCHOR, IMPORT_NEW),
    (ROUTE_ANCHOR, ROUTE_NEW),
    (DECIDE_ANCHOR, DECIDE_NEW),
    (PROCESSOR_ANCHOR, PROCESSOR_NEW),
]


def main(path: str) -> None:
    p = Path(path)
    text = p.read_text()
    if "refresh_stage_status" in text:
        sys.exit("Already patched: refresh_stage_status is present.")
    for anchor, _ in EDITS:
        count = text.count(anchor)
        if count != 1:
            sys.exit(f"Anchor found {count} times (need exactly 1). Nothing written:\n{anchor}")
    for anchor, new in EDITS:
        text = text.replace(anchor, new)
    p.write_text(text)
    print(f"Patched {p}. Copy stage_status.py and stage_status_core.py into the same app/ package.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
