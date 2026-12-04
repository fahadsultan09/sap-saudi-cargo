"""Read-only SAP reader built on the OData services. It returns plain, SAP-neutral dictionaries so the
VERIFIER never needs to know SAP field names (those live in ODataConfig.fields)."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from .client import ODataClient, ODataError, odata_quote
from ..sap_excel.po_history import load_codes_from_env, summarise_history
from .config import ODataConfig

SOURCE = "SAP_ODATA"


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _amount(value: Any) -> str | None:
    """Keep amounts as exact decimal strings; SAP sends them as strings already."""
    text = _text(value).replace(",", "")
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    return str(number) if number.is_finite() else None


def _single(values: list[str]) -> str | None:
    """The one distinct value, or None when there is none or the records disagree."""
    distinct = {v for v in values if v}
    return next(iter(distinct)) if len(distinct) == 1 else None


def _pad(value: Any) -> str:
    text = _text(value)
    return text.zfill(10) if text.isdigit() else text


class ODataSAPReader:
    """Implements the VERIFIER's read-only SAP port plus the line / SES / duplicate lookups."""

    def __init__(
        self, config: ODataConfig | None = None, *, client: ODataClient | None = None
    ):
        self.config = config or ODataConfig.from_env()
        self._client = client
        self._cache: dict[tuple[str, str], list[dict[str, Any]]] = {}

    @property
    def client(self) -> ODataClient:
        if self._client is None:
            self._client = ODataClient(self.config)
        return self._client

    def _fetch(
        self, kind: str, key: str, service: str, path: str, params: dict[str, str]
    ) -> list[dict[str, Any]]:
        if not service:
            raise ODataError(
                ODataError.NOT_CONFIGURED,
                f"The {kind} service is switched off in configuration",
            )
        cached = self._cache.get((kind, key))
        if cached is None:
            cached = self.client.get(service, path, params)
            self._cache[(kind, key)] = cached
        return cached

    # ---- raw records -------------------------------------------------------------------------
    def _line_records(self, po: str) -> list[dict[str, Any]]:
        f, c = self.config.fields, self.config
        return self._fetch(
            "po_lines",
            po,
            c.po_lines_service,
            c.po_lines_entity_set,
            {
                "$filter": f"{f['line_po']} eq '{odata_quote(po)}'",
                "$expand": f["line_account_nav"],
            },
        )

    def _department_records(self, po: str) -> list[dict[str, Any]]:
        f, c = self.config.fields, self.config
        return self._fetch(
            "po_dept",
            po,
            c.po_dept_service,
            c.po_dept_entity_set,
            {
                "$filter": f"{f['dept_po']} eq '{odata_quote(po)}'"
                + (
                    f" and {f['dept_category']} eq '{odata_quote(c.po_category)}'"
                    if c.po_category
                    else ""
                )
            },
        )

    def _ses_records(self, po: str) -> list[dict[str, Any]]:
        f, c = self.config.fields, self.config
        return self._fetch(
            "ses",
            po,
            c.ses_service,
            c.ses_entity_set,
            {"$filter": f"{f['ses_po']} eq '{odata_quote(po)}'"},
        )

    # ---- normalized views --------------------------------------------------------------------
    def get_po_service_lines(self, po_number: str) -> list[dict[str, Any]]:
        f = self.config.fields
        lines = []
        for record in self._line_records(_text(po_number)):
            nav = record.get(f["line_account_nav"]) or {}
            accounts = nav.get("results", []) if isinstance(nav, dict) else []
            lines.append(
                {
                    "po_item": _text(record.get(f["line_item"])),
                    "service_line": _text(record.get(f["line_service_line"])),
                    "service_number": _text(record.get(f["line_service_number"])),
                    "text": _text(record.get(f["line_text"])),
                    "quantity": _amount(record.get(f["line_quantity"])),
                    "unit": _text(record.get(f["line_unit"])),
                    "gross_price": _amount(record.get(f["line_gross_price"])),
                    "net_value": _amount(record.get(f["line_net_value"])),
                    "currency": _text(record.get(f["line_currency"])),
                    "tax_code": _text(record.get(f["line_tax_code"])),
                    "is_deleted": _text(record.get(f["line_deleted"])).upper() == "X",
                    "gl_accounts": sorted(
                        {
                            _text(a.get(f["acct_gl"]))
                            for a in accounts
                            if _text(a.get(f["acct_gl"]))
                        }
                    ),
                    "cost_centers": sorted(
                        {
                            _text(a.get(f["acct_cost_center"]))
                            for a in accounts
                            if _text(a.get(f["acct_cost_center"]))
                        }
                    ),
                }
            )
        return lines

    def get_service_entry_sheets(self, po_number: str) -> list[dict[str, Any]]:
        f, accepted = self.config.fields, self.config.ses_accepted_status
        sheets = []
        for record in self._ses_records(_text(po_number)):
            approval = _text(record.get(f["ses_approval"]))
            sheets.append(
                {
                    "number": _text(record.get(f["ses_number"])),
                    "supplier_id": _text(record.get(f["ses_supplier"])),
                    "company_code": _text(record.get(f["ses_company_code"])),
                    "currency": _text(record.get(f["ses_currency"])),
                    "approval_status": approval,
                    "is_accepted": approval == accepted,
                    "is_deleted": _text(record.get(f["ses_deleted"])).upper() == "X",
                }
            )
        return sheets

    def find_supplier_invoices(
        self, invoicing_party: str, reference: str
    ) -> list[dict[str, Any]]:
        """Invoices already in SAP for this supplier and reference (SAP's own duplicate key)."""
        f, c = self.config.fields, self.config
        party, ref = _text(invoicing_party), _text(reference)
        records = self._fetch(
            "invoice",
            f"{party}|{ref}",
            c.invoice_service,
            c.invoice_entity_set,
            {
                "$filter": f"{f['inv_party']} eq '{odata_quote(party)}' and {f['inv_reference']} eq '{odata_quote(ref)}'"
            },
        )
        return [
            {
                "supplier_invoice": _text(r.get(f["inv_number"])),
                "fiscal_year": _text(r.get(f["inv_year"])),
                "company_code": _text(r.get(f["inv_company_code"])),
                "status": _text(r.get(f["inv_status"])),
                "amount": _amount(r.get(f["inv_amount"])),
                "currency": _text(r.get(f["inv_currency"])),
            }
            for r in records
        ]

    def get_purchase_order_context(
        self, po_number: str, supplier_id: str | None = None
    ) -> dict[str, Any] | None:
        """PO facts assembled from the services; None when SAP knows no such PO.

        The services expose no PO header, so supplier, company code and currency come from the service
        entry sheets and PO lines. A value SAP does not give stays None and the VERIFIER reports it as
        missing (UNKNOWN), never as a match.
        """
        po = _text(po_number)
        if not po:
            return None
        lines = self.get_po_service_lines(po)
        department = self._department_records(po) if self.config.po_dept_service else []
        sheets = self.get_service_entry_sheets(po) if self.config.ses_service else []
        if not (lines or department or sheets):
            return None

        f = self.config.fields
        dept = department[0] if department else {}
        active = [line for line in lines if not line["is_deleted"]]
        values = [
            Decimal(line["net_value"])
            for line in active
            if line["net_value"] is not None
        ]
        complete = bool(active) and len(values) == len(active)
        live_sheets = [s for s in sheets if not s["is_deleted"]]
        snapshot = json.dumps(
            {"lines": lines, "sheets": sheets, "department": dept},
            sort_keys=True,
            default=str,
        )
        return {
            "po_number": po,
            "supplier_id": _single([s["supplier_id"] for s in live_sheets]),
            "company_code": _single([s["company_code"] for s in live_sheets]),
            "currency": _single(
                [line["currency"] for line in active]
                + [s["currency"] for s in live_sheets]
            ),
            "total_amount": str(sum(values, Decimal("0"))) if complete else None,
            "amount_basis": "po_service_lines_net_value",
            "department": _text(dept.get(f["dept_department"])),
            "department_description": _text(dept.get(f["dept_description"])),
            "purchasing_organization": _text(dept.get(f["dept_purch_org"])),
            "service_lines": lines,
            "service_entry_sheets": sheets,
            "source": SOURCE,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "snapshot_hash": hashlib.sha256(snapshot.encode("utf-8")).hexdigest(),
        }

    # ---- vendor master and vendor bank (used by the SCANNER checks) ----------------------------
    def get_vendor(self, vendor_id: str) -> dict[str, Any] | None:
        f, c = self.config.fields, self.config
        vendor = _pad(vendor_id)
        if not vendor:
            return None
        records = self._fetch(
            "vendor",
            vendor,
            c.vendor_service,
            c.vendor_entity_set,
            {"$filter": f"{f['vendor_id']} eq '{odata_quote(vendor)}'"},
        )
        if not records:
            return None
        r = records[0]
        return {
            "vendor_id": vendor,
            "name": _text(r.get(f["vendor_name"])),
            "country": _text(r.get(f["vendor_country"])).upper(),
        }

    def get_vendor_bank_accounts(self, vendor_id: str) -> list[dict[str, Any]]:
        f, c = self.config.fields, self.config
        vendor = _pad(vendor_id)
        if not vendor:
            return []
        records = self._fetch(
            "vendor_bank",
            vendor,
            c.bank_service,
            c.bank_entity_set,
            {"$filter": f"{f['bank_vendor']} eq '{odata_quote(vendor)}'"},
        )
        return [
            {
                "bank_key": _text(r.get(f["bank_key"])),
                "account": _text(r.get(f["bank_account"])),
                "iban": "".join(_text(r.get(f["bank_iban"])).split()).upper(),
            }
            for r in records
        ]

    # ---- PO candidate search and PO history (used by the VERIFIER's PO discovery) ----------------
    def _header_records(self, supplier: str, company: str) -> list[dict[str, Any]]:
        f, c = self.config.fields, self.config
        clauses = [f"{f['head_supplier']} eq '{odata_quote(supplier)}'"]
        if company:
            clauses.append(f"{f['head_company_code']} eq '{odata_quote(company)}'")
        return self._fetch(
            "po_header",
            f"{supplier}|{company}",
            c.po_header_service,
            c.po_header_entity_set,
            {"$filter": " and ".join(clauses)},
        )

    def _item_records(self, po: str) -> list[dict[str, Any]]:
        f, c = self.config.fields, self.config
        return self._fetch(
            "po_item",
            po,
            c.po_item_service,
            c.po_item_entity_set,
            {"$filter": f"{f['item_po']} eq '{odata_quote(po)}'"},
        )

    def _history_records(self, po: str) -> list[dict[str, Any]]:
        f, c = self.config.fields, self.config
        return self._fetch(
            "po_history",
            po,
            c.po_history_service,
            c.po_history_entity_set,
            {"$filter": f"{f['hist_po']} eq '{odata_quote(po)}'"},
        )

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
        """Candidate POs for a supplier, in the same shape as the Excel reader.

        Deleted POs and other currencies are returned too; PO discovery filters them out. The
        amount, date and invoice lines are accepted for the verifier's signature and used only
        for ranking, never to select a PO.
        """
        f = self.config.fields
        supplier = _pad(supplier_id)
        if not supplier:
            return []
        company = _text(company_code)
        candidates = []
        for header in self._header_records(supplier, company):
            po = _pad(header.get(f["head_po"]))
            if not po:
                continue
            lines = [
                {
                    "item": _text(item.get(f["item_item"])),
                    "description": _text(item.get(f["item_text"])),
                    "is_active": True,
                    "net_order_value": _amount(item.get(f["item_net_value"])),
                }
                for item in self._item_records(po)
                if not _text(item.get(f["item_deleted"]))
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
                    "supplier": _pad(header.get(f["head_supplier"])),
                    "company_code": _text(header.get(f["head_company_code"])),
                    "currency": _text(header.get(f["head_currency"])),
                    "deletion_indicator": _text(header.get(f["head_deleted"])),
                    "document_type": _text(header.get(f["head_type"])),
                    "document_date": _text(header.get(f["head_date"])),
                    "net_value": total,
                    "short_text": " ".join(
                        line["description"] for line in lines
                    ).strip(),
                    "lines": lines,
                    "source": SOURCE,
                }
            )
        return candidates

    def get_po_history(self, po_number: str) -> dict[str, Any]:
        """Receipt and invoice history for one PO, classified with config/ekbe_codes.json."""
        f = self.config.fields
        po = _pad(po_number)
        rows = [
            {
                "event_type": _text(r.get(f["hist_event"])),
                "history_category": _text(r.get(f["hist_category"])),
                "quantity": _text(r.get(f["hist_quantity"])),
                "amount": _text(r.get(f["hist_amount"])),
            }
            for r in self._history_records(po)
        ]
        return {
            "po_number": po,
            **summarise_history(rows, load_codes_from_env()),
            "source": SOURCE,
        }
