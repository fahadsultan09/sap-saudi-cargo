from triage import pipeline


def test_finance_rule_snapshot_uses_thresholds_and_values_from_the_run(monkeypatch):
    monkeypatch.setattr(pipeline, "MIN_CONFIDENCE_THRESHOLD", 0.91)
    monkeypatch.setattr(pipeline, "MIN_REQUIRED_FIELD_CONFIDENCE", 0.87)
    state = {
        "document_type": "INVOICE",
        "header_fields": {name: "value" for name in pipeline.DEFAULT_REQUIRED_FIELDS},
        "field_confidences": {name: 0.9 for name in pipeline.DEFAULT_REQUIRED_FIELDS},
        "line_items": [{"description": "Fuel"}],
    }
    result = pipeline.validate_extraction(state)
    rules = {rule["rule_id"]: rule for rule in result["finance_rules"]}
    assert rules["OVERALL_CONFIDENCE"]["outcome"] == "FAIL"
    assert rules["OVERALL_CONFIDENCE"]["parameter"] == "Minimum confidence: 0.91"
    assert (
        rules["FIELD_CONFIDENCE:invoice_number"]["parameter"]
        == "Minimum confidence: 0.87"
    )
    assert rules["FIELD_CONFIDENCE:invoice_number"]["outcome"] == "PASS"
    assert rules["LINE_ITEMS_PRESENT"]["outcome"] == "PASS"
    assert rules["CONDITIONAL_FIELD:po_number"]["outcome"] == "WARNING"
    assert (
        pipeline.build_triage_result(result)["triage_result"]["finance_rules"]
        == result["finance_rules"]
    )


def test_missing_required_values_and_absent_confidence_are_reported_honestly():
    result = pipeline.validate_extraction(
        {"header_fields": {}, "field_confidences": {}, "line_items": []}
    )
    rules = {rule["rule_id"]: rule for rule in result["finance_rules"]}
    assert rules["REQUIRED_FIELD:invoice_number"]["outcome"] == "FAIL"
    assert rules["FIELD_CONFIDENCE:invoice_number"]["outcome"] == "UNKNOWN"
    assert rules["LINE_ITEMS_PRESENT"]["outcome"] == "FAIL"


# ---- The review screen reads outcome and observed straight from each row, so every row must carry them.


def _screen_row(rule):
    """What the review screen's rules table shows for one row (mirrors frontend/src/pages/Review.jsx)."""
    badge = (
        "PASS"
        if rule.get("outcome") == "PASS"
        else "WARNING" if rule.get("outcome") == "WARNING" else "FAIL"
    )
    name = rule["rule_id"]
    for prefix in ("REQUIRED_FIELD:", "FIELD_CONFIDENCE:", "CONDITIONAL_FIELD:"):
        name = name.removeprefix(prefix)
    return name.replace("_", " "), str(rule.get("observed", "—")), badge


GOOD_INVOICE = {  # invoice HRT-2026-0412 as it was read: real confidences, currency read least clearly
    "document_type": "invoice",
    "header_fields": {
        "invoice_number": "HRT-2026-0412",
        "invoice_date": "2026-11-30",
        "supplier_name": "Al Majlis Hall Rental Co.",
        "total_amount": "31200.0",
        "currency": "SAR",
        "po_number": "4200000001",
    },
    "field_confidences": {
        "invoice_number": 0.9167,
        "invoice_date": 0.9191,
        "supplier_name": 0.8733,
        "total_amount": 0.8892,
        "currency": 0.6474,
    },
    "line_items": [{"description": "Hall rental - event hall, 1 day"}],
}


def test_every_rule_row_has_outcome_and_observed_at_the_top_level():
    for state in (
        GOOD_INVOICE,
        {"header_fields": {}, "field_confidences": {}, "line_items": []},
    ):
        rules = pipeline.validate_extraction(dict(state))["finance_rules"]
        assert rules and all("outcome" in rule and "observed" in rule for rule in rules)


def test_a_good_invoice_shows_pass_everywhere_and_a_warning_for_the_unclear_currency():
    result = pipeline.validate_extraction(dict(GOOD_INVOICE))
    assert (
        result["review_required"] is False and result["missing_required_fields"] == []
    )
    rows = {rule["rule_id"]: _screen_row(rule) for rule in result["finance_rules"]}
    for field in (
        "invoice_number",
        "invoice_date",
        "supplier_name",
        "total_amount",
        "currency",
    ):
        assert (
            rows[f"REQUIRED_FIELD:{field}"][2] == "PASS"
        )  # present: the screen must not show a failure
        assert rows[f"REQUIRED_FIELD:{field}"][1] == "Present"
    assert rows["FIELD_CONFIDENCE:currency"] == (
        "currency",
        "0.65",
        "WARNING",
    )  # read below 0.80, not a failure
    assert rows["FIELD_CONFIDENCE:invoice_number"] == ("invoice number", "0.92", "PASS")
    assert rows["OVERALL_CONFIDENCE"][2] == "PASS" and rows["LINE_ITEMS_PRESENT"] == (
        "LINE ITEMS PRESENT",
        "1",
        "PASS",
    )
    assert rows["CONDITIONAL_FIELD:po_number"][2] == "PASS"
    assert not [name for name, row in rows.items() if row[2] == "FAIL"]


def test_screen_names_have_no_technical_prefix():
    names = [
        _screen_row(rule)[0]
        for rule in pipeline.validate_extraction(dict(GOOD_INVOICE))["finance_rules"]
    ]
    assert "invoice number" in names and not [n for n in names if ":" in n]


def test_a_missing_field_is_the_only_row_that_fails_and_blocks_review():
    state = dict(
        GOOD_INVOICE,
        header_fields={
            k: v
            for k, v in GOOD_INVOICE["header_fields"].items()
            if k != "invoice_date"
        },
    )
    result = pipeline.validate_extraction(state)
    assert (
        result["review_required"] is True
        and "invoice_date" in result["missing_required_fields"]
    )
    rows = {rule["rule_id"]: _screen_row(rule) for rule in result["finance_rules"]}
    assert rows["REQUIRED_FIELD:invoice_date"] == ("invoice date", "Missing", "FAIL")
    assert rows["REQUIRED_FIELD:invoice_number"][2] == "PASS"


def test_confidence_rows_state_the_limit_they_were_checked_against(monkeypatch):
    monkeypatch.setattr(pipeline, "MIN_REQUIRED_FIELD_CONFIDENCE", 0.80)
    rules = {
        r["rule_id"]: r
        for r in pipeline.validate_extraction(dict(GOOD_INVOICE))["finance_rules"]
    }
    assert rules["FIELD_CONFIDENCE:currency"]["parameter"] == "Minimum confidence: 0.8"
