from decimal import Decimal
from pathlib import Path

import httpx
import pandas as pd
import pytest
import yaml

from sap_sources import (
    SapAuthError,
    SapConfigError,
    SapTransientError,
    build_sap_sources,
    resolve_switch,
)
from sap_sources.domains import DOMAINS, SapSources
from sap_sources.excel_reader import ExcelTableReader
from sap_sources.odata_client import ODataClient
from sap_sources.odata_reader import ODataTableReader

ROOT = Path(__file__).resolve().parent.parent

EXCEL_TABLES = {
    "vendor": {"file": "vendor.xlsx", "columns": {"vendor_id": "LIFNR", "name": "NAME1", "country": "LAND1"}},
    "po_header": {"file": "po_h.xlsx", "columns": {"po_number": "EBELN", "vendor_id": "LIFNR", "currency": "WAERS"}},
    "po_lines": {"file": "po_l.xlsx", "columns": {
        "po_number": "EBELN", "item": "EBELP", "material": "MATNR",
        "quantity": "MENGE", "net_price": "NETPR", "currency": "WAERS"}},
    "gl_account": {"file": "gl.xlsx", "columns": {"account": "SAKNR", "chart_of_accounts": "KTOPL"}},
    "cost_center": {"file": "cc.xlsx", "columns": {"cost_center": "KOSTL", "controlling_area": "KOKRS"}},
    "bank": {"file": "bank.xlsx", "columns": {"vendor_id": "LIFNR", "bank_key": "BANKL", "account_number": "BANKN"}},
}

ODATA_TABLES = {
    "vendor": {"service_path": "/sap/opu/odata/sap/API_BUSINESS_PARTNER", "entity_set": "A_BusinessPartner",
               "fields": {"vendor_id": "BusinessPartner", "name": "OrganizationBPName1", "country": "Country"}},
    "po_header": {"service_path": "/sap/opu/odata/sap/PO_SRV", "entity_set": "A_PurchaseOrder",
                  "fields": {"po_number": "PurchaseOrder", "vendor_id": "Supplier", "currency": "DocumentCurrency"}},
    "po_lines": {"service_path": "/sap/opu/odata/sap/PO_SRV", "entity_set": "A_PurchaseOrderItem",
                 "fields": {"po_number": "PurchaseOrder", "item": "PurchaseOrderItem", "material": "Material",
                            "quantity": "OrderQuantity", "net_price": "NetPriceAmount", "currency": "DocumentCurrency"}},
    "gl_account": {"service_path": "/sap/opu/odata/sap/GL_SRV", "entity_set": "GLSet",
                   "fields": {"account": "GLAccount", "chart_of_accounts": "ChartOfAccounts"}},
    "cost_center": {"service_path": "/sap/opu/odata/sap/ZCO_SRV", "entity_set": "ZCostCenterSet",
                    "fields": {"cost_center": "CostCenter", "controlling_area": "ControllingArea"}},
    "bank": {"service_path": "/sap/opu/odata/sap/ZBANK_SRV", "entity_set": "ZVendorBankSet",
             "fields": {"vendor_id": "Supplier", "bank_key": "BankKey", "account_number": "BankAccount"}},
}

# Same business data, expressed in both source formats.
VENDOR = {"LIFNR": "0000000100", "NAME1": "ACME Trading", "LAND1": "SA"}
PO_HEADER = {"EBELN": "4500000001", "LIFNR": "0000000100", "WAERS": "SAR"}
PO_LINE = {"EBELN": "4500000001", "EBELP": "00010", "MATNR": "MAT-1", "MENGE": "2.000", "NETPR": "150.50", "WAERS": "SAR"}


def make_excel_fixtures(base: Path) -> None:
    base.mkdir(parents=True, exist_ok=True)
    frames = {
        "vendor.xlsx": [VENDOR],
        "po_h.xlsx": [PO_HEADER],
        "po_l.xlsx": [PO_LINE],
        "gl.xlsx": [{"SAKNR": "0000400000", "KTOPL": "YCOA"}],
        "cc.xlsx": [{"KOSTL": "0000001000", "KOKRS": "1000"}],
        "bank.xlsx": [{"LIFNR": "0000000100", "BANKL": "10000", "BANKN": "123456"}],
    }
    for name, rows in frames.items():
        pd.DataFrame(rows).astype(str).to_excel(base / name, index=False)


def excel_sources(base: Path) -> SapSources:
    r = ExcelTableReader(base, EXCEL_TABLES)
    return SapSources({d: r for d in DOMAINS})


def odata_sources(handler) -> SapSources:
    client = ODataClient("https://sap.test", "u", "p", backoff=0, transport=httpx.MockTransport(handler))
    r = ODataTableReader(client, ODATA_TABLES)
    return SapSources({d: r for d in DOMAINS})


def v2(results):
    return httpx.Response(200, json={"d": {"results": results}})


# ---------- switch ----------

def test_default_is_excel():
    switch = resolve_switch({}, {})
    assert set(switch.values()) == {"excel"}


def test_precedence_env_domain_over_yaml_over_env_global():
    cfg = {"sap_sources": {"default": "excel", "domains": {"vendors": "excel", "bank_accounts": "odata"}}}
    switch = resolve_switch(cfg, {"SAP_SOURCE": "odata", "SAP_SOURCE_VENDORS": "odata"})
    assert switch["vendors"] == "odata"        # env per-domain beats yaml
    assert switch["bank_accounts"] == "odata"  # yaml per-domain
    assert switch["gl_accounts"] == "odata"    # global env default


def test_invalid_source_rejected():
    with pytest.raises(SapConfigError):
        resolve_switch({}, {"SAP_SOURCE": "sqlite"})


def test_unknown_domain_rejected():
    with pytest.raises(SapConfigError):
        resolve_switch({"sap_sources": {"domains": {"invoices": "odata"}}}, {})


def test_excel_only_does_not_require_odata_credentials(tmp_path):
    make_excel_fixtures(tmp_path / "data" / "sap_excel")
    cfg = yaml.safe_load((ROOT / "config" / "sap_sources.yaml").read_text())
    sources = build_sap_sources(cfg, project_root=tmp_path, env={})  # no SAP_ODATA_* set
    assert isinstance(sources._r["vendors"], ExcelTableReader)


def test_sample_config_declares_all_tables():
    cfg = yaml.safe_load((ROOT / "config" / "sap_sources.yaml").read_text())
    assert set(cfg["excel"]["tables"]) == set(ODATA_TABLES) == set(EXCEL_TABLES)
    assert set(cfg["odata"]["tables"]) == set(ODATA_TABLES)


# ---------- Excel ----------

def test_excel_pads_keys_lost_to_excel(tmp_path):
    base = tmp_path / "x"
    base.mkdir()
    pd.DataFrame([{"LIFNR": "100", "NAME1": "Short Key Co", "LAND1": "AE"}]).astype(str).to_excel(
        base / "vendor.xlsx", index=False)
    sources = SapSources({d: ExcelTableReader(base, EXCEL_TABLES) for d in DOMAINS})
    vendor = sources.get_vendor("100")
    assert vendor is not None and vendor.vendor_id == "0000000100"


def test_excel_missing_column_gives_clear_error(tmp_path):
    base = tmp_path / "x"
    base.mkdir()
    pd.DataFrame([{"WRONG": "1"}]).to_excel(base / "vendor.xlsx", index=False)
    reader = ExcelTableReader(base, EXCEL_TABLES)
    with pytest.raises(SapConfigError, match="missing columns"):
        reader.find("vendor", {"vendor_id": "1"})


def test_excel_purchase_order_with_lines(tmp_path):
    make_excel_fixtures(tmp_path)
    po = excel_sources(tmp_path).get_purchase_order("4500000001")
    assert po.vendor_id == "0000000100" and po.currency == "SAR"
    assert len(po.lines) == 1
    assert po.lines[0].net_price == Decimal("150.50") and po.lines[0].item == "00010"


# ---------- OData client / reader ----------

def test_odata_vendor_filter_and_select():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return v2([{"BusinessPartner": "0000000100", "OrganizationBPName1": "ACME Trading", "Country": "SA"}])

    vendor = odata_sources(handler).get_vendor("100")
    assert vendor.name == "ACME Trading" and vendor.country == "SA"
    assert "API_BUSINESS_PARTNER/A_BusinessPartner" in seen["url"]
    assert "BusinessPartner eq '0000000100'" in seen["url"].replace("+", " ").replace("%27", "'")


def test_odata_escapes_single_quotes_in_keys():
    seen = {}

    def handler(request):
        seen["filter"] = request.url.params["$filter"]
        return v2([])

    odata_sources(handler).get_vendor("O'Brien")
    assert seen["filter"] == "BusinessPartner eq 'O''Brien'"


def test_odata_v2_and_v4_paging_follows_next_links():
    def handler(request):
        if request.url.path.endswith("A_BusinessPartner") and "skiptoken" not in str(request.url):
            return httpx.Response(200, json={"d": {"results": [{"BusinessPartner": "1"}],
                                                   "__next": "https://sap.test/sap/opu/odata/sap/API_BUSINESS_PARTNER/A_BusinessPartner?$skiptoken=1"}})
        return httpx.Response(200, json={"value": [{"BusinessPartner": "2"}]})

    client = ODataClient("https://sap.test", "u", "p", backoff=0, transport=httpx.MockTransport(handler))
    rows = list(client.query("/sap/opu/odata/sap/API_BUSINESS_PARTNER", "A_BusinessPartner"))
    assert [r["BusinessPartner"] for r in rows] == ["1", "2"]


def test_retry_on_503_then_success():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503)
        return v2([{"BusinessPartner": "0000000100", "OrganizationBPName1": "ACME"}])

    assert odata_sources(handler).get_vendor("100").name == "ACME"
    assert calls["n"] == 2


def test_transient_error_after_max_retries():
    client = ODataClient("https://sap.test", "u", "p", backoff=0, max_retries=2,
                         transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    with pytest.raises(SapTransientError):
        list(client.query("/s", "E"))


def test_auth_error_not_retried():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(401)

    with pytest.raises(SapAuthError):
        odata_sources(handler).get_vendor("100")
    assert calls["n"] == 1


def test_not_found_returns_none():
    assert odata_sources(lambda r: v2([])).get_vendor("999") is None


# ---------- parity: the switch must not change results ----------

def test_excel_and_odata_return_identical_objects(tmp_path):
    make_excel_fixtures(tmp_path)

    def handler(request):
        path = request.url.path
        if path.endswith("A_BusinessPartner"):
            return v2([{"BusinessPartner": "0000000100", "OrganizationBPName1": "ACME Trading", "Country": "SA"}])
        if path.endswith("A_PurchaseOrder"):
            return v2([{"PurchaseOrder": "4500000001", "Supplier": "0000000100", "DocumentCurrency": "SAR"}])
        if path.endswith("A_PurchaseOrderItem"):
            return v2([{"PurchaseOrder": "4500000001", "PurchaseOrderItem": "00010", "Material": "MAT-1",
                        "OrderQuantity": "2.000", "NetPriceAmount": "150.50", "DocumentCurrency": "SAR"}])
        return v2([])

    excel, odata = excel_sources(tmp_path), odata_sources(handler)
    assert excel.get_vendor("100") == odata.get_vendor("100")
    assert excel.get_purchase_order("4500000001") == odata.get_purchase_order("4500000001")


def test_factory_builds_mixed_sources(tmp_path):
    make_excel_fixtures(tmp_path / "data" / "sap_excel")
    cfg = {
        "sap_sources": {"default": "excel", "domains": {"bank_accounts": "odata"}},
        "excel": {"base_dir": "data/sap_excel", "tables": EXCEL_TABLES},
        "odata": {"base_url": "https://sap.test", "tables": ODATA_TABLES,
                  "auth": {"username_env": "U", "password_env": "P"}},
    }
    sources = build_sap_sources(cfg, project_root=tmp_path, env={"U": "u", "P": "p"})
    assert sources.get_vendor("100").name == "ACME Trading"          # served by Excel
    assert isinstance(sources._r["bank_accounts"], ODataTableReader)  # switched to OData (no network call made)
    assert isinstance(sources._r["vendors"], ExcelTableReader)
