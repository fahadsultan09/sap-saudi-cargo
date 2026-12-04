"""Azure AI Document Intelligence (prebuilt-invoice). Native per-field confidence."""

from __future__ import annotations

import os
import time
from typing import Any

import requests

from ..base import CanonicalEngine, ExtractionError
from ..documents import LoadedDocument
from ..schema import (
    FieldValue,
    InvoiceExtraction,
    LineItem,
    to_date,
    to_number,
    to_text,
)

API_VERSION = "2024-11-30"

_HEADER_MAP = {  # canonical key -> Azure field
    "invoice_number": "InvoiceId",
    "invoice_date": "InvoiceDate",
    "due_date": "DueDate",
    "supplier_name": "VendorName",
    "company_name": "CustomerName",
    "po_number": "PurchaseOrder",
    "net_amount": "SubTotal",
    "tax_amount": "TotalTax",
    "total_amount": "InvoiceTotal",
}


def _val(f: dict | None) -> Any:
    if not f:
        return None
    if "valueCurrency" in f:
        return f["valueCurrency"].get("amount")
    for k in ("valueDate", "valueString", "valueNumber"):
        if k in f:
            return f[k]
    return f.get("content")


def _locate(f: dict, pages: dict[int, dict]):
    regs = f.get("boundingRegions") or []
    if not regs:
        return None, None
    r = regs[0]
    pn, poly, pg = (
        r.get("pageNumber"),
        r.get("polygon") or [],
        pages.get(r.get("pageNumber")),
    )
    if not pg or len(poly) < 8 or not pg.get("width") or not pg.get("height"):
        return pn, None
    xs, ys, w, h = poly[0::2], poly[1::2], pg["width"], pg["height"]
    return pn, (
        min(xs) / w,
        min(ys) / h,
        (max(xs) - min(xs)) / w,
        (max(ys) - min(ys)) / h,
    )


def parse_azure_result(result: dict[str, Any]) -> InvoiceExtraction:
    ar = result.get("analyzeResult", result)
    docs = ar.get("documents") or []
    if not docs:
        raise ExtractionError("Azure returned no documents")
    fields = docs[0].get("fields", {})
    pages = {p.get("pageNumber"): p for p in ar.get("pages", [])}

    header: dict[str, FieldValue] = {}
    for key, az in _HEADER_MAP.items():
        f = fields.get(az)
        raw = _val(f)
        if key.endswith("_date"):
            value = to_date(raw)
        elif key.endswith("_amount"):
            value = to_number(raw)
        else:
            value = to_text(raw)
        page, box = _locate(f, pages) if f else (None, None)
        header[key] = FieldValue(
            value=value,
            confidence=float((f or {}).get("confidence") or 0.0),
            page=page,
            box=box,
            basis="native",
        )
    total = fields.get("InvoiceTotal") or {}
    code = (total.get("valueCurrency") or {}).get("currencyCode")
    header["currency"] = FieldValue(
        value=code, confidence=float(total.get("confidence") or 0.0) if code else 0.0
    )

    items = []
    for it in (fields.get("Items") or {}).get("valueArray") or []:
        o = it.get("valueObject", {})
        confs = [
            float(x["confidence"])
            for x in o.values()
            if isinstance(x, dict) and x.get("confidence") is not None
        ]
        items.append(
            LineItem(
                description=to_text(_val(o.get("Description"))),
                quantity=to_number(_val(o.get("Quantity"))),
                unit_price=to_number(_val(o.get("UnitPrice"))),
                total_amount=to_number(_val(o.get("Amount"))),
                item_number=to_text(_val(o.get("ProductCode"))),
                confidence=(
                    sum(confs) / len(confs)
                    if confs
                    else float(it.get("confidence") or 0.0)
                ),
            )
        )
    return InvoiceExtraction(header=header, line_items=items)


class AzureDocIntelligenceEngine(CanonicalEngine):
    name = "azure"
    native_confidence = True

    def extract(self, doc: LoadedDocument) -> InvoiceExtraction:
        endpoint = os.environ["AZURE_DI_ENDPOINT"].rstrip("/")
        key = os.environ["AZURE_DI_KEY"]
        url = f"{endpoint}/documentintelligence/documentModels/prebuilt-invoice:analyze?api-version={API_VERSION}"
        r = requests.post(
            url,
            data=doc.raw,
            timeout=60,
            headers={
                "Ocp-Apim-Subscription-Key": key,
                "Content-Type": "application/octet-stream",
            },
        )
        r.raise_for_status()
        op, t0 = r.headers["Operation-Location"], time.time()
        timeout = int(os.getenv("AZURE_DI_TIMEOUT_SEC", "120"))
        while time.time() - t0 < timeout:
            j = requests.get(
                op, headers={"Ocp-Apim-Subscription-Key": key}, timeout=30
            ).json()
            if j["status"] == "succeeded":
                return parse_azure_result(j)
            if j["status"] == "failed":
                raise ExtractionError(f"Azure analysis failed: {j}")
            time.sleep(1.5)
        raise TimeoutError("Azure Document Intelligence polling timed out")
