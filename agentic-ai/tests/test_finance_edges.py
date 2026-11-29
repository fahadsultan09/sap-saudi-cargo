from pathlib import Path

import pytest

from triage import pipeline as p
from triage.state import initial_state


def ent(name, value, conf=0.95):
    e = {"name": name, "confidence": conf}
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        e.update(type="number", numberValue=value)
    else:
        e.update(type="string", stringValue=value)
    return e


def good_entities(total=5006.4):
    return [
        ent("invoice_number", "INV-1"),
        ent("invoice_date", "2026-06-11"),
        ent("supplier_name", "ACME"),
        ent("total_amount", total),
        ent("currency", "SAR"),
    ]


def run(entities, ai={"document_type": "invoice"}):
    state = initial_state(
        file_name="x.pdf",
        classification_extraction=entities,
        detailed_extraction=entities,
        line_items=[{"description": "line"}],
        ai_core_classification=ai,
    )
    state = p.determine_document_type(state)
    if state["document_type"] in p.EXTRACTABLE_TYPES:
        state = p.extract_detailed_fields(state)
        state = p.validate_extraction(state)
    else:
        state = p.review_node(state)
    return p.build_triage_result(state)["triage_result"]


def test_zero_total_is_present():                       # fix 1
    assert "total_amount" not in run(good_entities(total=0))["missing_fields"]


def test_missing_confidence_is_unknown_not_low():       # fix 2
    ents = good_entities()
    ents[0].pop("confidence")
    res = run(ents)
    assert "invoice_number" not in res["low_confidence_fields"]
    assert res["field_flags"]["invoice_number"]["confidence_reported"] is False


def test_whitespace_value_is_missing():                 # fix 3
    ents = good_entities()
    ents[2] = ent("supplier_name", "   ")
    assert "supplier_name" in run(ents)["missing_fields"]


def test_same_value_from_two_sources_is_not_a_conflict():  # fix 4
    res = run(good_entities() + [ent("documentNumber", "INV-1")])
    assert not any("Conflicting" in n for n in res["advisory_notes"])


def test_hyphenated_ai_type_is_recognized():            # fix 5
    assert run(good_entities(), ai={"document_type": "payment-advice"})["document_type"] == "payment_advice"


def test_out_of_range_confidence_is_clamped():          # fix 6
    ents = good_entities()
    ents[0] = ent("invoice_number", "INV-1", conf=1.7)
    res = run(ents)
    assert res["field_flags"]["invoice_number"]["confidence"] == 1.0
    assert any("clamped" in n for n in res["advisory_notes"])


def test_missing_keyword_file_goes_to_review(monkeypatch):  # fix 7
    p._keyword_categories.cache_clear()
    monkeypatch.setattr(p, "DOCUMENT_TYPES_FILE", Path("/nonexistent/document_types.json"))
    res = run(good_entities(), ai={})
    p._keyword_categories.cache_clear()
    assert res["document_type"] == "other"
    assert res["review_required"] is True