import json

import httpx
import pytest

from agents.verifier import VerifierMatchingAgent
from integrations.sap_odata import ODataClient, ODataConfig, ODataError, ODataSAPReader

BASE = "https://sap.example:44300/sap/opu/odata/sap"
LINES = "ZADDO_PO_SERVICE_LINE_CDS"
SES = "Z_ADDO_SES_SERVICE_SRV"
DEPT = "ZI_ADDO_PO_DEPT_V2_CDS"
INV = "Z_ADDO_SUPPLIER_INVOICE_SRV"


def config(**env):
    values = {
        "SAP_ODATA_ENABLED": "true",
        "SAP_ODATA_BASE_URL": BASE,
        "SAP_ODATA_CLIENT": "300",
        "SAP_ODATA_USER": "tester",
        "SAP_ODATA_PASSWORD": "secret",
        **env,
    }
    return ODataConfig.from_env(values)


def d(*records):
    return {"d": {"results": list(records)}}


def line(item="10", net="100.00", text="Cleaning", deleted="", **extra):
    return {
        "PurchaseOrder": "4200001310",
        "PurchaseOrderItem": item,
        "ServiceLine": "1",
        "ServiceNumber": "S1",
        "ServiceText": text,
        "NetValue": net,
        "Currency": "SAR",
        "IsDeleted": deleted,
        "to_AccountAssignment": {
            "results": [{"GLAccount": "6000", "CostCenter": "CC1"}]
        },
        **extra,
    }


def sheet(
    number="1000000227", approval="30", deleted="", supplier="1100006", company="1000"
):
    return {
        "ServiceEntrySheet": number,
        "PurchaseOrder": "4200001310",
        "Supplier": supplier,
        "CompanyCode": company,
        "Currency": "SAR",
        "ApprovalStatus": approval,
        "IsDeleted": deleted,
    }


class FakeSAP:
    """Answers like SAP Gateway; records every request so tests can assert on the calls."""

    def __init__(self, lines=None, sheets=None, dept=None, invoices=None, status=200):
        self.data = {LINES: lines, SES: sheets, DEPT: dept, INV: invoices}
        self.status = status
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(
                self.status,
                json={
                    "error": {
                        "message": {"value": "boom"},
                        "innererror": {"transactionid": "TX1"},
                    }
                },
            )
        service = request.url.path.split("/")[-2]
        return httpx.Response(200, json=d(*(self.data.get(service) or [])))


def verifier(fake: FakeSAP, **env) -> VerifierMatchingAgent:
    cfg = config(**env)
    reader = ODataSAPReader(
        cfg, client=ODataClient(cfg, transport=httpx.MockTransport(fake))
    )
    return VerifierMatchingAgent(sap_reader=reader)


def invoice(**over):
    base = {
        "po_number": "4200001310",
        "supplier_id": "1100006",
        "company_code": "1000",
        "currency": "SAR",
        "total_amount": "100.00",
        "invoice_number": "INV-1",
        "line_items": [{"description": "Cleaning", "total_amount": "100.00"}],
    }
    base.update(over)
    return base


def good_sap(**over):
    args = {
        "lines": [line()],
        "sheets": [sheet()],
        "dept": [{"PurchaseOrder": "4200001310", "Department": "D1"}],
        "invoices": [],
    }
    args.update(over)
    return FakeSAP(**args)


def test_everything_matches_gives_pass():
    result = verifier(good_sap()).run(invoice())
    assert result["result"] == "PASS", result
    assert {k: v["status"] for k, v in result["checks"].items()} == {
        "po": "PASS",
        "lines": "PASS",
        "ses": "PASS",
    }  # the duplicate check is disabled for now
    assert result["evidence"][0]["source"] == "SAP_ODATA"


def test_no_po_number_stops_at_unknown_and_makes_no_sap_call():
    fake = good_sap()
    result = verifier(fake).run(invoice(po_number=""))
    assert result["result"] == "UNKNOWN" and result["reason_codes"] == [
        "PO_NUMBER_MISSING"
    ]
    assert fake.requests == []


def test_po_not_in_sap_is_a_fail_with_its_own_reason():
    result = verifier(FakeSAP()).run(invoice())
    assert result["result"] == "FAIL" and result["success"] is False
    assert (
        result["reason_codes"] == ["PO_NOT_FOUND_IN_SAP"]
        and result["missing_evidence"] == []
    )


def test_line_amount_not_on_po_fails():
    result = verifier(good_sap()).run(
        invoice(
            total_amount="100.00",
            line_items=[{"description": "Gardening", "total_amount": "55.00"}],
        )
    )
    assert result["checks"]["lines"]["status"] == "FAIL"
    assert "LINE_NOT_ON_PO" in result["reason_codes"] and result["result"] == "FAIL"


def test_line_over_po_line_value_fails_when_matched_by_text():
    result = verifier(good_sap()).run(
        invoice(
            total_amount="90",
            line_items=[{"description": "Cleaning", "total_amount": "150.00"}],
        )
    )
    assert "LINE_EXCEEDS_PO_LINE" in result["checks"]["lines"]["reason_codes"]


def test_deleted_po_lines_are_ignored():
    sap = good_sap(
        lines=[
            line(item="10", net="100.00", deleted="X"),
            line(item="20", net="40.00", text="Other"),
        ]
    )
    result = verifier(sap).run(
        invoice(
            total_amount="40",
            line_items=[{"description": "x", "total_amount": "40.00"}],
        )
    )
    assert result["checks"]["lines"]["status"] == "PASS"
    assert result["checks"]["lines"]["details"]["lines"][0]["po_item"] == "20"


def test_invoice_without_lines_is_unknown_not_pass():
    result = verifier(good_sap()).run(invoice(line_items=[]))
    assert result["checks"]["lines"]["reason_codes"] == ["INVOICE_LINES_MISSING"]
    assert result["result"] == "UNKNOWN"


def test_ses_not_accepted_fails():
    result = verifier(good_sap(sheets=[sheet(approval="")])).run(invoice())
    assert (
        result["checks"]["ses"]["reason_codes"] == ["SES_NOT_ACCEPTED"]
        and result["result"] == "FAIL"
    )


def test_service_po_without_ses_fails():
    result = verifier(good_sap(sheets=[])).run(invoice())
    assert result["checks"]["ses"]["reason_codes"] == ["NO_SERVICE_ENTRY_SHEET"]


def test_referenced_ses_must_exist_and_be_accepted():
    sap = good_sap(sheets=[sheet("1000000227", "30"), sheet("1000000228", "")])
    assert (
        verifier(sap).run(invoice(service_entry_sheet="1000000227"))["checks"]["ses"][
            "status"
        ]
        == "PASS"
    )
    assert verifier(sap).run(invoice(service_entry_sheet="1000000228"))["checks"][
        "ses"
    ]["reason_codes"] == ["SES_NOT_ACCEPTED"]
    assert verifier(sap).run(invoice(service_entry_sheet="9"))["checks"]["ses"][
        "reason_codes"
    ] == ["SES_NOT_FOUND"]


def test_deleted_ses_is_ignored():
    result = verifier(good_sap(sheets=[sheet(deleted="X")])).run(invoice())
    assert result["checks"]["ses"]["reason_codes"] == ["NO_SERVICE_ENTRY_SHEET"]


@pytest.mark.skip(reason="duplicate check is disabled for now")
def test_duplicate_invoice_fails():
    existing = {
        "SupplierInvoice": "5105601223",
        "FiscalYear": "2026",
        "CompanyCode": "1000",
        "SupplierInvoiceStatus": "5",
        "InvoiceGrossAmount": "100.00",
        "DocumentCurrency": "SAR",
    }
    fake = good_sap(invoices=[existing])
    result = verifier(fake).run(invoice())
    assert result["checks"]["duplicate"]["reason_codes"] == ["DUPLICATE_INVOICE"]
    assert result["result"] == "FAIL"
    query = [r for r in fake.requests if INV in r.url.path][0].url.params["$filter"]
    assert (
        query
        == "InvoicingParty eq '1100006' and SupplierInvoiceIDByInvcgParty eq 'INV-1'"
    )


@pytest.mark.skip(reason="duplicate check is disabled for now")
def test_duplicate_in_other_company_code_is_not_a_duplicate():
    other = {"SupplierInvoice": "1", "FiscalYear": "2026", "CompanyCode": "2000"}
    assert (
        verifier(good_sap(invoices=[other])).run(invoice())["checks"]["duplicate"][
            "status"
        ]
        == "PASS"
    )


@pytest.mark.skip(reason="duplicate check is disabled for now")
def test_duplicate_check_needs_vendor_number_and_invoice_number():
    result = verifier(good_sap()).run(invoice(supplier_id="", invoice_number=""))
    assert result["checks"]["duplicate"]["status"] == "UNKNOWN"
    assert set(result["checks"]["duplicate"]["missing_evidence"]) == {
        "supplier_id",
        "invoice_number",
    }


@pytest.mark.skip(reason="duplicate check is disabled for now")
def test_quote_in_invoice_number_is_escaped_in_filter():
    fake = good_sap()
    verifier(fake).run(invoice(invoice_number="A'B"))
    flt = [r for r in fake.requests if INV in r.url.path][0].url.params["$filter"]
    assert "'A''B'" in flt


@pytest.mark.parametrize(
    "status,code",
    [
        (401, "SAP_AUTH_FAILED"),
        (403, "SAP_NOT_AUTHORIZED"),
        (404, "SAP_SERVICE_NOT_FOUND"),
        (500, "SAP_SERVER_ERROR"),
    ],
)
def test_sap_errors_become_unknown_never_pass(status, code):
    result = verifier(FakeSAP(status=status)).run(invoice())
    assert result["result"] == "UNKNOWN" and result["reason_codes"] == [code]


def test_unreachable_sap_is_unknown():
    def refuse(request):
        raise httpx.ConnectError("no route")

    cfg = config()
    reader = ODataSAPReader(
        cfg, client=ODataClient(cfg, transport=httpx.MockTransport(refuse))
    )
    result = VerifierMatchingAgent(sap_reader=reader).run(invoice())
    assert result["result"] == "UNKNOWN" and result["reason_codes"] == [
        "SAP_UNREACHABLE"
    ]


def test_request_carries_client_json_and_basic_auth_and_no_password_in_url():
    fake = good_sap()
    verifier(fake).run(invoice())
    request = fake.requests[0]
    assert (
        request.url.params["sap-client"] == "300"
        and request.url.params["$format"] == "json"
    )
    assert request.headers["authorization"].startswith("Basic ")
    assert "secret" not in str(request.url) and request.method == "GET"
    assert all(r.method == "GET" for r in fake.requests)


def test_another_client_needs_only_env_changes():
    fake = FakeSAP(
        lines=[{"PO": "1", "Item": "10", "Val": "5", "Cur": "EUR"}], sheets=[], dept=[]
    )
    env = {
        "SAP_ODATA_BASE_URL": "https://other:443/odata",
        "SAP_ODATA_CLIENT": "100",
        "SAP_ODATA_PO_LINES_SERVICE": "OTHER_LINES",
        "SAP_ODATA_PO_LINES_ENTITY_SET": "Lines",
        "SAP_ODATA_FIELD_MAP": json.dumps(
            {
                "line_po": "PO",
                "line_item": "Item",
                "line_net_value": "Val",
                "line_currency": "Cur",
            }
        ),
    }
    cfg = config(**env)
    fake.data["OTHER_LINES"] = fake.data.pop(LINES)
    reader = ODataSAPReader(
        cfg, client=ODataClient(cfg, transport=httpx.MockTransport(fake))
    )
    context = reader.get_purchase_order_context("1")
    assert context["currency"] == "EUR" and context["total_amount"] == "5"
    assert fake.requests[0].url.params["sap-client"] == "100"
    assert fake.requests[0].url.params["$filter"] == "PO eq '1'"


def test_missing_credentials_are_reported_by_name_not_value():
    with pytest.raises(ODataError) as err:
        ODataClient(ODataConfig.from_env({"SAP_ODATA_BASE_URL": BASE}))
    assert "SAP_ODATA_USER" in str(err.value) and "SAP_ODATA_PASSWORD" in str(err.value)


def test_bad_field_map_is_rejected():
    with pytest.raises(ValueError):
        ODataConfig.from_env({"SAP_ODATA_FIELD_MAP": '{"nope": "x"}'})
    assert "secret" not in repr(config())


def test_orchestrator_puts_results_into_case_validation():
    from agents.mock_agents import MockClassifierAgent, MockScannerAgent
    from agents.orchestrator import APAgentOrchestrator

    class Rules:
        def run(self, **kwargs):
            return {"review_required": False, "missing_fields": []}

    flow = APAgentOrchestrator(
        classifier=MockClassifierAgent(),
        scanner=MockScannerAgent(),
        rules=Rules(),
        verifier=verifier(good_sap()),
    )
    result = flow.run(
        "invoice.pdf", "invoice.pdf", extended_context={"invoice_fields": invoice()}
    )
    checks = result.validation["checks"]
    assert (checks["po"], checks["lines"], checks["ses"]) == ("PASS",) * 3
    assert result.validation["agents"]["verifier"]["result"] == "PASS"
    verifier_step = [t for t in result.agent_trace if t.agent == "VERIFIER"][0]
    assert verifier_step.details["checks"]["lines"] == "PASS"


def test_department_lookup_is_limited_to_purchase_orders_not_contracts():
    fake = good_sap()
    verifier(fake).run(invoice())
    flt = [r for r in fake.requests if DEPT in r.url.path][0].url.params["$filter"]
    assert flt == "PurchaseOrder eq '4200001310' and PurchasingDocumentCategory eq 'F'"
    fake2 = good_sap()
    verifier(fake2, SAP_ODATA_PO_CATEGORY="").run(invoice())
    assert (
        "Category"
        not in [r for r in fake2.requests if DEPT in r.url.path][0].url.params[
            "$filter"
        ]
    )


def test_skip_company_code_ignores_a_missing_value_but_still_catches_a_real_mismatch():
    sap = lambda: good_sap(sheets=[sheet(company="")])  # SAP gives no company code
    strict = verifier(sap()).run(invoice())
    assert (
        strict["checks"]["po"]["status"] == "UNKNOWN"
        and "company_code" in strict["checks"]["po"]["missing_evidence"]
    )
    relaxed = verifier(sap(), SAP_ODATA_SKIP_COMPANY_CODE="true").run(invoice())
    assert relaxed["checks"]["po"]["status"] == "PASS"
    assert relaxed["checks"]["po"]["details"]["skipped_checks"] == ["company_code"]
    other = verifier(
        good_sap(sheets=[sheet(company="2000")]), SAP_ODATA_SKIP_COMPANY_CODE="true"
    ).run(invoice())
    assert other["checks"]["po"]["reason_codes"] == ["COMPANY_CODE_MISMATCH"]


# "first_approval" and "duplicate_check" are disabled for now.
STEP_KEYS = [
    "po_lookup",
    "po_request",
    "po_header",
    "line_matching",
    "ses_lookup",
    "ses_request",
]


def steps_of(result):
    assert [x["step"] for x in result["steps"]] == STEP_KEYS
    assert all(
        isinstance(x["success"], bool) and isinstance(x["ran"], bool)
        for x in result["steps"]
    )
    return {x["step"]: x for x in result["steps"]}


def test_steps_all_succeed_on_a_clean_invoice():
    result = verifier(good_sap()).run(invoice())
    steps = steps_of(result)
    assert result["success"] is True
    assert {k: v["success"] for k, v in steps.items()} == {k: True for k in STEP_KEYS}
    assert "first_approval" not in steps and "duplicate_check" not in steps
    assert (
        steps["line_matching"]["message"]
        == "1 of 1 invoice lines matched PO service lines."
    )
    assert (
        steps["ses_lookup"]["message"] == "Service entry sheet 1000000227 is accepted."
    )


def test_steps_when_the_po_is_not_in_sap():
    steps = steps_of(verifier(FakeSAP()).run(invoice()))
    assert steps["po_lookup"]["status"] == "FAIL" and steps["po_lookup"]["ran"] is True
    assert (
        steps["po_request"]["success"] is False
        and "Operations" in steps["po_request"]["message"]
    )
    assert (
        steps["line_matching"]["status"] == "UNKNOWN"
        and steps["line_matching"]["ran"] is False
    )
    assert steps["line_matching"]["message"] == "Not checked: the PO is not in SAP."


def test_steps_show_which_check_failed_and_why():
    result = verifier(
        good_sap(
            sheets=[sheet(approval="")],
            invoices=[
                {
                    "SupplierInvoice": "5100000001",
                    "FiscalYear": "2026",
                    "CompanyCode": "1000",
                }
            ],
        )
    ).run(invoice(line_items=[{"description": "Gardening", "total_amount": "75.00"}]))
    steps = steps_of(result)
    assert (
        steps["line_matching"]["success"] is False
        and "no PO service line" in steps["line_matching"]["message"]
    )
    assert (
        steps["ses_lookup"]["status"] == "FAIL"
        and steps["ses_request"]["status"] == "FAIL"
    )
    # (duplicate check disabled for now) the "already exists in SAP" message is not produced
    assert steps["po_lookup"]["success"] is True and result["success"] is False


def test_steps_for_sap_errors_and_missing_po_number_are_unknown_and_not_run():
    for result, code in (
        (verifier(FakeSAP(status=401)).run(invoice()), "SAP_AUTH_FAILED"),
        (verifier(good_sap()).run(invoice(po_number="")), "PO_NUMBER_MISSING"),
    ):
        steps = steps_of(result)
        assert (
            steps["po_lookup"]["status"] == "UNKNOWN"
            and steps["po_lookup"]["ran"] is False
        )
        assert code in steps["po_lookup"]["reason_codes"] and result["success"] is False


def test_ses_not_required_for_a_po_without_services_counts_as_success():
    sap = good_sap(
        lines=[], sheets=[], dept=[{"PurchaseOrder": "4200001310", "Department": "D1"}]
    )
    steps = steps_of(verifier(sap).run(invoice()))
    assert (
        steps["ses_lookup"]["status"] == "NOT_APPLICABLE"
        and steps["ses_lookup"]["success"] is True
    )
    assert steps["ses_request"]["success"] is True


def test_verifier_trace_entry_carries_success_and_steps():
    from agents.mock_agents import MockClassifierAgent, MockScannerAgent
    from agents.orchestrator import APAgentOrchestrator

    class Rules:
        def run(self, **kwargs):
            return {"review_required": False, "missing_fields": []}

    flow = APAgentOrchestrator(
        classifier=MockClassifierAgent(),
        scanner=MockScannerAgent(),
        rules=Rules(),
        verifier=verifier(good_sap()),
    )
    result = flow.run(
        "invoice.pdf", "invoice.pdf", extended_context={"invoice_fields": invoice()}
    )
    details = [t for t in result.agent_trace if t.agent == "VERIFIER"][0].details
    assert (
        details["success"] is True
        and [s["step"] for s in details["steps"]] == STEP_KEYS
    )
    assert details["steps"] == result.validation["verifier_matching"]["steps"]
    assert [s["success"] for s in details["steps"]] == [True] * 6


def test_verifier_reports_whether_live_sap_found_the_po():
    assert verifier(good_sap()).run(invoice())["po_found"] is True
    assert verifier(FakeSAP()).run(invoice())["po_found"] is False
    assert verifier(good_sap()).run(invoice(po_number=""))["po_found"] is None
    assert verifier(FakeSAP(status=401)).run(invoice())["po_found"] is None


def test_live_pass_is_not_turned_into_unknown_by_the_excel_source_check():
    from agents.mock_agents import MockClassifierAgent, MockScannerAgent
    from agents.orchestrator import APAgentOrchestrator
    from agents.source_check import SourceCheckAgent
    from integrations.excel_sap_finance_reader import ExcelSAPFinanceReader

    class NoPoInExport:
        def get_purchase_order_context(self, po_number, supplier_id=None):
            return None

    class Rules:
        def run(self, **kwargs):
            return {"review_required": False, "missing_fields": []}

    flow = APAgentOrchestrator(
        classifier=MockClassifierAgent(),
        scanner=MockScannerAgent(),
        rules=Rules(),
        verifier=verifier(good_sap()),
        source_check=SourceCheckAgent(NoPoInExport(), ExcelSAPFinanceReader()),
    )
    result = flow.run(
        "invoice.pdf", "invoice.pdf", extended_context={"invoice_fields": invoice()}
    )
    assert result.validation["source_verdict"]["status"] == "INCOMPLETE"
    assert "not found" not in result.validation["source_verdict"]["summary"]
    assert result.validation["checks"]["po"] == "PASS"  # the live answer stands


def test_when_live_sap_does_not_have_the_po_either_the_check_stays_not_found():
    from agents.mock_agents import MockClassifierAgent, MockScannerAgent
    from agents.orchestrator import APAgentOrchestrator
    from agents.source_check import SourceCheckAgent
    from integrations.excel_sap_finance_reader import ExcelSAPFinanceReader

    class NoPoInExport:
        def get_purchase_order_context(self, po_number, supplier_id=None):
            return None

    class Rules:
        def run(self, **kwargs):
            return {"review_required": False, "missing_fields": []}

    flow = APAgentOrchestrator(
        classifier=MockClassifierAgent(),
        scanner=MockScannerAgent(),
        rules=Rules(),
        verifier=verifier(FakeSAP()),
        source_check=SourceCheckAgent(NoPoInExport(), ExcelSAPFinanceReader()),
    )
    result = flow.run(
        "invoice.pdf", "invoice.pdf", extended_context={"invoice_fields": invoice()}
    )
    assert result.validation["source_verdict"]["status"] == "NOT_FOUND"
    assert result.validation["checks"]["po"] == "FAIL"  # the VERIFIER's finding is kept
