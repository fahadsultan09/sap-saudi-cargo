"""PO discovery: filters, scoring, ranking, no-assignment rule, and EKBE classification."""

from agents.po_discovery import CandidateOutcome, discover_po, rank_candidates
from agents.status import Status
from integrations.sap_excel.po_history import (
    RECEIPT,
    UNCLASSIFIED,
    EkbeCodes,
    classify,
    summarise_history,
)

INVOICE = {
    "supplier_id": "0000100001",
    "company_code": "1000",
    "currency": "SAR",
    "total_amount": "1150.00",
    "invoice_date": "2026-03-01",
    "description": "Cleaning services March",
    "contract_reference": "CT-77",
}


def po(number, **extra):
    base = {
        "purchasing_document": number,
        "supplier": "0000100001",
        "company_code": "1000",
        "currency": "SAR",
        "deletion_indicator": "",
        "net_value": "1150.00",
    }
    return {**base, **extra}


def search_step(candidates):
    steps = discover_po(INVOICE, evidence=(), candidates=candidates, policy=None)
    return next(s for s in steps if s.code == "CANDIDATE_SEARCH")


def test_deleted_and_other_supplier_pos_are_dropped():
    candidates = [
        po("4500000001", deletion_indicator="L"),
        po("4500000002", supplier="0000999999"),
        po("4500000003"),
    ]
    steps = discover_po(INVOICE, evidence=(), candidates=candidates, policy=None)
    search = next(s for s in steps if s.code == "CANDIDATE_SEARCH")
    assert search.outcome is CandidateOutcome.ONE
    assert search.detail["candidates"][0]["purchasing_document"] == "4500000003"


def test_contract_match_ranks_first_and_amount_adds_no_points():
    matching = po("4500000010", contract_number="CT-77")
    same_amount_only = po("4500000011", contract_number="CT-99")
    ranked = rank_candidates(INVOICE, [same_amount_only, matching])
    assert ranked[0]["purchasing_document"] == "4500000010"
    assert ranked[0]["score"] == 40
    assert ranked[1]["score"] == 0  # same amount, no other evidence: no points


def test_amount_alone_never_selects_a_candidate():
    steps = discover_po(
        INVOICE,
        evidence=(),
        candidates=[po("4500000020"), po("4500000021")],
        policy=None,
    )
    search = next(s for s in steps if s.code == "CANDIDATE_SEARCH")
    assert search.outcome is CandidateOutcome.MULTIPLE
    assert search.status is Status.WAITING  # a person selects; nothing is assigned


def test_single_candidate_waits_for_confirmation():
    search = search_step([po("4500000030")])
    assert search.outcome is CandidateOutcome.ONE
    assert search.status is Status.WAITING
    assert [i.code for i in search.issues] == ["PO_CANDIDATE_CONFIRMATION"]


def test_no_candidate_and_no_policy_holds_the_invoice():
    steps = discover_po(INVOICE, evidence=(), candidates=[], policy=None)
    eligibility = next(s for s in steps if s.code == "NON_PO_ELIGIBILITY")
    assert (
        eligibility.status is Status.WAITING
    )  # unknown policy holds; never assumed eligible


def test_sap_unavailable_fails_the_search():
    search = search_step(None)
    assert search.status is Status.FAILED


def test_reference_in_document_skips_search():
    steps = discover_po(
        INVOICE,
        evidence=[{"value": "4500001234", "page": 1}],
        candidates=[po("4500000040")],
        policy=None,
    )
    search = next(s for s in steps if s.code == "CANDIDATE_SEARCH")
    assert search.status is Status.SKIPPED


def test_ekbe_without_codes_is_unclassified_and_receipt_unknown():
    row = {"event_type": "9", "history_category": "D"}
    assert classify(row, EkbeCodes()) == UNCLASSIFIED
    summary = summarise_history([row], EkbeCodes())
    assert summary["has_receipt"] is None  # not checked, not "no receipt"
    assert summary["codes_to_confirm"] == [{"event_type": "9", "history_category": "D"}]


def test_ekbe_with_codes_counts_receipts():
    codes = EkbeCodes(receipt_event_types=frozenset({"1"}))
    rows = [
        {"event_type": "1", "history_category": "E", "quantity": "2"},
        {"event_type": "9", "history_category": "D", "quantity": "", "amount": "10"},
    ]
    summary = summarise_history(rows, codes)
    assert classify(rows[0], codes) == RECEIPT
    assert summary["has_receipt"] is True
    assert summary["received_quantity"] == "2"
    assert summary["other_count"] == 1
