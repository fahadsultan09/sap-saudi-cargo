"""AP Core writes its review reasons in business wording straight from the catalog."""
import json
from pathlib import Path

import pytest

from ap_core import messages
from ap_core.review_checks import review_exceptions

CATALOG_FILE = Path(__file__).resolve().parents[2] / "clients" / "saudi-cargo" / "messages.json"
CATALOG = {m["code"]: m["message"] for m in json.loads(CATALOG_FILE.read_text(encoding="utf-8"))["messages"]}


@pytest.fixture()
def business_wording():
    messages.load(CATALOG_FILE)
    yield
    messages.load("")


def test_built_in_wording_without_a_catalog():
    messages.load("")
    reasons = review_exceptions({"blocking": ["REQUIRED_FIELDS_MISSING"], "missing_fields": ["invoice_date"]})
    assert reasons == ["required fields missing", "Missing required fields: invoice_date"]


def test_blocking_codes_and_missing_fields_use_business_wording(business_wording):
    reasons = review_exceptions({"blocking": ["REQUIRED_FIELDS_MISSING"], "missing_fields": ["invoice_date"]})
    assert reasons[0] == CATALOG["BLOCK_REQUIRED_FIELDS_MISSING"]
    assert reasons[1] == messages.fill(CATALOG["CORE_EXC_MISSING_FIELDS"], {"fields": "invoice date"})


def test_unknown_blocking_code_keeps_its_readable_words(business_wording):
    assert review_exceptions({"blocking": ["SOMETHING_NEW"]}) == ["something new"]


def test_po_matching_and_investigation_reasons(business_wording):
    reasons = review_exceptions({"verifier_matching": {"match_status": "FAIL"}, "investigation": {"status": "NEEDS_INVESTIGATION"}})
    assert CATALOG["CORE_EXC_PO_MATCH"] in reasons and CATALOG["CORE_EXC_INVESTIGATION"] in reasons
