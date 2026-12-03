"""SAP reading for the SCANNER and VERIFIER: one file for every source.

Contents:
  - Excel tables: reads the exports in data/sap_excel. COLUMNS maps logical field names to the
    export headers; edit only COLUMNS and FILES to change a mapping.
  - SAPReader: the PO, vendor, bank, service-entry-sheet, invoice, candidate-search and history
    logic. It asks its table source for rows by table and logical field name, and returns plain
    dictionaries, so callers never see SAP or export column names.
  - build_sap_reader(): chooses the source from SAP_SOURCE (excel now; odata later).

ODataSAPReader (sap_odata/reader.py) is still a separate class with the same methods. It moves
onto this file's SAPReader when OData is switched on.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Protocol

import pandas as pd

from .sap_excel.po_history import load_codes_from_env, summarise_history
from .sap_odata.client import ODataError
from .sap_odata.config import ODataConfig
from .sap_odata.reader import ODataSAPReader

log = logging.getLogger("sap_source")

SOURCES = ("excel", "odata")
PROJECT_ROOT = Path(__file__).resolve().parents[2]  # the agentic-ai folder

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

# table -> logical field -> column header in the export.
COLUMNS: dict[str, dict[str, str]] = {
    "vendor": {
        "vendor_id": "Supplier",
        "name": "Name",
        "country": "Country/Region Key",
        "tax_id": "VAT Registration No.",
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


def clean_text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def clean_amount(value: Any) -> str | None:
    """Keep an amount as an exact decimal string, or None when it is not a number."""
    text = clean_text(value).replace(",", "")
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    return str(number) if number.is_finite() else None


def pad(table: str, field: str, value: Any) -> str:
    """A key value with SAP's leading zeros restored."""
    text = clean_text(value)
    width = KEY_WIDTH.get((table, field))
    return text.zfill(width) if width and text.isdigit() else text


class TableSource(Protocol):
    source: str

    def rows(self, table: str, **where: str) -> list[dict[str, str]]: ...


class ExcelTables:
    """Rows from the Excel exports. Missing files or columns raise ODataError NOT_CONFIGURED."""

    source = "SAP_EXCEL"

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
                    f"{path.name} is missing columns {missing}; check COLUMNS in sap_reader.py",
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


def _single(values: Iterable[str]) -> str | None:
    distinct = {v for v in values if v}
    return next(iter(distinct)) if len(distinct) == 1 else None


class SAPReader:
    def __init__(self, tables: TableSource, *, config: ODataConfig | None = None):
        self._tables = tables
        # Business settings (accepted SES status, amount tolerance, company code rule) are shared
        # with the OData path, so both sources agree on what "accepted" means.
        self.config = config or ODataConfig.from_env()
        self._accepted = self.config.ses_accepted_status
        self._history_codes = load_codes_from_env()

    # ---- vendor master and vendor bank ----------------------------------------------------
    def get_vendor(self, vendor_id: str) -> dict[str, Any] | None:
        rows = self._tables.rows("vendor", vendor_id=vendor_id)
        if not rows:
            return None
        r = rows[0]
        return {
            "vendor_id": pad("vendor", "vendor_id", vendor_id),
            "name": r["name"],
            "country": r["country"].upper(),
        }

    def find_vendor_by_tax_id(self, tax_id: str) -> str | None:
        wanted = "".join(str(tax_id or "").split())
        if not wanted:
            return None
        matches = [
            row["vendor_id"]
            for row in self._vendor_rows()  # same table access get_vendor uses
            if "".join(row["tax_id"].split()) == wanted
        ]
        return matches[0] if len(matches) == 1 else None

    def get_vendor_bank_accounts(self, vendor_id: str) -> list[dict[str, Any]]:
        """Bank accounts with the IBAN joined from TIBAN on country, bank key and account."""
        accounts = []
        for bank in self._tables.rows("bank", vendor_id=vendor_id):
            ibans = [
                "".join(t["iban"].split()).upper()
                for t in self._tables.rows(
                    "iban",
                    bank_country=bank["bank_country"],
                    bank_key=bank["bank_key"],
                    account=bank["account"],
                )
            ]
            for iban in ibans or [""]:
                accounts.append(
                    {
                        "bank_key": bank["bank_key"],
                        "account": bank["account"],
                        "iban": iban,
                    }
                )
        return accounts

    # ---- PO header, items, service lines and entry sheets --------------------------------------
    def _po_header(self, po: str) -> dict[str, str] | None:
        rows = self._tables.rows("po_header", po=po)
        return rows[0] if rows else None

    def get_po_service_lines(self, po_number: str) -> list[dict[str, Any]]:
        po = pad("po_items", "po", po_number)
        header = self._po_header(po)
        currency = header["currency"] if header else ""
        lines = []
        for item in self._tables.rows("po_items", po=po):
            if not item["package"]:
                continue  # not a service item
            accounts = self._tables.rows("service_accounts", package=item["package"])
            gl_accounts = sorted({a["gl"] for a in accounts if a["gl"]})
            cost_centers = sorted(
                {a["cost_center"] for a in accounts if a["cost_center"]}
            )
            item_deleted = item["deleted"] in DELETED
            for sl in self._tables.rows("service_lines", package=item["package"]):
                lines.append(
                    {
                        "po_item": pad("po_items", "item", item["item"]),
                        "service_line": sl["line"],
                        "service_number": sl["service_number"],
                        "text": sl["text"],
                        "quantity": clean_amount(sl["quantity"]),
                        "unit": sl["unit"],
                        "gross_price": clean_amount(sl["gross_price"]),
                        "net_value": clean_amount(sl["net_value"]),
                        "currency": currency,
                        "tax_code": sl["tax_code"],
                        "is_deleted": item_deleted or sl["deleted"] in DELETED,
                        "gl_accounts": gl_accounts,
                        "cost_centers": cost_centers,
                    }
                )
        return lines

    def get_service_entry_sheets(self, po_number: str) -> list[dict[str, Any]]:
        po = pad("ses", "po", po_number)
        header = self._po_header(po)
        supplier = pad("po_header", "vendor_id", header["vendor_id"]) if header else ""
        company = header["company_code"] if header else ""
        return [
            {
                "number": r["number"],
                "supplier_id": supplier,
                "company_code": company,
                "currency": r["currency"],
                "approval_status": r["approval"],
                "is_accepted": r["approval"] == self._accepted,
                "is_deleted": r["deleted"] in DELETED,
            }
            for r in self._tables.rows("ses", po=po)
        ]

    def get_purchase_order_context(
        self, po_number: str, supplier_id: str | None = None
    ) -> dict[str, Any] | None:
        po = pad("po_header", "po", po_number)
        if not po:
            return None
        header = self._po_header(po)
        items = self._tables.rows("po_items", po=po)
        lines = self.get_po_service_lines(po)
        sheets = self.get_service_entry_sheets(po)
        if not (header or items or lines or sheets):
            return None

        active = [line for line in lines if not line["is_deleted"]]
        values = [
            Decimal(line["net_value"])
            for line in active
            if line["net_value"] is not None
        ]
        complete = bool(active) and len(values) == len(active)
        live_sheets = [s for s in sheets if not s["is_deleted"]]
        snapshot = json.dumps(
            {"lines": lines, "sheets": sheets}, sort_keys=True, default=str
        )
        return {
            "po_number": po,
            "supplier_id": _single([s["supplier_id"] for s in live_sheets])
            or (pad("po_header", "vendor_id", header["vendor_id"]) if header else None),
            "company_code": _single([s["company_code"] for s in live_sheets])
            or (header["company_code"] if header else None),
            "currency": _single(
                [line["currency"] for line in active]
                + [s["currency"] for s in live_sheets]
            ),
            "total_amount": str(sum(values, Decimal("0"))) if complete else None,
            "amount_basis": "po_service_lines_net_value",
            # Not in the exports used here: left blank so the verifier reports them as missing.
            "department": "",
            "department_description": "",
            "purchasing_organization": "",
            "service_lines": lines,
            "service_entry_sheets": sheets,
            "source": self._tables.source,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "snapshot_hash": hashlib.sha256(snapshot.encode("utf-8")).hexdigest(),
        }

    # ---- invoices, candidates and history ----------------------------------------------------
    def find_supplier_invoices(
        self, invoicing_party: str, reference: str
    ) -> list[dict[str, Any]]:
        """Invoices already booked for this vendor and supplier reference.

        Reversed invoices are left out, because a reversed invoice may be legitimately re-entered.
        Raises ODataError NOT_CONFIGURED when the invoice export is missing, so the SCANNER reports
        the check as NOT_CHECKED rather than passing it.
        """
        if not clean_text(invoicing_party) or not clean_text(reference):
            return []
        rows = self._tables.rows(
            "invoice", vendor_id=invoicing_party, reference=reference
        )
        return [
            {
                "supplier_invoice": r["number"],
                "fiscal_year": r["year"],
                "company_code": r["company_code"],
                "status": "POSTED",
                "amount": clean_amount(r["amount"]),
                "currency": r["currency"],
            }
            for r in rows
            if not r["reversal"]
        ]

    def find_purchase_orders(
        self,
        supplier_id: str,
        company_code: str = "",
        *,
        currency: str | None = None,
        invoice_amount: Any = None,
        invoice_date: Any = None,
        invoice_lines: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Candidate POs for a supplier: PO headers with their active items.

        Deleted POs and other currencies are returned too; PO discovery filters them out, so the
        filter lives in one place. The amount, date and invoice lines are accepted for the
        verifier's signature and used only for ranking, never to select a PO.
        """
        where: dict[str, str] = {"vendor_id": supplier_id}
        if company_code:
            where["company_code"] = company_code
        candidates = []
        for header in self._tables.rows("po_header", **where):
            po = pad("po_header", "po", header["po"])
            lines = [
                {
                    "item": pad("po_items", "item", r["item"]),
                    "description": r["short_text"],
                    "is_active": True,
                    "net_order_value": clean_amount(r["net_value"]),
                }
                for r in self._tables.rows("po_items", po=po)
                if r["deleted"] not in DELETED
            ]
            values = [line["net_order_value"] for line in lines]
            complete = bool(values) and all(v is not None for v in values)
            total = (
                str(sum((Decimal(v) for v in values), Decimal("0")))
                if complete
                else None
            )
            candidates.append(
                {
                    "purchasing_document": po,
                    "supplier": pad("po_header", "vendor_id", header["vendor_id"]),
                    "company_code": header["company_code"],
                    "currency": header["currency"],
                    "deletion_indicator": header["deleted"],
                    "document_type": header["document_type"],
                    "document_date": header["document_date"],
                    "status": header["status"],
                    "net_value": total,
                    "short_text": " ".join(
                        line["description"] for line in lines
                    ).strip(),
                    "lines": lines,
                    "source": self._tables.source,
                }
            )
        return candidates

    def get_po_history(self, po_number: str) -> dict[str, Any]:
        """Receipt and invoice history for one PO, classified with config/ekbe_codes.json."""
        po = pad("po_history", "po", po_number)
        rows = self._tables.rows("po_history", po=po)
        return {
            "po_number": po,
            **summarise_history(rows, self._history_codes),
            "source": self._tables.source,
        }


def build_sap_reader(
    env: Mapping[str, str] | None = None,
) -> SAPReader | ODataSAPReader:
    """The reader for SAP_SOURCE: excel (default) reads data/sap_excel; odata uses the OData reader."""
    env = os.environ if env is None else env
    source = (env.get("SAP_SOURCE") or "excel").strip().lower()
    if source not in SOURCES:
        raise ValueError(f"SAP_SOURCE must be one of {SOURCES}, got {source!r}")

    if source == "excel":
        base_dir = Path(env.get("SAP_EXCEL_DIR") or PROJECT_ROOT / "data" / "sap_excel")
        reader: SAPReader | ODataSAPReader = SAPReader(ExcelTables(base_dir))
    else:
        reader = ODataSAPReader()

    log.info("SAP source: %s", source)
    return reader
