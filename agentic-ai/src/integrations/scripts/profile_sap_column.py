"""List the values in SAP Excel export columns, to confirm codes before configuring them.

Usage:
    python scripts/profile_sap_column.py "<export>.xlsx" "<column>" ["<column>" ...]

Example:
    python scripts/profile_sap_column.py "data/sap_excel/EKBE - PO History.xlsx" \
        "Trans./event type" "PO History Category" "Movement Type"

Column names are the export headers, as in COLUMNS in integrations/sap_excel/reader.py.
"""

from __future__ import annotations

import sys
from collections import Counter

import pandas as pd


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    path, columns = argv[0], argv[1:]
    df = pd.read_excel(path, dtype=str, keep_default_na=False)
    print(f"{path}: {len(df)} rows")
    for column in columns:
        if column not in df.columns:
            print(f"\n{column}: not in this export")
            continue
        print(f"\n{column}")
        for value, count in Counter(df[column].str.strip()).most_common():
            label = repr(value) if value else "(blank)"
            print(f"  {label:<24} {count}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
