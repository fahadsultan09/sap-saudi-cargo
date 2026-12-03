"""Excel implementation of the SAP reader.

Same methods and return shapes as ODataSAPReader, so the verifier and SCANNER do not change
when SAP_SOURCE switches between them.

COLUMNS uses the column headers exactly as they appear in data/sap_excel (checked against the
export headers). To change a mapping, edit COLUMNS only.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import pandas as pd

from ..sap_odata.client import ODataError
from ..sap_odata.config import ODataConfig
from .po_history import load_codes_from_env, summarise_history

SOURCE = "SAP_EXCEL"

# Deletion indicators: EKPO/EKKO use "L", most other tables use "X".
DELETED = {"X", "L"}

# Key columns SAP stores zero-padded; Excel often drops the leading zeros.
KEY_WIDTH = {
    "Supplier": 10,
    "Invoicing Party": 10,
    "Purchasing Document": 10,
    "Package number": 10,
    "Entry Sheet": 10,
    "Item": 5,
}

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

# attribute -> column header in the export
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
    },
    "po_items": {
        "po": "Purchasing Document",
        "item": "Item",
        "package": "Package number",
        "deleted": "Deletion Indicator",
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


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _key(column: str, value: Any) -> str:
    text = _text(value)
    width = KEY_WIDTH.get(column)
    return text.zfill(width) if width and text.isdigit() else text


def _amount(value: Any) -> str | None:
    text = _text(value).replace(",", "")
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    return str(number) if number.is_finite() else None


def _single(values: list[str]) -> str | None:
    distinct = {v for v in values if v}
    return next(iter(distinct)) if len(distinct) == 1 else None


class ExcelSAPReader:
    def __init__(self, base_dir: str | Path, *, config: ODataConfig | None = None):
        self._base = Path(base_dir)
        self._frames: dict[str, pd.DataFrame] = {}
        # Same setting as the OData path, so both sources agree on what "accepted" means.
        self._accepted = (config or ODataConfig.from_env()).ses_accepted_status
        self._history_codes = load_codes_from_env()

    def _frame(self, key: str) -> pd.DataFrame:
        if key not in self._frames:
            path = self._base / FILES[key]
            if not path.is_file():
                raise ODataError(
                    ODataError.NOT_CONFIGURED,
                    f"SAP Excel export not found: {path.name}",
                )
            df = pd.read_excel(path, dtype=str, keep_default_na=False)
            df = df.map(lambda v: v.strip() if isinstance(v, str) else v)
            missing = [c for c in COLUMNS[key].values() if c not in df.columns]
            if missing:
                raise ODataError(
                    ODataError.NOT_CONFIGURED,
                    f"{path.name} is missing columns {missing}; check COLUMNS in sap_excel/reader.py",
                )
            self._frames[key] = df
        return self._frames[key]

    def _rows(self, key: str, **where: str) -> list[dict[str, str]]:
        """Rows where each named attribute (see COLUMNS) equals the given value."""
        columns = COLUMNS[key]
        df = self._frame(key)
        mask = pd.Series(True, index=df.index)
        for attr, value in where.items():
            col = columns[attr]
            mask &= df[col].map(lambda v, c=col: _key(c, v)) == _key(col, value)
        return [
            {attr: _text(row[col]) for attr, col in columns.items()}
            for row in df[mask].to_dict("records")
        ]

    def _po_header(self, po: str) -> dict[str, str] | None:
        rows = self._rows("po_header", po=po)
        return rows[0] if rows else None

    # ---- same surface as ODataSAPReader --------------------------------------------------
    def get_vendor(self, vendor_id: str) -> dict[str, Any] | None:
        rows = self._rows("vendor", vendor_id=vendor_id)
        if not rows:
            return None
        r = rows[0]
        return {
            "vendor_id": _key("Supplier", vendor_id),
            "name": r["name"],
            "country": r["country"].upper(),
        }

    def get_vendor_bank_accounts(self, vendor_id: str) -> list[dict[str, Any]]:
        """Bank accounts from LFBK, with the IBAN joined from TIBAN on country, bank key and account."""
        accounts = []
        for bank in self._rows("bank", vendor_id=vendor_id):
            ibans = [
                "".join(t["iban"].split()).upper()
                for t in self._rows(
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

    def get_po_service_lines(self, po_number: str) -> list[dict[str, Any]]:
        po = _key("Purchasing Document", po_number)
        header = self._po_header(po)
        currency = header["currency"] if header else ""
        lines = []
        for item in self._rows("po_items", po=po):
            if not item["package"]:
                continue  # not a service item
            accounts = self._rows("service_accounts", package=item["package"])
            gl_accounts = sorted({a["gl"] for a in accounts if a["gl"]})
            cost_centers = sorted(
                {a["cost_center"] for a in accounts if a["cost_center"]}
            )
            item_deleted = item["deleted"] in DELETED
            for sl in self._rows("service_lines", package=item["package"]):
                lines.append(
                    {
                        "po_item": _key("Item", item["item"]),
                        "service_line": sl["line"],
                        "service_number": sl["service_number"],
                        "text": sl["text"],
                        "quantity": _amount(sl["quantity"]),
                        "unit": sl["unit"],
                        "gross_price": _amount(sl["gross_price"]),
                        "net_value": _amount(sl["net_value"]),
                        "currency": currency,
                        "tax_code": sl["tax_code"],
                        "is_deleted": item_deleted or sl["deleted"] in DELETED,
                        "gl_accounts": gl_accounts,
                        "cost_centers": cost_centers,
                    }
                )
        return lines

    def get_service_entry_sheets(self, po_number: str) -> list[dict[str, Any]]:
        po = _key("Purchasing Document", po_number)
        header = self._po_header(po)
        supplier = _key("Supplier", header["vendor_id"]) if header else ""
        company = header["company_code"] if header else ""
        sheets = []
        for r in self._rows("ses", po=po):
            sheets.append(
                {
                    "number": r["number"],
                    "supplier_id": supplier,
                    "company_code": company,
                    "currency": r["currency"],
                    "approval_status": r["approval"],
                    "is_accepted": r["approval"] == self._accepted,
                    "is_deleted": r["deleted"] in DELETED,
                }
            )
        return sheets

    def find_supplier_invoices(
        self, invoicing_party: str, reference: str
    ) -> list[dict[str, Any]]:
        """Invoices already booked for this vendor and supplier reference (RBKP 'Reference').

        Reversed invoices ('Reversed by' set) are left out, because a reversed invoice may be
        legitimately re-entered. Raises ODataError NOT_CONFIGURED when the invoice export is missing,
        so the SCANNER reports the check as NOT_CHECKED rather than passing it.
        """
        if not _text(invoicing_party) or not _text(reference):
            return []
        rows = self._rows("invoice", vendor_id=invoicing_party, reference=reference)
        return [
            {
                "supplier_invoice": r["number"],
                "fiscal_year": r["year"],
                "company_code": r["company_code"],
                "status": "POSTED",
                "amount": _amount(r["amount"]),
                "currency": r["currency"],
            }
            for r in rows
            if not r["reversal"]
        ]

    def get_purchase_order_context(
        self, po_number: str, supplier_id: str | None = None
    ) -> dict[str, Any] | None:
        po = _key("Purchasing Document", po_number)
        if not po:
            return None
        header = self._po_header(po)
        items = self._rows("po_items", po=po)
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
            or (_key("Supplier", header["vendor_id"]) if header else None),
            "company_code": _single([s["company_code"] for s in live_sheets])
            or (header["company_code"] if header else None),
            "currency": _single(
                [line["currency"] for line in active]
                + [s["currency"] for s in live_sheets]
            ),
            "total_amount": str(sum(values, Decimal("0"))) if complete else None,
            "amount_basis": "po_service_lines_net_value",
            # Not in the Excel exports used here: left blank so the verifier reports them as missing.
            "department": "",
            "department_description": "",
            "purchasing_organization": "",
            "service_lines": lines,
            "service_entry_sheets": sheets,
            "source": SOURCE,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "snapshot_hash": hashlib.sha256(snapshot.encode("utf-8")).hexdigest(),
        }

    def get_po_history(self, po_number: str) -> dict[str, Any]:
        """Receipt and invoice history for one PO from EKBE. Raises ODataError if the export is missing."""
        po = _key("Purchasing Document", po_number)
        rows = self._rows("po_history", po=po)
        summary = summarise_history(rows, self._history_codes)
        return {"po_number": po, **summary, "source": SOURCE}

    def find_purchase_orders(
        self, supplier_id: str, company_code: str = ""
    ) -> list[dict[str, Any]]:
        """Candidate POs for a supplier from EKKO. Amount is not in these exports, so net_value is None."""
        where: dict[str, str] = {"vendor_id": supplier_id}
        if company_code:
            where["company_code"] = company_code
        return [
            {
                "purchasing_document": r["po"],
                "supplier": _key("Supplier", r["vendor_id"]),
                "company_code": r["company_code"],
                "currency": r["currency"],
                "deletion_indicator": r["deleted"],
                "net_value": None,
            }
            for r in self._rows("po_header", **where)
        ]

    # ---- vendor master and vendor bank (used by the SCANNER checks) ----------------------------
