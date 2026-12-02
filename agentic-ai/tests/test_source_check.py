"""SOURCE_CHECK against the SAP Excel exports, using the PO data maintained for the test invoices."""

import pytest

from agents.source_check import SourceCheckAgent
from integrations.excel_sap_finance_reader import ExcelSAPFinanceReader
from integrations.excel_sap_reader import ExcelSAPReadOnlyReader


@pytest.fixture(scope="module")
def agent():
    return SourceCheckAgent(ExcelSAPReadOnlyReader(), ExcelSAPFinanceReader())


def invoice(po, supplier, currency, net, date):
    return {
        "po_number": po,
        "supplier_name": supplier,
        "currency": currency,
        "net_amount": net,
        "invoice_date": date,
    }


def test_matching_invoice_gets_an_approve_right_away_verdict(agent):
    verdict = agent.run(
        invoice(
            "4500012345", "Gulf Aviation Supplies Co.", "SAR", "57500.00", "2026-10-01"
        )
    )
    assert verdict["status"] == "MATCH"
    assert verdict["discrepancies"] == []
    assert "approve right away" in verdict["summary"]


def test_amount_difference_is_reported_with_both_values(agent):
    verdict = agent.run(
        invoice(
            "4500012601",
            "Coastline Aviation Fuel Services",
            "SAR",
            "1500000",
            "2026-10-12",
        )
    )
    assert verdict["status"] == "MISMATCH"
    assert verdict["discrepancies"] == [
        "In SAP the PO net value is 100,000.00 SAR; the invoice net amount is 1,500,000.00 SAR "
        "(difference 1,400,000.00 SAR)."
    ]


def test_every_check_differs_for_a_no_match_invoice(agent):
    verdict = agent.run(
        invoice("4500012701", "Najd Catering Company", "SAR", "28800", "2026-10-16")
    )
    assert verdict["status"] == "MISMATCH"
    assert not [row for row in verdict["comparisons"] if row["result"] == "MATCH"]
    assert len(verdict["discrepancies"]) == 10


def test_verdict_carries_the_supplier_master_data_with_masked_accounts(agent):
    supplier = agent.run(
        invoice(
            "4500012388",
            "Al Noor Ground Handling Services",
            "SAR",
            "1053000",
            "2026-10-03",
        )
    )["supplier"]
    assert supplier["supplier_id"] == "3000001002"
    assert supplier["name"] == "Al Noor Ground Handling Services"
    assert supplier["city"] == "Riyadh" and supplier["country"] == "SA"
    assert supplier["posting_block"] is False
    assert supplier["bank_accounts"]
    assert all(bank["account"].startswith("···") for bank in supplier["bank_accounts"])


def test_verdict_carries_the_sap_records_for_the_po(agent):
    records = agent.run(
        invoice(
            "4500012388",
            "Al Noor Ground Handling Services",
            "SAR",
            "1053000",
            "2026-10-03",
        )
    )["sap_records"]
    assert records["purchase_order"]["po_number"] == "4500012388"
    assert len(records["purchase_order"]["lines"]) == 3
    assert all(line["received"] for line in records["purchase_order"]["lines"])
    assert records["goods_receipts"]
    assert [account["account"] for account in records["gl_accounts"]] == ["400000"]
    assert not records["gl_accounts"][0]["problem"]


def test_unknown_or_missing_po_is_not_found(agent):
    assert (
        agent.run(invoice("", "Any Supplier", "SAR", "100", "2026-10-01"))["status"]
        == "NOT_FOUND"
    )
    assert (
        agent.run(invoice("9999999999", "Any Supplier", "SAR", "100", "2026-10-01"))[
            "status"
        ]
        == "NOT_FOUND"
    )


def test_missing_amount_leaves_the_check_incomplete(agent):
    verdict = agent.run(
        invoice("4500012345", "Gulf Aviation Supplies Co.", "SAR", "", "2026-10-01")
    )
    assert verdict["status"] == "INCOMPLETE"


class _NoPoReader:
    """An Excel export that does not have the PO."""

    def get_purchase_order_context(self, po_number, supplier_id=None):
        return None


def test_live_sap_found_the_po_so_source_check_does_not_say_it_is_missing():
    verdict = SourceCheckAgent(_NoPoReader(), ExcelSAPFinanceReader()).run(
        {"po_number": "4200000001"}, live_po_found=True
    )
    assert verdict["status"] == "INCOMPLETE"
    assert verdict["discrepancies"] == []
    assert (
        "exists in SAP" in verdict["summary"] and "not found" not in verdict["summary"]
    )
    assert [(r["check"], r["result"]) for r in verdict["comparisons"]] == [
        ("purchase_order", "MATCH")
    ]
    assert verdict["source"] == "SAP_ODATA"


@pytest.mark.parametrize("live", [None, False])
def test_without_a_live_answer_a_po_missing_from_the_export_is_still_not_found(live):
    verdict = SourceCheckAgent(_NoPoReader(), ExcelSAPFinanceReader()).run(
        {"po_number": "4200000001"}, live_po_found=live
    )
    assert verdict["status"] == "NOT_FOUND"
    assert "was not found" in verdict["summary"]


def test_a_po_that_is_in_the_export_is_compared_in_full_even_when_live_sap_found_it(
    agent,
):
    verdict = agent.run(
        invoice(
            "4500012345", "Gulf Aviation Supplies Co.", "SAR", "57500.00", "2026-10-01"
        ),
        live_po_found=True,
    )
    assert verdict["status"] == "MATCH"
