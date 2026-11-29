from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from shared.statuses import COMPLETED, FAIL, PASS, UNKNOWN

AMOUNT_RE = re.compile(r"^\d{1,3}(,\d{3})+(\.\d+)?$|^\d+(\.\d+)?$")


def _decimal(value: Any) -> Decimal | None:
    """Parse plain or thousands-grouped amounts. Ambiguous formats return None (treated as missing)."""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not AMOUNT_RE.match(text):
        return None
    try:
        return Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None


class SAPReadOnlyPort(Protocol):
    """Read-only boundary. Implementations must never write to SAP."""

    def get_purchase_order_context(self, po_number: str, supplier_id: str | None = None) -> dict[str, Any] | None: ...


class VerifierMatchingAgent:
    """VERIFIER: checks a PO header against supplied or read-only SAP evidence.

    Checks supplier, company code, currency, and amount. It does not check goods
    receipts or line items. Missing evidence is UNKNOWN, never PASS. It never
    approves, writes to SAP, or changes case state.
    """

    name = "VERIFIER"

    def __init__(self, sap_reader: SAPReadOnlyPort | None = None):
        self.sap_reader = sap_reader

    def run(self, invoice: dict[str, Any], sap_observation: dict[str, Any] | None = None) -> dict[str, Any]:
        po_number = str(invoice.get("po_number") or "").strip()
        if not po_number:
            return self._output(UNKNOWN, ["PO_NUMBER_MISSING"], ["po_number"], po_number, [])

        observation = sap_observation
        if observation is None and self.sap_reader is not None:
            observation = self.sap_reader.get_purchase_order_context(po_number, invoice.get("supplier_id"))
        if not observation:
            return self._output(
                UNKNOWN, ["SAP_PO_CONTEXT_UNAVAILABLE"], ["read_only_sap_po_context"], po_number, []
            )

        reasons: list[str] = []
        missing: list[str] = []

        invoice_supplier = str(invoice.get("supplier_id") or "").strip().casefold()
        po_supplier = str(observation.get("supplier_id") or "").strip().casefold()
        if not invoice_supplier or not po_supplier:
            missing.append("supplier_id")
        elif invoice_supplier != po_supplier:
            reasons.append("SUPPLIER_MISMATCH")

        invoice_company = str(invoice.get("company_code") or "").strip().casefold()
        po_company = str(observation.get("company_code") or "").strip().casefold()
        if not invoice_company or not po_company:
            missing.append("company_code")
        elif invoice_company != po_company:
            reasons.append("COMPANY_CODE_MISMATCH")

        invoice_currency = str(invoice.get("currency") or "").strip().upper()
        po_currency = str(observation.get("currency") or "").strip().upper()
        if not invoice_currency or not po_currency:
            missing.append("currency")
        elif invoice_currency != po_currency:
            reasons.append("CURRENCY_MISMATCH")

        invoice_amount = _decimal(invoice.get("total_amount"))
        po_amount = _decimal(observation.get("available_amount", observation.get("total_amount")))
        if invoice_amount is None or po_amount is None:
            missing.append("comparable_amount")
        elif invoice_amount > po_amount:
            reasons.append("INVOICE_EXCEEDS_PO_AVAILABLE_AMOUNT")

        if not observation.get("fetched_at"):
            missing.append("fetched_at")

        if reasons:
            result = FAIL
        elif missing:
            result = UNKNOWN
        else:
            result = PASS

        evidence = [{
            "source": observation.get("source", "SAP_READ_ONLY_OBSERVATION"),
            "po_number": po_number,
            "fetched_at": observation.get("fetched_at"),
            "snapshot_hash": observation.get("snapshot_hash"),
        }]
        return self._output(result, reasons, missing, po_number, evidence)

    def _output(
        self,
        result: str,
        reason_codes: list[str],
        missing: list[str],
        po_number: str,
        evidence: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return {
            "agent": self.name,
            "status": COMPLETED,
            "result": result,
            "decision_class": "DETERMINISTIC",
            "reason_codes": reason_codes,
            "missing_evidence": missing,
            "recommendation": "continue_to_other_checks" if result == PASS else "manual_review",
            "evidence": evidence,
            "po_number": po_number,
        }