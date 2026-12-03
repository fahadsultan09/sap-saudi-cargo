"""Connection settings for the SAP Gateway OData services, read only from environment variables.

Pointing the system at another client means editing config/.env only: host, client, user,
service names, entity-set names and (if the other SAP system uses other names) the field map.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, replace
from typing import Any, Mapping

# SAP field names used by the checks. Override any of them with SAP_ODATA_FIELD_MAP (JSON).
DEFAULT_FIELDS: dict[str, str] = {
    # PO service lines (service 3)
    "line_po": "PurchaseOrder",
    "line_item": "PurchaseOrderItem",
    "line_service_line": "ServiceLine",
    "line_service_number": "ServiceNumber",
    "line_text": "ServiceText",
    "line_quantity": "Quantity",
    "line_unit": "Unit",
    "line_gross_price": "GrossPrice",
    "line_net_value": "NetValue",
    "line_currency": "Currency",
    "line_tax_code": "TaxCode",
    "line_deleted": "IsDeleted",
    "line_account_nav": "to_AccountAssignment",
    "acct_gl": "GLAccount",
    "acct_cost_center": "CostCenter",
    # PO department (service 2)
    "dept_po": "PurchaseOrder",
    "dept_department": "Department",
    "dept_description": "DepartmentDescription",
    "dept_purch_org": "PurchasingOrganization",
    "dept_category": "PurchasingDocumentCategory",
    # Service entry sheets (service 1)
    "ses_number": "ServiceEntrySheet",
    "ses_po": "PurchaseOrder",
    "ses_supplier": "Supplier",
    "ses_company_code": "CompanyCode",
    "ses_currency": "Currency",
    "ses_approval": "ApprovalStatus",
    "ses_deleted": "IsDeleted",
    # Supplier invoices (service 4)
    "inv_number": "SupplierInvoice",
    "inv_year": "FiscalYear",
    "inv_party": "InvoicingParty",
    "inv_reference": "SupplierInvoiceIDByInvcgParty",
    "inv_company_code": "CompanyCode",
    "inv_status": "SupplierInvoiceStatus",
    "inv_amount": "InvoiceGrossAmount",
    "inv_currency": "DocumentCurrency",
    # Vendor master and vendor bank (used by the SCANNER checks)
    "vendor_id": "Supplier",
    "vendor_name": "SupplierName",
    "vendor_country": "Country",
    "bank_vendor": "BusinessPartner",
    "bank_key": "BankIdentification",
    "bank_account": "BankAccount",
    "bank_iban": "IBAN",
    # PO header, PO items and PO history (candidate search and history). These are standard
    # SAP API names; verify them against your services and override with SAP_ODATA_FIELD_MAP.
    "head_po": "PurchaseOrder",
    "head_supplier": "Supplier",
    "head_company_code": "CompanyCode",
    "head_currency": "DocumentCurrency",
    "head_type": "PurchaseOrderType",
    "head_date": "PurchaseOrderDate",
    "head_deleted": "PurchasingDocumentDeletionCode",
    "item_po": "PurchaseOrder",
    "item_item": "PurchaseOrderItem",
    "item_text": "PurchaseOrderItemText",
    "item_net_value": "NetAmount",
    "item_deleted": "PurchasingDocumentDeletionCode",
    "hist_po": "PurchaseOrder",
    "hist_item": "PurchaseOrderItem",
    "hist_event": "EventType",
    "hist_category": "PurchasingHistoryCategory",
    "hist_quantity": "Quantity",
    "hist_amount": "Amount",
    "hist_date": "PostingDate",
}


def _flag(value: str | None, default: bool) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class ODataConfig:
    enabled: bool = False
    base_url: str = ""
    client: str = ""
    user: str = ""
    password: str = field(default="", repr=False)
    timeout_seconds: float = 20.0
    verify_tls: bool = True
    ca_bundle: str = ""
    # Service technical names. An empty name switches that service off.
    ses_service: str = "Z_ADDO_SES_SERVICE_SRV"
    ses_entity_set: str = "A_ServiceEntrySheet"
    po_dept_service: str = "ZI_ADDO_PO_DEPT_V2_CDS"
    po_dept_entity_set: str = "ZI_ADDO_PO_DEPT_V2"
    po_lines_service: str = "ZADDO_PO_SERVICE_LINE_CDS"
    po_lines_entity_set: str = "ZADDO_PO_SERVICE_LINE"
    invoice_service: str = "Z_ADDO_SUPPLIER_INVOICE_SRV"
    invoice_entity_set: str = "SupplierInvoiceSet"
    # Vendor master and bank services. Empty = switched off; the checks then report NOT_CHECKED.
    vendor_service: str = ""
    vendor_entity_set: str = ""
    bank_service: str = ""
    bank_entity_set: str = ""
    # PO header, PO items and PO history. Empty = switched off; candidate search then reports SAP unavailable.
    po_header_service: str = ""
    po_header_entity_set: str = ""
    po_item_service: str = ""
    po_item_entity_set: str = ""
    po_history_service: str = ""
    po_history_entity_set: str = ""
    # The department view also returns contracts (category K); only this category counts as a PO. Empty = no filter.
    po_category: str = "F"
    # SAP's services give no PO company code. True = a missing company code no longer blocks PASS
    # (it is still compared when both sides have one). Keep False once SAP exposes it.
    skip_company_code: bool = False
    # Business rules
    amount_tolerance: str = "0.01"
    ses_accepted_status: str = "30"
    fields: Mapping[str, str] = field(default_factory=lambda: dict(DEFAULT_FIELDS))

    def missing_settings(self) -> list[str]:
        missing = []
        for name, value in (
            ("SAP_ODATA_BASE_URL", self.base_url),
            ("SAP_ODATA_CLIENT", self.client),
            ("SAP_ODATA_USER", self.user),
            ("SAP_ODATA_PASSWORD", self.password),
        ):
            if not value:
                missing.append(name)
        return missing

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "ODataConfig":
        e: Mapping[str, str] = os.environ if env is None else env
        defaults = cls()

        def get(name: str, default: str) -> str:
            value = e.get(name)
            return default if value is None else value.strip()

        fields = dict(DEFAULT_FIELDS)
        raw_map = e.get("SAP_ODATA_FIELD_MAP", "").strip()
        if raw_map:
            try:
                override: Any = json.loads(raw_map)
            except json.JSONDecodeError as exc:
                raise ValueError("SAP_ODATA_FIELD_MAP must be valid JSON") from exc
            if not isinstance(override, dict):
                raise ValueError("SAP_ODATA_FIELD_MAP must be a JSON object")
            unknown = sorted(set(override) - set(DEFAULT_FIELDS))
            if unknown:
                raise ValueError(f"SAP_ODATA_FIELD_MAP has unknown keys: {unknown}")
            fields.update({k: str(v) for k, v in override.items()})

        base = get("SAP_ODATA_BASE_URL", "").rstrip("/")
        return replace(
            defaults,
            enabled=_flag(e.get("SAP_ODATA_ENABLED"), False),
            base_url=base,
            client=get("SAP_ODATA_CLIENT", ""),
            user=get("SAP_ODATA_USER", ""),
            password=e.get("SAP_ODATA_PASSWORD", ""),
            timeout_seconds=float(
                get("SAP_ODATA_TIMEOUT_SECONDS", str(defaults.timeout_seconds))
            ),
            verify_tls=_flag(e.get("SAP_ODATA_VERIFY_TLS"), True),
            ca_bundle=get("SAP_ODATA_CA_BUNDLE", ""),
            ses_service=get("SAP_ODATA_SES_SERVICE", defaults.ses_service),
            ses_entity_set=get("SAP_ODATA_SES_ENTITY_SET", defaults.ses_entity_set),
            po_dept_service=get("SAP_ODATA_PO_DEPT_SERVICE", defaults.po_dept_service),
            po_dept_entity_set=get(
                "SAP_ODATA_PO_DEPT_ENTITY_SET", defaults.po_dept_entity_set
            ),
            po_lines_service=get(
                "SAP_ODATA_PO_LINES_SERVICE", defaults.po_lines_service
            ),
            po_lines_entity_set=get(
                "SAP_ODATA_PO_LINES_ENTITY_SET", defaults.po_lines_entity_set
            ),
            invoice_service=get("SAP_ODATA_INVOICE_SERVICE", defaults.invoice_service),
            invoice_entity_set=get(
                "SAP_ODATA_INVOICE_ENTITY_SET", defaults.invoice_entity_set
            ),
            po_category=get("SAP_ODATA_PO_CATEGORY", defaults.po_category),
            vendor_service=get("SAP_ODATA_VENDOR_SERVICE", defaults.vendor_service),
            vendor_entity_set=get(
                "SAP_ODATA_VENDOR_ENTITY_SET", defaults.vendor_entity_set
            ),
            bank_service=get("SAP_ODATA_BANK_SERVICE", defaults.bank_service),
            bank_entity_set=get("SAP_ODATA_BANK_ENTITY_SET", defaults.bank_entity_set),
            po_header_service=get(
                "SAP_ODATA_PO_HEADER_SERVICE", defaults.po_header_service
            ),
            po_header_entity_set=get(
                "SAP_ODATA_PO_HEADER_ENTITY_SET", defaults.po_header_entity_set
            ),
            po_item_service=get("SAP_ODATA_PO_ITEM_SERVICE", defaults.po_item_service),
            po_item_entity_set=get(
                "SAP_ODATA_PO_ITEM_ENTITY_SET", defaults.po_item_entity_set
            ),
            po_history_service=get(
                "SAP_ODATA_PO_HISTORY_SERVICE", defaults.po_history_service
            ),
            po_history_entity_set=get(
                "SAP_ODATA_PO_HISTORY_ENTITY_SET", defaults.po_history_entity_set
            ),
            skip_company_code=_flag(e.get("SAP_ODATA_SKIP_COMPANY_CODE"), False),
            amount_tolerance=get(
                "SAP_ODATA_AMOUNT_TOLERANCE", defaults.amount_tolerance
            ),
            ses_accepted_status=get(
                "SAP_ODATA_SES_ACCEPTED_STATUS", defaults.ses_accepted_status
            ),
            fields=fields,
        )
