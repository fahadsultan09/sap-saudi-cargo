"""Canonical InvoiceExtraction -> the exact dict the triage pipeline already consumes.

This is the ONLY place that knows the pipeline format, so every engine produces an
identical output shape. Entity names use SAP DOX field names (documentNumber,
grossAmount, ...) because that is what the existing pipeline reads.

bank_details and tax_ids are extra keys for the SCANNER checks. validate_contract()
does not reject extra keys, and SOURCE_KEYS is unchanged.
"""

from __future__ import annotations

from typing import Any

from .schema import HEADER_FIELDS, InvoiceExtraction

SAP_NAMES = {
    "invoice_number": "documentNumber",
    "invoice_date": "documentDate",
    "due_date": "dueDate",
    "supplier_name": "senderName",
    "company_name": "receiverName",
    "company_code": "company_code",
    "vendor_number": "vendorNumber",
    "po_number": "purchaseOrderNumber",
    "currency": "currencyCode",
    "net_amount": "netAmount",
    "tax_amount": "taxAmount",
    "total_amount": "grossAmount",
}
SOURCE_KEYS = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "company_name",
    "company_code",
    "total_amount",
    "currency",
    "net_amount",
    "tax_amount",
    "discount_amount",
    "shipping_amount",
    "po_number",
    "vendor_number",
    "service_entry_sheet",
)
BANK_FIELDS = ("bank_name", "iban", "bank_account", "bank_key")
TAX_ID_FIELDS = (
    "supplier_vat_number",
    "company_vat_number",
    "supplier_registration_number",
    "supplier_address",
    "company_address",
)


def _num_str(v: Any) -> str:
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    return str(v)


def _entity(name: str, value: Any, confidence: float) -> dict[str, Any]:
    ent: dict[str, Any] = {"name": name, "confidence": float(confidence or 0.0)}
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        ent["type"] = "number"
        ent["numberValue"] = value
    else:
        ent["type"] = "string"
        ent["stringValue"] = "" if value is None else str(value)
    return ent


def _text_value(ex: InvoiceExtraction, key: str) -> str:
    fv = ex.header.get(key)
    return "" if fv is None or fv.value in (None, "") else str(fv.value)


def to_pipeline_format(ex: InvoiceExtraction, file_name: str = "") -> dict[str, Any]:
    entities = [
        _entity(SAP_NAMES[k], ex.header[k].value, ex.header[k].confidence)
        for k in HEADER_FIELDS
        if k in ex.header
    ]

    invoice_source: dict[str, Any] = {"file_name": file_name}
    for k in SOURCE_KEYS:
        fv = ex.header.get(k)
        invoice_source[k] = (
            "" if fv is None or fv.value in (None, "") else _num_str(fv.value)
        )

    locations: dict[str, Any] = {}
    for k in SOURCE_KEYS:
        fv = ex.header.get(k)
        if not fv or not fv.box or not fv.page:
            continue
        x, y, w, h = fv.box
        if (
            fv.page >= 1
            and 0 <= x < 1
            and 0 <= y < 1
            and 0 < w <= 1 - x + 0.001
            and 0 < h <= 1 - y + 0.001
        ):
            locations["supplier_id" if k == "vendor_number" else k] = {
                "page": fv.page,
                "x": x,
                "y": y,
                "width": w,
                "height": h,
            }

    line_items = []
    for li in ex.line_items:
        row = {
            "description": li.description or "",
            "quantity": li.quantity,
            "unit_price": li.unit_price,
            "total_amount": li.total_amount,
            "item_number": li.item_number or "",
            "gl_account": li.gl_account or "",
            "cost_center": li.cost_center or "",
            "tax_code": li.tax_code or "",
            "confidence": float(li.confidence or 0.0),
        }
        if any(row.get(k) for k in ("description", "quantity", "unit_price")):
            line_items.append(row)

    return {
        "classification_extraction": entities,
        "detailed_extraction": list(entities),
        "invoice_source": invoice_source,
        "field_locations": locations,
        "line_items": line_items,
        "bank_details": {k: _text_value(ex, k) for k in BANK_FIELDS},
        "tax_ids": {k: _text_value(ex, k) for k in TAX_ID_FIELDS},
    }
