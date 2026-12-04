"""The agents write business-friendly wording straight from the catalog (clients/saudi-cargo/messages.json)."""

import json
import re
from pathlib import Path

import pytest

import messages
from agents.verifier import (
    VerifierMatchingAgent,
)  # noqa: F401  (imported so the agents load the helper)

from .test_sap_odata_verifier import FakeSAP, good_sap, invoice, sheet, verifier

ROOT = Path(__file__).resolve().parents[2]
CATALOG_FILE = ROOT / "clients" / "saudi-cargo" / "messages.json"
CATALOG = {
    m["code"]: m
    for m in json.loads(CATALOG_FILE.read_text(encoding="utf-8"))["messages"]
}


@pytest.fixture()
def business_wording():
    messages.load(CATALOG_FILE)
    yield
    messages.load("")  # the rest of the suite checks the built-in wording


def friendly(code, **values):
    return messages.fill(CATALOG[code]["message"], values)


def test_without_a_catalog_the_built_in_wording_is_used():
    messages.load("")
    assert (
        messages.say(
            "STEP_PO_FOUND", "PO {po_number} found in SAP.", po_number="4200000001"
        )
        == "PO 4200000001 found in SAP."
    )


def test_missing_catalog_file_means_no_catalog_not_an_error(tmp_path):
    assert messages.load(tmp_path / "nope.json") == 0
    messages.load("")


def test_broken_catalog_file_stops_start_up(tmp_path):
    bad = tmp_path / "messages.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(RuntimeError):
        messages.load(bad)
    messages.load("")


def test_catalog_is_valid_and_wording_only_uses_placeholders_of_the_original():
    placeholder = re.compile(r"\{([a-z_][a-z0-9_]*)\}")
    assert len(CATALOG) == len(
        json.loads(CATALOG_FILE.read_text(encoding="utf-8"))["messages"]
    )  # codes are unique
    for code, entry in CATALOG.items():
        assert entry["type"] in {"success", "warning", "error", "info"}, code
        assert set(placeholder.findall(entry["message"])) <= set(
            placeholder.findall(entry["technical"])
        ), code


def test_say_fills_values_and_shows_field_names_as_words(business_wording):
    text = messages.say(
        "REVIEW_MISSING_REQUIRED",
        "Missing required fields: {fields}",
        fields="invoice_date, supplier_name",
    )
    assert text == friendly(
        "REVIEW_MISSING_REQUIRED", fields="invoice date, supplier name"
    )
    assert "_" not in text and "{" not in text


def test_a_value_that_was_not_given_never_shows_braces(business_wording):
    assert "{" not in messages.say("STEP_PO_FOUND", "x")


def test_verifier_steps_use_business_wording_when_the_po_is_not_in_sap(
    business_wording,
):
    result = verifier(FakeSAP()).run(invoice())
    steps = {s["step"]: s for s in result["steps"]}
    assert steps["po_lookup"]["message"] == friendly(
        "STEP_PO_NOT_FOUND", po_number="4200001310"
    )
    assert steps["po_request"]["message"] == friendly("STEP_PO_REQUEST_NEEDED")
    assert steps["po_lookup"]["label"] == friendly("STEP_LABEL_PO_LOOKUP")
    # (first-approval step disabled for now)
    # assert steps["first_approval"]["message"] == friendly("STEP_FIRST_APPROVAL_NOT_IMPLEMENTED")
    assert "first_approval" not in steps


def test_verifier_failed_step_uses_the_reasons_own_sentence(business_wording):
    result = verifier(good_sap(sheets=[sheet(approval="")])).run(invoice())
    steps = {s["step"]: s for s in result["steps"]}
    assert steps["ses_lookup"]["message"] == friendly("SES_NOT_ACCEPTED")
    assert steps["ses_request"]["message"] == friendly("STEP_SES_REQUEST_NEEDED")


def test_verifier_passing_steps_use_business_wording(business_wording):
    result = verifier(good_sap()).run(invoice())
    steps = {s["step"]: s for s in result["steps"]}
    assert steps["po_lookup"]["message"] == friendly(
        "STEP_PO_FOUND", po_number="4200001310"
    )
    assert steps["line_matching"]["message"] == friendly(
        "STEP_LINES_OK", matched=1, total=1
    )
    assert steps["ses_lookup"]["message"] == friendly(
        "STEP_SES_ACCEPTED", sheet="1000000227"
    )


def test_orchestrator_trace_summaries_use_business_wording(business_wording):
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
    summary = {t.agent: t.summary for t in result.agent_trace}
    assert summary["CLASSIFIER"] == friendly("CLASSIFIER_DONE", document_type="invoice")
    assert summary["FINANCE_RULES"] == friendly("RULES_DONE")
    assert summary["VERIFIER"] == friendly("VERIFIER_DONE", result="PASS")


def test_source_check_labels_and_messages_use_business_wording(business_wording):
    from agents.source_check import _row

    row = _row("purchase_order", "Purchase order", "1", "1", "EKKO", "MATCH", "x")
    assert row["label"] == friendly("SRC_LABEL_PURCHASE_ORDER")


def test_every_catalog_code_is_used_by_the_code_or_known_to_be_internal():
    """A code nobody uses is wording that never reaches a screen."""
    internal = (
        {  # triage log notes and one internal exception: never part of a response
            "DOCTYPE_BY_AI",
            "DOCTYPE_BY_KEYWORD",
            "DOCTYPE_AI_FAILED",
            "DOCTYPE_AI_UNRECOGNIZED",
            "DOCTYPE_KEYWORD_OTHER",
            "DOCTYPE_RULES_UNAVAILABLE",
            "DOCTYPE_ELIGIBLE",
            "DOCTYPE_NOT_ELIGIBLE",
            "SCANNER_ENGINE_NOT_MAPPING",
            "STEP_SES_REQUEST_UNKNOWN",  # covered by the generic 'Not checked' wording
        }
    )
    built_from_a_prefix = ("SRC_LABEL_", "BLOCK_", "FINDING_")
    source = ""
    for base in (ROOT / "agentic-ai" / "src", ROOT / "ap-core-service" / "ap_core"):
        for path in base.rglob("*.py"):
            if path.name != "messages.py" and path.parent.name != "messages":
                source += path.read_text(encoding="utf-8", errors="ignore")
    unused = [
        c
        for c in CATALOG
        if f'"{c}"' not in source
        and not c.startswith(built_from_a_prefix)
        and c not in internal
    ]
    assert not unused, f"catalog codes no code uses: {unused}"
