"""Print the comparison log side by side.

Usage: python tools/compare_report.py logs/assistant_compare.jsonl
"""

import json
import sys
from collections import OrderedDict


def main(path: str) -> None:
    groups: "OrderedDict[str, list[dict]]" = OrderedDict()
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                row = json.loads(line)
                groups.setdefault(row["question"], []).append(row)

    for question, rows in groups.items():
        print("=" * 80)
        print("QUESTION:", question)
        first = rows[0]
        print(f"\n[primary] {first.get('primary_answer')}")
        print(f"          tools: {[t['tool'] for t in (first.get('primary_trace') or [])]}")
        for row in rows:
            print(f"\n[{row['provider']} / {row['model']}] {row.get('seconds')}s")
            if row.get("error"):
                print(f"  ERROR: {row['error']}")
            else:
                print(f"  {row.get('answer')}")
                print(f"  tools: {[t['tool'] for t in (row.get('trace') or [])]}")
                print(f"  cites: {row.get('cites')}")
        print()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
