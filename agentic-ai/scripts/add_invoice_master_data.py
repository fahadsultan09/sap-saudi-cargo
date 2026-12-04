#!/usr/bin/env python3
"""Add the vendors and bank accounts from two extracted invoices to the SAP Excel exports.

Usage, from the agentic-ai folder:
    PYTHONPATH=src python scripts/add_invoice_master_data.py --dry-run
    PYTHONPATH=src python scripts/add_invoice_master_data.py

Adds to: LFA1 (supplier master), LFBK (bank accounts), TIBAN (IBAN). Rows that already exist are skipped.
The rows are written through scripts/append_sap_rows.py.

Not added: invoice headers (RBKP). RBKP holds invoices already posted in SAP, and the duplicate check
treats any row there as booked. These two invoices are not posted, so adding them would flag the next
upload of the same invoice as a duplicate. Add them only once they are posted.

Vendor numbers below are placeholders: SAP assigns the real number. Change them before a real run.
"""

from __future__ import annotations

import argparse
import csv
import subprocess
import sys
import tempfile
from pathlib import Path

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]  # the agentic-ai folder

APPEND_SCRIPT = Path(__file__).resolve().parent / "append_sap_rows.py"

# Field names match COLUMNS in integrations/sap_reader.py.
ROWS: dict[str, list[dict[str, str]]] = {
    # GMR Airports Limited, India. GSTIN is held in Tax Number 1, the field the tax ID lookup reads.
    # CRS Airline's Representatives S.L, Spain. The tax ID is kept as printed: B-62886189.
    "vendor": [
        {
            "vendor_id": "0000100005",
            "name": "GMR AIRPORTS LIMITED",
            "country": "IN",
            "tax_id_1": "07AABCG8889P3ZJ",
            "tax_id_2": "",
        },
        {
            "vendor_id": "0000100006",
            "name": "CRS AIRLINE'S REPRESENTATIVES S.L",
            "country": "ES",
            "tax_id_1": "B-62886189",
            "tax_id_2": "",
        },
    ],
    "bank": [
        # GMR: HDFC Bank, IFSC HDFC0000280, account from the invoice note. No IBAN on the invoice.
        {
            "vendor_id": "0000100005",
            "bank_country": "IN",
            "bank_key": "HDFC0000280",
            "account": "50200110438960",
        },
        # CRS: Banco de Sabadell. Bank key is bank code 0081 plus branch 0140, from the IBAN.
        {
            "vendor_id": "0000100006",
            "bank_country": "ES",
            "bank_key": "00810140",
            "account": "0001078212",
        },
    ],
    "iban": [
        {
            "bank_country": "ES",
            "bank_key": "00810140",
            "account": "0001078212",
            "iban": "ES3900810140880001078212",
        },
    ],
}

# SAP table name for each logical table, as the append script uses it.
TABLE_FOR = {"vendor": "vendor", "bank": "bank", "iban": "iban"}


def write_csv(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--sap-dir", type=Path, default=PROJECT_ROOT / "data" / "sap_excel"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="show what would be added, write nothing"
    )
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        for logical, rows in ROWS.items():
            csv_path = Path(tmp) / f"{logical}.csv"
            write_csv(csv_path, rows)
            command = [
                sys.executable,
                str(APPEND_SCRIPT),
                "--table",
                TABLE_FOR[logical],
                "--rows",
                str(csv_path),
                "--sap-dir",
                str(args.sap_dir),
            ]
            if args.dry_run:
                command.append("--dry-run")
            result = subprocess.run(command, check=False)
            if result.returncode != 0:
                return result.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
