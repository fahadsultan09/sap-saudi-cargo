from __future__ import annotations

from typing import Any


def convert_header_fields(header_fields: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert a headerFields dict (SAP Doc AI format) to DocumentEntity list.

    Only converts the data format — does NOT map or derive any field names.
    """
    entities: list[dict[str, Any]] = []
    for name, field_data in header_fields.items():
        if isinstance(field_data, dict) and (
            "value" in field_data or "confidence" in field_data
        ):
            value = field_data.get("value", "")
            confidence = float(field_data.get("confidence", 0.0) or 0.0)
        else:
            value = field_data
            confidence = 0.85

        entity: dict[str, Any] = {"name": name, "confidence": confidence}
        if isinstance(value, bool):
            entity["type"] = "string"
            entity["stringValue"] = str(value)
        elif isinstance(value, (int, float)):
            entity["type"] = "number"
            entity["numberValue"] = value
        else:
            entity["type"] = "string"
            entity["stringValue"] = str(value) if value is not None else ""
        entities.append(entity)
    return entities


def normalize_payload(raw_data: dict[str, Any], doc_index: int = 0) -> dict[str, Any]:
    """Convert a JSON payload (SAP Doc AI or generic) to the triage-expected format.

    Returns a dict with:
        classification_extraction: list of DocumentEntity dicts
        detailed_extraction: list of DocumentEntity dicts
        invoice_source: dict of key header fields
        line_items: list of line-item dicts
        ai_core_classification: dict (empty if the payload has none)
    """
    # sample_data.json format — already in DocumentEntity format
    if "classification_extraction" in raw_data:
        return {
            "classification_extraction": raw_data.get("classification_extraction", []),
            "detailed_extraction": raw_data.get("detailed_extraction", []),
            "invoice_source": raw_data.get("invoice_source", {}),
            "line_items": raw_data.get("line_items", []),
            # IMPORTANT: preserve SAP AI Core classification
            "ai_core_classification": raw_data.get("ai_core_classification", {}),
        }

    # doc_ai_payload.json format — has processed[] array
    if "processed" in raw_data:
        processed = raw_data["processed"]
        if not processed:
            raise ValueError("No 'processed' documents in payload")
        if doc_index >= len(processed):
            raise ValueError(
                f"doc_index {doc_index} out of range (0-{len(processed) - 1})"
            )
        doc = processed[doc_index]
    elif "headerFields" in raw_data or "header_fields" in raw_data:
        doc = raw_data
    else:
        # Generic — treat entire dict as header fields
        doc = {
            "attachment": raw_data.get("file_name", raw_data.get("attachment", "")),
            "headerFields": {
                k: v
                for k, v in raw_data.items()
                if k not in ("lineItems", "line_items")
                and isinstance(v, (str, int, float, dict))
            },
            "lineItems": raw_data.get("lineItems", raw_data.get("line_items", [])),
        }

    header_fields = doc.get("headerFields", doc.get("header_fields", {}))
    line_items = doc.get("lineItems", doc.get("line_items", []))

    entities = convert_header_fields(header_fields)

    # Build invoice_source from what's in the payload (no derivation)
    values: dict[str, str] = {}
    for e in entities:
        val = e.get("stringValue") or str(e.get("numberValue", "") or "") or ""
        if val:
            values[e["name"]] = str(val)

    invoice_source = {
        "file_name": doc.get("attachment", ""),
    }
    for key, alt_keys in {
        "invoice_number": ["invoice_number", "documentNumber"],
        "invoice_date": ["invoice_date", "documentDate"],
        "supplier_name": ["supplier_name", "senderName"],
        "company_name": ["company_name", "receiverName"],
        "company_code": ["company_code"],
        "total_amount": ["total_amount", "grossAmount"],
        "currency": ["currency", "currencyCode"],
        "net_amount": ["net_amount", "netAmount"],
        "tax_amount": ["tax_amount"],
        "po_number": ["po_number", "purchaseOrderNumber"],
        "payment_terms": ["payment_terms", "paymentTerms"],
        "keywords": ["keywords"],
    }.items():
        for alt in alt_keys:
            if alt in values:
                invoice_source[key] = values[alt]
                break
        else:
            invoice_source[key] = ""

    return {
        "classification_extraction": entities,
        "detailed_extraction": entities,
        "invoice_source": invoice_source,
        "line_items": line_items,
        "ai_core_classification": {},
    }
