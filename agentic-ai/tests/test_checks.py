import sys
import types
from decimal import Decimal
from pathlib import Path

import httpx
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(ROOT))


from integrations.sap_reader import ExcelTables, SAPReader  # noqa: E402
from integrations.sap_odata.client import ODataError  # noqa: E402
from integrations.sap_odata.config import ODataConfig  # noqa: E402
from integrations.sap_odata.reader import ODataSAPReader  # noqa: E402
from triage.checks import (  # noqa: E402
    FAIL,
    NOT_APPLICABLE,
    NOT_CHECKED,
    PASS,
    blocking,
    check_arithmetic,
    check_bank,
    check_duplicate,
    check_vendor,
    check_zatca,
)

# ---------- pure checks ----------


def by_name(results):
    return {r.name: r for r in results}


def test_arithmetic_pass():
    r = by_name(check_arithmetic("100.00", "15.00", "115.00", ["60.00", "40.00"]))
    assert r["net_amount"].status == PASS and r["gross_amount"].status == PASS


def test_arithmetic_fail_on_gross_mismatch():
    r = by_name(check_arithmetic("100.00", "15.00", "120.00", ["100.00"]))
    assert r["gross_amount"].status == FAIL


def test_arithmetic_within_tolerance():
    r = by_name(check_arithmetic("100.00", "15.00", "115.01", ["100.00"]))
    assert r["gross_amount"].status == PASS


def test_arithmetic_not_checked_when_line_missing():
    r = by_name(check_arithmetic("100.00", "15.00", "115.00", ["100.00", None]))
    assert r["net_amount"].status == NOT_CHECKED


def test_zatca_foreign_supplier_not_applicable():
    assert check_zatca("NL").status == NOT_APPLICABLE


def test_zatca_unknown_country_not_checked():
    assert check_zatca("").status == NOT_CHECKED


def test_zatca_saudi_supplier_not_checked_until_implemented():
    assert check_zatca("SA").status == NOT_CHECKED


def test_vendor_not_in_sap_fails():
    assert check_vendor("100", None).status == FAIL


def test_vendor_matches_padded_id():
    vendor = {"vendor_id": "0000000100", "name": "ACME", "country": "NL"}
    assert check_vendor("100", vendor).status == PASS


def test_vendor_without_id_not_checked():
    assert check_vendor("", None).status == NOT_CHECKED


def test_bank_match_and_mismatch():
    accounts = [{"iban": "NL91 ABNA 0417 1643 00"}]
    assert check_bank("nl91abna0417164300", accounts).status == PASS
    assert check_bank("NL00XXXX0000000000", accounts).status == FAIL


def test_bank_no_sap_account_fails():
    assert check_bank("NL91ABNA0417164300", []).status == FAIL


def test_bank_not_looked_up_not_checked():
    assert check_bank("NL91ABNA0417164300", None).status == NOT_CHECKED


def test_bank_sap_without_iban_not_checked():
    assert check_bank("NL91ABNA0417164300", [{"iban": ""}]).status == NOT_CHECKED


def test_duplicate_states():
    assert check_duplicate(None).status == NOT_CHECKED
    assert check_duplicate([]).status == PASS
    assert check_duplicate([{"supplier_invoice": "1"}]).status == FAIL


def test_blocking_excludes_not_applicable_and_pass():
    results = [check_zatca("NL"), check_duplicate([]), check_duplicate(None)]
    assert [r.name for r in blocking(results)] == ["duplicate"]


def excel(path, config=None):
    return SAPReader(ExcelTables(path), config=config)


# ---------- Excel reader (headers as in data/sap_excel) ----------


def write(base: Path, name: str, rows):
    pd.DataFrame(rows).astype(str).to_excel(base / name, index=False)


def make_excel(base: Path):
    base.mkdir(parents=True, exist_ok=True)
    write(
        base,
        "LFA1 - Supplier Master Data.xlsx",
        [{"Supplier": "100", "Name": "J A M de Rijk BV", "Country/Region Key": "nl"}],
    )
    write(
        base,
        "LFBK - Vendor Master Bank Details.xlsx",
        [
            {
                "Supplier": "100",
                "Bank Country/Region": "NL",
                "Bank Key": "10000",
                "Bank Account": "123456",
            }
        ],
    )
    write(
        base,
        "TIBAN - IBAN.xlsx",
        [
            {
                "Bank Country/Region": "NL",
                "Bank Key": "10000",
                "Bank Account": "123456",
                "IBAN": "NL91 ABNA 0417 1643 00",
            }
        ],
    )
    write(base, "RBKP - Invoice Document Header.xlsx", [])


def test_excel_vendor_lookup_pads_and_uppercases(tmp_path):
    make_excel(tmp_path)
    vendor = excel(tmp_path).get_vendor("100")
    assert vendor == {
        "vendor_id": "0000000100",
        "name": "J A M de Rijk BV",
        "country": "NL",
    }


def test_excel_vendor_not_found(tmp_path):
    make_excel(tmp_path)
    assert excel(tmp_path).get_vendor("999") is None


def test_excel_bank_account_joins_iban_from_tiban(tmp_path):
    make_excel(tmp_path)
    accounts = excel(tmp_path).get_vendor_bank_accounts("100")
    assert accounts == [
        {"bank_key": "10000", "account": "123456", "iban": "NL91ABNA0417164300"}
    ]
    assert check_bank("NL91ABNA0417164300", accounts).status == PASS


def test_excel_bank_without_tiban_export_is_not_checked(tmp_path):
    make_excel(tmp_path)
    (tmp_path / "TIBAN - IBAN.xlsx").unlink()
    with pytest.raises(ODataError) as exc:
        excel(tmp_path).get_vendor_bank_accounts("100")
    assert exc.value.kind == ODataError.NOT_CONFIGURED


def test_excel_bank_account_without_tiban_row_has_empty_iban(tmp_path):
    make_excel(tmp_path)
    write(
        tmp_path,
        "TIBAN - IBAN.xlsx",
        [
            {
                "Bank Country/Region": "NL",
                "Bank Key": "99999",
                "Bank Account": "1",
                "IBAN": "NL00X",
            }
        ],
    )
    accounts = excel(tmp_path).get_vendor_bank_accounts("100")
    assert accounts == [{"bank_key": "10000", "account": "123456", "iban": ""}]
    assert check_bank("NL91ABNA0417164300", accounts).status == NOT_CHECKED


# ---------- OData reader: vendor and bank ----------


class FakeClient:
    def __init__(self, records):
        self.records = records
        self.calls = []

    def get(self, service, path, params=None):
        self.calls.append((service, path, params))
        return self.records


def odata_config(**overrides):
    base = dict(
        base_url="https://sap.test",
        client="100",
        user="u",
        password="p",
        vendor_service="ZVENDOR_SRV",
        vendor_entity_set="ZVendorSet",
        bank_service="ZBANK_SRV",
        bank_entity_set="ZBankSet",
    )
    base.update(overrides)
    return ODataConfig(**base)


def test_odata_vendor_lookup_filters_and_maps_fields():
    client = FakeClient(
        [
            {
                "Supplier": "0000000100",
                "SupplierName": "J A M de Rijk BV",
                "Country": "nl",
            }
        ]
    )
    reader = ODataSAPReader(odata_config(), client=client)
    vendor = reader.get_vendor("100")
    assert vendor == {
        "vendor_id": "0000000100",
        "name": "J A M de Rijk BV",
        "country": "NL",
    }
    assert client.calls[0][2]["$filter"] == "Supplier eq '0000000100'"


def test_odata_bank_accounts_normalise_iban():
    client = FakeClient(
        [
            {
                "BankIdentification": "10000",
                "BankAccount": "123456",
                "IBAN": "nl91 abna 0417 1643 00",
            }
        ]
    )
    reader = ODataSAPReader(odata_config(), client=client)
    assert reader.get_vendor_bank_accounts("100") == [
        {"bank_key": "10000", "account": "123456", "iban": "NL91ABNA0417164300"}
    ]


def test_odata_vendor_service_off_raises_not_configured():
    reader = ODataSAPReader(odata_config(vendor_service=""), client=FakeClient([]))
    with pytest.raises(ODataError) as exc:
        reader.get_vendor("100")
    assert exc.value.kind == ODataError.NOT_CONFIGURED


# ---------- SCANNER business-check flow (stubs for repo modules not available here) ----------


def load_scanner():
    messages = types.ModuleType("messages")
    messages.say = lambda code, template, **kw: (
        template.format(**kw) if kw else template
    )
    extraction = types.ModuleType("triage.extraction")

    class ContractError(ValueError):
        pass

    class ExtractionError(RuntimeError):
        pass

    extraction.ContractError, extraction.ExtractionError = (
        ContractError,
        ExtractionError,
    )
    extraction.get_engine = lambda: None
    extraction.validate_contract = lambda converted, strict=True: None
    sys.modules.update({"messages": messages, "triage.extraction": extraction})
    # Import as part of the agents package: scanner.py uses relative imports (.finance_rules, .result).
    import importlib

    return importlib.import_module("agents.scanner")


class FakeSAP:
    def __init__(self, vendor=None, accounts=None, existing=None, fail_duplicate=False):
        self.vendor, self.accounts, self.existing = vendor, accounts, existing
        self.fail_duplicate = fail_duplicate

    def get_vendor(self, vendor_id):
        return self.vendor

    def get_vendor_bank_accounts(self, vendor_id):
        return self.accounts

    def find_supplier_invoices(self, party, ref):
        if self.fail_duplicate:
            raise ODataError(
                ODataError.NOT_CONFIGURED, "Duplicate invoice check needs SAP OData"
            )
        return self.existing


CONVERTED = {
    "invoice_source": {
        "invoice_number": "INV-1",
        "vendor_number": "100",
        "net_amount": "100.00",
        "tax_amount": "15.00",
        "total_amount": "115.00",
    },
    "bank_details": {"bank_name": "ABN", "iban": "NL91ABNA0417164300"},
    "line_items": [{"total_amount": 100.0}],
}


def run_checks(sap):
    scanner = load_scanner()
    agent = scanner.ScannerExtractionAgent(client=None, sap_reader=sap)
    return {r.name: r.status for r in agent._business_checks(CONVERTED)}


def test_scanner_all_pass_with_clean_sap():
    vendor = {"vendor_id": "0000000100", "name": "J A M de Rijk BV", "country": "NL"}
    accounts = [{"bank_key": "10000", "account": "1", "iban": "NL91ABNA0417164300"}]
    statuses = run_checks(FakeSAP(vendor=vendor, accounts=accounts, existing=[]))
    assert statuses == {
        "net_amount": PASS,
        "gross_amount": PASS,
        "vendor": PASS,
        "bank": PASS,
        "duplicate": PASS,
        "zatca": NOT_APPLICABLE,
    }


def test_scanner_duplicate_unavailable_is_not_checked():
    vendor = {"vendor_id": "0000000100", "name": "X", "country": "NL"}
    statuses = run_checks(FakeSAP(vendor=vendor, accounts=[], fail_duplicate=True))
    assert statuses["duplicate"] == NOT_CHECKED


def test_scanner_check_specs_match_check_names():
    # Every business check the scanner reports must have a step spec, so the FE step list is complete.
    scanner = load_scanner()
    spec_names = {name for _, _, name, _ in scanner.CHECK_SPECS}
    assert spec_names == {
        "net_amount",
        "gross_amount",
        "vendor",
        "duplicate",
        "bank",
        "zatca",
    }


def test_scanner_without_sap_reader_blocks_sap_checks():
    statuses = run_checks(None)
    assert (
        statuses["vendor"]
        == statuses["bank"]
        == statuses["duplicate"]
        == statuses["zatca"]
        == NOT_CHECKED
    )


# ---------- Excel PO context and duplicate check ----------


def make_po(base: Path):
    write(
        base,
        "EKKO - PO Header.xlsx",
        [
            {
                "Purchasing Document": "4500000001",
                "Company Code": "1000",
                "Supplier": "100",
                "Currency": "SAR",
                "Deletion Indicator": "",
                "Purchasing Doc. Type": "NB",
                "Document Date": "2026-02-01",
                "Status": "",
            }
        ],
    )
    write(
        base,
        "EKPO - PO Line Item.xlsx",
        [
            {
                "Purchasing Document": "4500000001",
                "Item": "10",
                "Package number": "777",
                "Deletion Indicator": "",
                "Short Text": "Freight service",
                "Net Order Value": "150.50",
                "Net Order Price": "150.50",
                "Price Unit": "1",
            }
        ],
    )
    write(
        base,
        "ESLL - Lines of Service Package.xlsx",
        [
            {
                "Package number": "777",
                "Line Number": "1",
                "External Service No.": "SRV-1",
                "Short Text": "Freight",
                "Quantity": "2",
                "Base Unit of Measure": "EA",
                "Gross Price": "150.50",
                "Net Value": "150.50",
                "Tax Code": "V1",
                "Deletion Indicator": "",
            }
        ],
    )
    write(
        base,
        "ESKN - Service Account Assignment.xlsx",
        [{"Package number": "777", "G/L Account": "400000", "Cost Center": "1000"}],
    )
    write(
        base,
        "ESSR - Service Entry Sheet Header Data.xlsx",
        [
            {
                "Entry Sheet": "1000001",
                "Purchasing Document": "4500000001",
                "Currency": "SAR",
                "Net Value": "100",
                "Release indicator": "30",
                "Deletion indicator": "",
            }
        ],
    )


def test_excel_po_context_assembles_from_exports(tmp_path):
    make_excel(tmp_path)
    make_po(tmp_path)
    ctx = excel(tmp_path, config=odata_config()).get_purchase_order_context(
        "4500000001"
    )
    assert ctx["supplier_id"] == "0000000100"
    assert ctx["company_code"] == "1000"
    assert ctx["currency"] == "SAR"
    assert ctx["total_amount"] == "150.50"
    assert ctx["service_lines"][0]["gl_accounts"] == ["400000"]
    assert ctx["service_entry_sheets"][0]["is_accepted"] is True


def test_excel_find_purchase_orders_returns_lines_for_ranking(tmp_path):
    make_excel(tmp_path)
    make_po(tmp_path)
    found = excel(tmp_path).find_purchase_orders(
        "100", "1000", currency="SAR", invoice_amount="150.50", invoice_lines=[]
    )
    assert len(found) == 1
    assert found[0]["purchasing_document"] == "4500000001"
    assert found[0]["net_value"] == "150.50"
    assert found[0]["short_text"] == "Freight service"
    assert found[0]["lines"][0]["description"] == "Freight service"


def test_excel_po_not_found_returns_none(tmp_path):
    make_excel(tmp_path)
    make_po(tmp_path)
    assert (
        excel(tmp_path, config=odata_config()).get_purchase_order_context("9999999999")
        is None
    )


def test_excel_duplicate_found_by_vendor_and_reference(tmp_path):
    make_excel(tmp_path)
    write(
        tmp_path,
        "RBKP - Invoice Document Header.xlsx",
        [
            {
                "Invoice Document No.": "5100000001",
                "Fiscal Year": "2026",
                "Invoicing Party": "100",
                "Reference": "INV-1",
                "Company Code": "1000",
                "Gross Invoice Amount": "115.00",
                "Currency": "SAR",
                "Reversed by": "",
            },
        ],
    )
    found = excel(tmp_path).find_supplier_invoices("100", "INV-1")
    assert found == [
        {
            "supplier_invoice": "5100000001",
            "fiscal_year": "2026",
            "company_code": "1000",
            "status": "POSTED",
            "amount": "115.00",
            "currency": "SAR",
        }
    ]
    assert check_duplicate(found).status == FAIL


def test_excel_duplicate_ignores_reversed_invoice(tmp_path):
    make_excel(tmp_path)
    write(
        tmp_path,
        "RBKP - Invoice Document Header.xlsx",
        [
            {
                "Invoice Document No.": "5100000001",
                "Fiscal Year": "2026",
                "Invoicing Party": "100",
                "Reference": "INV-1",
                "Company Code": "1000",
                "Gross Invoice Amount": "115.00",
                "Currency": "SAR",
                "Reversed by": "5100000009",
            },
        ],
    )
    assert excel(tmp_path).find_supplier_invoices("100", "INV-1") == []


def test_excel_duplicate_without_export_is_not_checked(tmp_path):
    make_excel(tmp_path)
    (tmp_path / "RBKP - Invoice Document Header.xlsx").unlink()
    with pytest.raises(ODataError) as exc:
        excel(tmp_path).find_supplier_invoices("100", "INV-1")
    assert exc.value.kind == ODataError.NOT_CONFIGURED


# ---------- OData reader: PO candidate search and history ----------


class RoutingClient:
    """Answers each OData service with its own records."""

    def __init__(self, by_service):
        self.by_service = by_service

    def get(self, service, path, params=None):
        return self.by_service.get(service, [])


PO_SERVICES = dict(
    po_header_service="PO_HDR",
    po_header_entity_set="POHeader",
    po_item_service="PO_ITM",
    po_item_entity_set="POItem",
    po_history_service="PO_HIST",
    po_history_entity_set="POHist",
)


def po_client():
    return RoutingClient(
        {
            "PO_HDR": [
                {
                    "PurchaseOrder": "4500000001",
                    "Supplier": "0000000100",
                    "CompanyCode": "1000",
                    "DocumentCurrency": "SAR",
                    "PurchasingDocumentDeletionCode": "",
                    "PurchaseOrderDate": "2026-02-01",
                }
            ],
            "PO_ITM": [
                {
                    "PurchaseOrder": "4500000001",
                    "PurchaseOrderItem": "10",
                    "PurchaseOrderItemText": "Freight service",
                    "NetAmount": "150.50",
                    "PurchasingDocumentDeletionCode": "",
                }
            ],
            "PO_HIST": [
                {
                    "PurchaseOrder": "4500000001",
                    "EventType": "1",
                    "PurchasingHistoryCategory": "E",
                    "Quantity": "2",
                    "Amount": "300",
                }
            ],
        }
    )


def test_odata_find_purchase_orders_returns_candidate_with_lines():
    reader = ODataSAPReader(odata_config(**PO_SERVICES), client=po_client())
    found = reader.find_purchase_orders(
        "100", "1000", currency="SAR", invoice_amount="150.50"
    )
    assert len(found) == 1
    assert found[0]["purchasing_document"] == "4500000001"
    assert found[0]["net_value"] == "150.50"
    assert found[0]["short_text"] == "Freight service"
    assert found[0]["lines"][0]["description"] == "Freight service"


def test_odata_po_search_switched_off_raises_not_configured():
    reader = ODataSAPReader(odata_config(), client=po_client())
    with pytest.raises(ODataError) as exc:
        reader.find_purchase_orders("100", "1000")
    assert exc.value.kind == ODataError.NOT_CONFIGURED


def test_odata_po_history_without_codes_is_not_checked():
    reader = ODataSAPReader(odata_config(**PO_SERVICES), client=po_client())
    history = reader.get_po_history("4500000001")
    assert history["row_count"] == 1
    assert (
        history["has_receipt"] is None
    )  # no codes configured yet: not checked, not "no receipt"


@pytest.mark.parametrize(
    "lines, extra, status",
    [
        (["100.00"], {}, "PASS"),
        (["100.80"], {}, "WARNING"),  # rounding
        (["115.00"], {}, "WARNING"),  # line amounts include tax
        (["110.00"], {"discount": "-10.00"}, "WARNING"),
        (["90.00"], {"freight": "10.00"}, "WARNING"),
        (["105.00"], {}, "FAIL"),
    ],
)
def test_net_amount_warns_only_for_small_or_explained_differences(lines, extra, status):
    r = by_name(check_arithmetic("100.00", "15.00", "115.00", lines, **extra))
    assert r["net_amount"].status == status
