#!/usr/bin/env python3
"""Append rows from a CSV file to one SAP Excel export in data/sap_excel.

Usage, from the agentic-ai folder:
    PYTHONPATH=src python scripts/append_sap_rows.py --table po_history --rows rows/ekbe.csv --dry-run
    PYTHONPATH=src python scripts/append_sap_rows.py --table po_history --rows rows/ekbe.csv

The CSV header row can use the logical names from integrations/sap_reader.py COLUMNS (for example
po, item, event_type) or the export headers (for example "Purchasing Document"). Columns that are left
out stay blank. A row whose key already exists in the export is skipped, as is a repeated row in the
CSV. The first time a file changes it is copied to <name>.xlsx.bak.

Tables: vendor, bank, iban, invoice, po_header, po_release, po_items, service_lines, service_accounts,
ses, po_history, release_strategy, release_code, release_users.
"""

from __future__ import annotations

import argparse
import csv
import shutil
import sys
from pathlib import Path

import pandas as pd

from integrations.sap_reader import COLUMNS, FILES, PROJECT_ROOT, pad

# The key that identifies a row, as logical field names. Rows with the same key are duplicates.
KEYS: dict[str, tuple[str, ...]] = {
    "vendor": ("vendor_id",),
    "bank": ("vendor_id", "bank_key", "account"),
    "iban": ("bank_country", "bank_key", "account"),
    "invoice": ("number", "year"),
    "po_header": ("po",),
    "po_release": ("po",),
    "po_items": ("po", "item"),
    "service_lines": ("package", "line"),
    "service_accounts": ("package", "gl", "cost_center"),
    "ses": ("number",),
    "po_history": ("po", "item", "material_document", "history_category", "event_type"),
    "release_strategy": ("release_group", "strategy"),
    "release_code": ("release_group", "code"),
    "release_users": ("release_group", "code", "plant", "user"),
}


def key_of(table: str, record: dict[str, str]) -> tuple[str, ...]:
    return tuple(pad(table, field, record.get(field, "")) for field in KEYS[table])


def read_csv_rows(table: str, path: Path) -> list[dict[str, str]]:
    """Each CSV row as logical field names. Unknown headers stop the run with a list of them."""
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []
        logical_by_export = {export: field for field, export in COLUMNS[table].items()}
        mapping: dict[str, str] = {}
        unknown: list[str] = []
        for header in headers:
            name = header.strip()
            if name in COLUMNS[table]:
                mapping[header] = name
            elif name in logical_by_export:
                mapping[header] = logical_by_export[name]
            else:
                unknown.append(name)
        if unknown:
            raise SystemExit(
                f"{path.name}: headers not in {table}: {', '.join(unknown)}. "
                f"Use logical names ({', '.join(COLUMNS[table])}) or export headers."
            )
        rows = []
        for raw in reader:
            rows.append(
                {mapping[h]: (raw[h] or "").strip() for h in headers if h in mapping}
            )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--table", required=True, choices=sorted(KEYS))
    parser.add_argument(
        "--rows", required=True, type=Path, help="CSV file with the rows to append"
    )
    parser.add_argument(
        "--sap-dir", type=Path, default=PROJECT_ROOT / "data" / "sap_excel"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="show what would be added, write nothing"
    )
    args = parser.parse_args()

    table = args.table
    path = args.sap_dir / FILES[table]
    rows = read_csv_rows(table, args.rows)
    if not rows:
        print(f"{args.rows.name}: no rows")
        return 0

    existing = (
        pd.read_excel(path, dtype=str, keep_default_na=False).map(
            lambda v: v.strip() if isinstance(v, str) else v
        )
        if path.exists()
        else pd.DataFrame()
    )
    existing_keys = {
        key_of(
            table, {f: str(row.get(h, "")).strip() for f, h in COLUMNS[table].items()}
        )
        for _, row in existing.iterrows()
    }

    to_add: list[dict[str, str]] = []
    skipped = 0
    for row in rows:
        key = key_of(table, row)
        if key in existing_keys:
            skipped += 1
            continue
        existing_keys.add(key)
        to_add.append(row)

    print(f"{path.name}: {len(to_add)} to add, {skipped} already present")
    for row in to_add:
        print("  + " + ", ".join(f"{f}={v}" for f, v in row.items() if v))

    if args.dry_run or not to_add:
        return 0

    new_df = pd.DataFrame(
        [{COLUMNS[table][f]: v for f, v in row.items()} for row in to_add]
    )
    headers = list(existing.columns) + [
        h for h in COLUMNS[table].values() if h not in existing.columns
    ]
    out = (
        pd.concat([existing, new_df], ignore_index=True)
        .reindex(columns=headers)
        .fillna("")
    )

    args.sap_dir.mkdir(parents=True, exist_ok=True)
    if path.exists():
        backup = path.with_name(path.name + ".bak")
        if not backup.exists():
            shutil.copy2(path, backup)
    out.to_excel(path, index=False, engine="openpyxl")
    print(f"saved {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
