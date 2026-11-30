"""Turn the reviewed Excel message catalog into clients/<client>/messages.json.

Usage (any Python with openpyxl):
  python clients/import_messages.py <Message-Catalog.xlsx> [clients/saudi-cargo/messages.json]

Reads the 'Messages' sheet: Code, Agent, Type, Current message (technical), Friendly message. Rows without a
friendly message are skipped (the agents keep their built-in wording for them). Placeholders in the friendly
message must exist in the technical message; any problem stops the import and is listed.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from openpyxl import load_workbook

PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")
TYPES = {"success", "warning", "error", "info"}


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    source = Path(sys.argv[1])
    target = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parent / "saudi-cargo" / "messages.json"
    sheet = load_workbook(source, data_only=True)["Messages"]
    header = [str(c.value or "") for c in sheet[1]]

    def col(prefix: str) -> int:
        return next(i for i, h in enumerate(header) if h.startswith(prefix))

    c_code, c_agent, c_type, c_tech, c_msg = col("Code"), col("Agent"), col("Type"), col("Current message"), col("Friendly")
    entries, problems, seen, skipped = [], [], set(), 0
    for row in sheet.iter_rows(min_row=2, values_only=True):
        code = str(row[c_code] or "").strip()
        if not code:
            continue
        message = str(row[c_msg] or "").strip()
        if not message:
            skipped += 1
            continue
        technical = str(row[c_tech] or "").strip()
        kind = str(row[c_type] or "").strip().lower()
        if code in seen:
            problems.append(f"{code}: appears twice")
        seen.add(code)
        if kind not in TYPES:
            problems.append(f"{code}: type '{kind}' must be one of {sorted(TYPES)}")
        extra = set(PLACEHOLDER.findall(message)) - set(PLACEHOLDER.findall(technical))
        if extra:
            problems.append(f"{code}: wording uses {sorted(extra)} which the original message does not have")
        entries.append({"code": code, "agent": str(row[c_agent] or ""), "type": kind, "technical": technical, "message": message})
    if problems:
        print("Not imported. Fix these in the Excel file:\n  " + "\n  ".join(problems))
        return 1
    target.write_text(json.dumps({"version": 1, "source": source.name, "messages": entries}, indent=2, ensure_ascii=False) + "\n",
                      encoding="utf-8")
    print(f"Wrote {len(entries)} messages to {target} ({skipped} rows without wording skipped)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
