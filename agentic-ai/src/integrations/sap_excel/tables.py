"""Excel source for SAP tables: reads the exports in data/sap_excel.

The reader asks for rows by table and logical field name: rows(table, **where). This file maps
those names to the export headers in COLUMNS. To switch to OData later, write a source with the
same rows() method and pass it to SAPReader; nothing else changes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from ..sap_odata.client import ODataError

source = "SAP_EXCEL"

# Deletion indicators: EKPO/EKKO use "L", most other tables use "X".
DELETED = {"X", "L"}

FILES = {
    "vendor": "LFA1 - Supplier Master Data.xlsx",
    "bank": "LFBK - Vendor Master Bank Details.xlsx",
    "iban": "TIBAN - IBAN.xlsx",
    "invoice": "RBKP - Invoice Document Header.xlsx",
    "po_header": "EKKO - PO Header.xlsx",
    "po_items": "EKPO - PO Line Item.xlsx",
    "service_lines": "ESLL - Lines of Service Package.xlsx",
    "service_accounts": "ESKN - Service Account Assignment.xlsx",
    "ses": "ESSR - Service Entry Sheet Header Data.xlsx",
    "po_history": "EKBE - PO History.xlsx",
}

# table -> logical field -> column header in the export. Edit only this to change a mapping.
COLUMNS: dict[str, dict[str, str]] = {
    "vendor": {
        "vendor_id": "Supplier",
        "name": "Name",
        "country": "Country/Region Key",
    },
    "bank": {
        "vendor_id": "Supplier",
        "bank_country": "Bank Country/Region",
        "bank_key": "Bank Key",
        "account": "Bank Account",
    },
    "iban": {
        "bank_country": "Bank Country/Region",
        "bank_key": "Bank Key",
        "account": "Bank Account",
        "iban": "IBAN",
    },
    "invoice": {
        "number": "Invoice Document No.",
        "year": "Fiscal Year",
        "vendor_id": "Invoicing Party",
        "reference": "Reference",
        "company_code": "Company Code",
        "amount": "Gross Invoice Amount",
        "currency": "Currency",
        "reversal": "Reversed by",
    },
    "po_header": {
        "po": "Purchasing Document",
        "vendor_id": "Supplier",
        "company_code": "Company Code",
        "currency": "Currency",
        "deleted": "Deletion Indicator",
        "document_type": "Purchasing Doc. Type",
        "document_date": "Document Date",
        "status": "Status",
    },
    "po_items": {
        "po": "Purchasing Document",
        "item": "Item",
        "package": "Package number",
        "deleted": "Deletion Indicator",
        "short_text": "Short Text",
        "net_value": "Net Order Value",
    },
    "service_lines": {
        "package": "Package number",
        "line": "Line Number",
        "service_number": "External Service No.",
        "text": "Short Text",
        "quantity": "Quantity",
        "unit": "Base Unit of Measure",
        "gross_price": "Gross Price",
        "net_value": "Net Value",
        "tax_code": "Tax Code",
        "deleted": "Deletion Indicator",
    },
    "service_accounts": {
        "package": "Package number",
        "gl": "G/L Account",
        "cost_center": "Cost Center",
    },
    "ses": {
        "number": "Entry Sheet",
        "po": "Purchasing Document",
        "currency": "Currency",
        "approval": "Release indicator",
        "deleted": "Deletion indicator",
    },
    "po_history": {
        "po": "Purchasing Document",
        "item": "Item",
        "event_type": "Trans./event type",
        "history_category": "PO History Category",
        "movement_type": "Movement Type",
        "posting_date": "Posting Date",
        "quantity": "Quantity",
        "amount": "Amt.in Loc.Cur.",
        "currency": "Currency",
        "material_document": "Material Document",
    },
}

# SAP stores these keys zero-padded; Excel often drops the leading zeros. (table, field) -> width.
KEY_WIDTH: dict[tuple[str, str], int] = {
    ("vendor", "vendor_id"): 10,
    ("bank", "vendor_id"): 10,
    ("invoice", "vendor_id"): 10,
    ("po_header", "po"): 10,
    ("po_header", "vendor_id"): 10,
    ("po_items", "po"): 10,
    ("po_items", "item"): 5,
    ("po_items", "package"): 10,
    ("service_lines", "package"): 10,
    ("service_accounts", "package"): 10,
    ("ses", "po"): 10,
    ("ses", "number"): 10,
    ("po_history", "po"): 10,
    ("po_history", "item"): 5,
}


def pad(table: str, field: str, value: Any) -> str:
    """A key value with SAP's leading zeros restored."""
    text = clean_text(value)
    width = KEY_WIDTH.get((table, field))
    return text.zfill(width) if width and text.isdigit() else text


def clean_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def clean_amount(value: Any) -> str | None:
    """Keep an amount as an exact decimal string, or None when it is not a number."""
    from decimal import Decimal, InvalidOperation

    text = clean_text(value).replace(",", "")
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    return str(number) if number.is_finite() else None


class ExcelTables:
    """Rows from the Excel exports. Missing files or columns raise ODataError NOT_CONFIGURED."""

    source = source

    def __init__(self, base_dir: str | Path):
        self._base = Path(base_dir)
        self._frames: dict[str, pd.DataFrame] = {}

    def _frame(self, table: str) -> pd.DataFrame:
        if table not in self._frames:
            path = self._base / FILES[table]
            if not path.is_file():
                raise ODataError(
                    ODataError.NOT_CONFIGURED,
                    f"SAP Excel export not found: {path.name}",
                )
            df = pd.read_excel(path, dtype=str, keep_default_na=False)
            df = df.map(lambda v: v.strip() if isinstance(v, str) else v)
            missing = [c for c in COLUMNS[table].values() if c not in df.columns]
            if missing:
                raise ODataError(
                    ODataError.NOT_CONFIGURED,
                    f"{path.name} is missing columns {missing}; check COLUMNS in sap_excel/tables.py",
                )
            self._frames[table] = df
        return self._frames[table]

    def rows(self, table: str, **where: str) -> list[dict[str, str]]:
        """Rows of a table where each named logical field equals the given value."""
        columns = COLUMNS[table]
        df = self._frame(table)
        mask = pd.Series(True, index=df.index)
        for field, value in where.items():
            col = columns[field]
            wanted = pad(table, field, value)
            mask &= df[col].map(lambda v, t=table, f=field: pad(t, f, v)) == wanted
        return [
            {field: clean_text(row[col]) for field, col in columns.items()}
            for row in df[mask].to_dict("records")
        ]
