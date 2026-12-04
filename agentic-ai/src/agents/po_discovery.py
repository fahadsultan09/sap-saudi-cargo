"""PO discovery for invoices without a valid PO (flow document, Steps 1-6).

Runs only when the extracted PO is missing or invalid. Pure logic: the caller passes
the evidence from the document re-check and the SAP candidates from the candidate search.

Rules this module enforces:
  - A blank PO field is not proof of a non-PO invoice.
  - Candidates are leads only. Nothing here assigns a PO; a person confirms it.
  - Amount alone never selects a candidate.
  - Unknown policy holds the invoice. It never assumes eligibility.

Steps, in order:
  DOCUMENT_RECHECK   (LENS)  look for a PO reference in the invoice and attachments
  CANDIDATE_SEARCH   (PRISM) search SAP for open POs for the supplier and company code
  NON_PO_ELIGIBILITY (rules) apply the approved non-PO policy, only when no candidate exists
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

from messages import say

from .non_po_policy import NonPoPolicy, PolicyOutcome, evaluate_non_po
from .result import Issue, Step, make_step
from .source_check import _same_name
from shared.status import Severity, Status


class RecheckOutcome(StrEnum):
    REFERENCE_FOUND = "REFERENCE_FOUND"  # validate it in SAP next
    NOT_FOUND = "NOT_FOUND"


RECHECK_STATUS: dict[StrEnum, Status] = {
    RecheckOutcome.REFERENCE_FOUND: Status.WAITING,
    RecheckOutcome.NOT_FOUND: Status.SUCCESS,
}


class CandidateOutcome(StrEnum):
    NONE = "NONE"
    ONE = "ONE"  # a person must confirm
    MULTIPLE = "MULTIPLE"  # a person must select
    NO_SUPPLIER = "NO_SUPPLIER"  # cannot search without a supplier
    SAP_UNAVAILABLE = "SAP_UNAVAILABLE"
    NOT_RUN = "NOT_RUN"  # a PO reference was found, so no search


CANDIDATE_STATUS: dict[StrEnum, Status] = {
    CandidateOutcome.NONE: Status.SUCCESS,
    CandidateOutcome.ONE: Status.WAITING,
    CandidateOutcome.MULTIPLE: Status.WAITING,
    CandidateOutcome.NO_SUPPLIER: Status.FAILED,
    CandidateOutcome.SAP_UNAVAILABLE: Status.FAILED,
    CandidateOutcome.NOT_RUN: Status.SKIPPED,
}


class EligibilityOutcome(StrEnum):
    ELIGIBLE = "ELIGIBLE"
    NOT_ELIGIBLE = "NOT_ELIGIBLE"
    PROHIBITED = "PROHIBITED"
    UNKNOWN_POLICY = "UNKNOWN_POLICY"
    NOT_RUN = "NOT_RUN"  # a candidate exists, so the non-PO route is not needed yet


ELIGIBILITY_STATUS: dict[StrEnum, Status] = {
    EligibilityOutcome.ELIGIBLE: Status.SUCCESS,
    EligibilityOutcome.NOT_ELIGIBLE: Status.WAITING,
    EligibilityOutcome.PROHIBITED: Status.FAILED,
    EligibilityOutcome.UNKNOWN_POLICY: Status.WAITING,
    EligibilityOutcome.NOT_RUN: Status.SKIPPED,
}

_POLICY_TO_ELIGIBILITY = {
    PolicyOutcome.ELIGIBLE: EligibilityOutcome.ELIGIBLE,
    PolicyOutcome.NOT_ELIGIBLE: EligibilityOutcome.NOT_ELIGIBLE,
    PolicyOutcome.PROHIBITED: EligibilityOutcome.PROHIBITED,
    PolicyOutcome.UNKNOWN_POLICY: EligibilityOutcome.UNKNOWN_POLICY,
}


def _step(
    *,
    code: str,
    label: str,
    outcome: StrEnum,
    status_map: Mapping[StrEnum, Status],
    reason: str,
    issue: tuple[str, Severity] | None = None,
    detail_ref: str | None = None,
    detail: Mapping[str, Any] | None = None,
) -> Step:
    step = make_step(
        code=code,
        label=label,
        outcome=outcome,
        outcome_status=status_map,
        mandatory=True,
        reason=reason,
        detail_ref=detail_ref,
        detail=dict(detail or {}),
    )
    if issue is not None:
        issue_code, severity = issue
        step = replace(step, issues=(Issue(issue_code, severity, reason),))
    return step


def identify_supplier(
    reader: Any,
    *,
    supplier_number: object = "",
    name: object = "",
    tax_id: object = "",
    iban: object = "",
    bank_account: object = "",
    bank_key: object = "",
) -> dict[str, Any]:
    """Find the SAP supplier of an invoice that has no PO (Scenario 3).

    In order: LFA1 by supplier number and name; by tax ID (STCD1/STCD2); by bank account
    (TIBAN for an IBAN, else LFBK). The first single match wins. SAP errors are raised.

    method: NUMBER_AND_NAME, NUMBER_ONLY (no name on the invoice), TAX_ID, BANK or "".
    """
    number, name, tax_id = (str(v or "").strip() for v in (supplier_number, name, tax_id))
    iban, bank_account, bank_key = (
        str(v or "").strip() for v in (iban, bank_account, bank_key)
    )
    result: dict[str, Any] = {
        "vendor_id": "",
        "method": "",
        "tried": [],
        "number_name_mismatch": "",  # SAP name when the number belongs to someone else
    }

    def found(vendor_id: str, method: str) -> dict[str, Any]:
        master = reader.get_vendor_master(vendor_id)
        result.update(vendor_id=master["vendor_id"] if master else vendor_id, method=method)
        return result

    if number:
        result["tried"].append("supplier number and name")
        master = reader.get_vendor_master(number)
        if master and not name:
            return found(number, "NUMBER_ONLY")
        if master and _same_name(name, master.get("name", "")):
            return found(number, "NUMBER_AND_NAME")
        if master:
            result["number_name_mismatch"] = master.get("name", "")
    if tax_id:
        result["tried"].append("tax ID")
        vendor_id = reader.find_vendor_by_tax_id(tax_id)
        if vendor_id:
            return found(vendor_id, "TAX_ID")
    if iban or (bank_account and bank_key):
        result["tried"].append("bank account")
        matches = reader.find_vendors_by_bank(
            iban=iban, account=bank_account, bank_key=bank_key
        )
        if len(matches) == 1:
            return found(matches[0], "BANK")
    return result


def filter_candidates(
    invoice: Mapping[str, object], candidates: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Keep POs for this supplier, company code and currency that are not deleted.

    The amount is deliberately not a filter. It is only shown for comparison.
    """
    # LIFNR is zero-padded in some exports and not in others.
    supplier = str(invoice.get("supplier_id") or "").strip().lstrip("0")
    company = str(invoice.get("company_code") or "").strip()
    currency = str(invoice.get("currency") or "").strip().upper()
    kept: list[dict[str, Any]] = []
    for po in candidates:
        if str(po.get("supplier") or "").strip().lstrip("0") != supplier:
            continue
        if company and str(po.get("company_code") or "").strip() != company:
            continue
        if currency and str(po.get("currency") or "").strip().upper() != currency:
            continue
        if str(po.get("deletion_indicator") or "").strip():
            continue
        kept.append(dict(po))
    return kept


def _amount_gap(invoice: Mapping[str, object], po: Mapping[str, Any]) -> str | None:
    try:
        inv = Decimal(str(invoice.get("total_amount") or "").replace(",", ""))
        pov = Decimal(str(po.get("net_value") or "").replace(",", ""))
    except (InvalidOperation, ValueError):
        return None
    return f"{inv - pov:.2f}"


# ---------------------------------------------------------------- candidate scoring
# Scoring only orders the candidates for the person who confirms them. It never selects one.
# Amount is shown as a gap but earns no points: amount alone is not sufficient evidence.
POINTS = {"contract": 40, "delivery": 25, "service": 25, "description": 20, "date": 5}

_TOKEN = re.compile(r"[a-z0-9]{3,}")
_STOPWORDS = frozenset({"the", "and", "for", "with", "from", "this", "invoice"})
_DATE_WINDOW_DAYS = 365


def _norm(value: object) -> str:
    return str(value or "").strip().upper()


def _values(value: object) -> set[str]:
    """A SAP field that may hold one value or a list of them."""
    items = value if isinstance(value, (list, tuple, set, frozenset)) else [value]
    return {_norm(v) for v in items if _norm(v)}


def _code_signal(invoice_value: object, po_values: object) -> str:
    wanted = _norm(invoice_value)
    if not wanted:
        return "NOT_PRESENT"
    known = _values(po_values)
    if not known:
        return "NOT_CHECKED"  # SAP field not in the export: no evidence either way
    return "MATCH" if wanted in known else "MISMATCH"


def _text_signal(invoice_text: object, po_text: object) -> str:
    wanted = set(_TOKEN.findall(str(invoice_text or "").lower())) - _STOPWORDS
    if not wanted:
        return "NOT_PRESENT"
    known = set(_TOKEN.findall(str(po_text or "").lower())) - _STOPWORDS
    if not known:
        return "NOT_CHECKED"
    return "MATCH" if len(wanted & known) / len(wanted) >= 0.5 else "MISMATCH"


def _date_signal(invoice_date: object, po_date: object) -> str:
    if not str(invoice_date or "").strip():
        return "NOT_PRESENT"
    try:
        gap = abs(
            date.fromisoformat(str(invoice_date)[:10])
            - date.fromisoformat(str(po_date)[:10])
        ).days
    except ValueError:
        return "NOT_CHECKED"
    return "MATCH" if gap <= _DATE_WINDOW_DAYS else "MISMATCH"


def _line_match_signal(
    invoice_lines: object,
    po_lines: object,
) -> dict[str, Any]:
    """Compare invoice descriptions with active PO item descriptions.

    Amounts and quantities support a text match; they never create a match
    on their own.
    """
    if not isinstance(invoice_lines, list) or not invoice_lines:
        return {"verdict": "NOT_PRESENT", "matched_lines": 0, "total_lines": 0}

    active_po_lines = [
        line
        for line in (po_lines if isinstance(po_lines, list) else [])
        if isinstance(line, Mapping)
        and line.get("is_active", True)
        and str(line.get("description") or "").strip()
    ]
    if not active_po_lines:
        return {
            "verdict": "NOT_CHECKED",
            "matched_lines": 0,
            "total_lines": len(invoice_lines),
        }

    matched = 0
    checked = 0
    details = []

    for invoice_line in invoice_lines:
        if not isinstance(invoice_line, Mapping):
            continue

        description = str(
            invoice_line.get("description")
            or invoice_line.get("short_text")
            or invoice_line.get("text")
            or ""
        )
        tokens = set(_TOKEN.findall(description.lower())) - _STOPWORDS
        if not tokens:
            continue

        checked += 1
        best_ratio = 0.0
        best_po_item = None

        for po_line in active_po_lines:
            po_text = str(po_line.get("description") or "")
            po_tokens = set(_TOKEN.findall(po_text.lower())) - _STOPWORDS
            if not po_tokens:
                continue

            ratio = len(tokens & po_tokens) / len(tokens)
            if ratio > best_ratio:
                best_ratio = ratio
                best_po_item = po_line.get("item")

        is_match = best_ratio >= 0.5
        if is_match:
            matched += 1

        details.append(
            {
                "invoice_description": description,
                "matched_po_item": best_po_item,
                "description_overlap": round(best_ratio, 3),
                "matched": is_match,
            }
        )

    if checked == 0:
        verdict = "NOT_CHECKED"
    elif matched == checked:
        verdict = "MATCH"
    elif matched > 0:
        verdict = "PARTIAL_MATCH"
    else:
        verdict = "MISMATCH"

    return {
        "verdict": verdict,
        "matched_lines": matched,
        "total_lines": checked,
        "details": details,
    }


def score_candidate(
    invoice: Mapping[str, object], po: Mapping[str, Any]
) -> dict[str, Any]:
    """Score candidate evidence for human review; never auto-select a PO."""
    line_evidence = _line_match_signal(
        invoice.get("line_items") or invoice.get("lines"),
        po.get("lines"),
    )

    signals = {
        "contract": _code_signal(
            invoice.get("contract_reference"), po.get("contract_number")
        ),
        "delivery": _code_signal(
            invoice.get("delivery_reference"), po.get("delivery_numbers")
        ),
        "service": _code_signal(
            invoice.get("service_reference"), po.get("service_numbers")
        ),
        "description": _text_signal(invoice.get("description"), po.get("short_text")),
        "date": _date_signal(invoice.get("invoice_date"), po.get("document_date")),
        "line_items": line_evidence["verdict"],
    }

    score = sum(
        POINTS[name]
        for name, verdict in signals.items()
        if name in POINTS and verdict == "MATCH"
    )

    # Line evidence adds ranking value only when invoice descriptions
    # overlap with active PO item descriptions.
    if line_evidence["verdict"] == "MATCH":
        score += 30
    elif line_evidence["verdict"] == "PARTIAL_MATCH":
        score += 15

    return {
        "score": score,
        "signals": signals,
        "line_evidence": line_evidence,
    }


def rank_candidates(
    invoice: Mapping[str, object], candidates: Iterable[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Candidates with score, signals and amount gap, best evidence first (ties by PO number)."""
    ranked = []
    for po in candidates:
        scored = score_candidate(invoice, po)
        ranked.append({**po, **scored, "amount_gap": _amount_gap(invoice, po)})
    ranked.sort(key=lambda r: (-r["score"], str(r.get("purchasing_document") or "")))
    return ranked


def discover_po(
    invoice: Mapping[str, object],
    *,
    evidence: Sequence[Mapping[str, Any]] = (),
    candidates: Sequence[Mapping[str, Any]] | None,
    policy: NonPoPolicy | None,
) -> tuple[Step, ...]:
    """Run the discovery steps for an invoice whose PO is missing or invalid.

    evidence:   PO references found by the document re-check (value, page, method).
    candidates: open SAP POs; None means SAP could not be read.
    policy:     approved non-PO policy; None means no policy is configured.
    """
    references = [e for e in evidence if e.get("value")]

    if references:
        first = references[0]
        recheck = _step(
            code="DOCUMENT_RECHECK",
            label="Document re-check",
            outcome=RecheckOutcome.REFERENCE_FOUND,
            status_map=RECHECK_STATUS,
            reason=say(
                "PO_REFERENCE_FOUND",
                "PO reference {value} found on page {page}; validate it in SAP.",
                value=str(first.get("value")),
                page=str(first.get("page", "?")),
            ),
            detail_ref="po_discovery",
            detail={"references": references},
        )
        candidate = _step(
            code="CANDIDATE_SEARCH",
            label="Candidate search",
            outcome=CandidateOutcome.NOT_RUN,
            status_map=CANDIDATE_STATUS,
            reason=say("PO_SEARCH_NOT_NEEDED", "Not needed: a PO reference was found."),
            detail_ref="po_candidates",
        )
        eligibility = _step(
            code="NON_PO_ELIGIBILITY",
            label="Non-PO eligibility",
            outcome=EligibilityOutcome.NOT_RUN,
            status_map=ELIGIBILITY_STATUS,
            reason=say(
                "NONPO_NOT_NEEDED", "Not needed: the invoice has a PO reference."
            ),
            detail_ref="non_po",
        )
        return (recheck, candidate, eligibility)

    recheck = _step(
        code="DOCUMENT_RECHECK",
        label="Document re-check",
        outcome=RecheckOutcome.NOT_FOUND,
        status_map=RECHECK_STATUS,
        reason=say(
            "PO_NOT_IN_DOCUMENT", "No PO reference found in the invoice or attachments."
        ),
        detail_ref="po_discovery",
    )

    if candidates is None:
        search = _step(
            code="CANDIDATE_SEARCH",
            label="Candidate search",
            outcome=CandidateOutcome.SAP_UNAVAILABLE,
            status_map=CANDIDATE_STATUS,
            reason=say(
                "PO_SAP_UNAVAILABLE",
                "SAP could not be read; candidate search did not run.",
            ),
            issue=("SAP_UNAVAILABLE", Severity.BLOCKING),
            detail_ref="po_candidates",
        )
        matches: list[dict[str, Any]] = []
    elif not str(invoice.get("supplier_id") or "").strip():
        search = _step(
            code="CANDIDATE_SEARCH",
            label="Candidate search",
            outcome=CandidateOutcome.NO_SUPPLIER,
            status_map=CANDIDATE_STATUS,
            reason=say(
                "PO_NO_SUPPLIER", "Supplier not identified; cannot search for POs."
            ),
            issue=("CANDIDATE_SEARCH_NEEDS_SUPPLIER", Severity.BLOCKING),
            detail_ref="po_candidates",
        )
        matches = []
    else:
        matches = filter_candidates(invoice, candidates)
        rows = rank_candidates(invoice, matches)
        if not matches:
            outcome = CandidateOutcome.NONE
            search = _step(
                code="CANDIDATE_SEARCH",
                label="Candidate search",
                outcome=outcome,
                status_map=CANDIDATE_STATUS,
                reason=say(
                    "PO_NO_CANDIDATE", "No open PO for this supplier and company code."
                ),
                detail_ref="po_candidates",
                detail={"candidates": rows},
            )
        elif len(matches) == 1:
            search = _step(
                code="CANDIDATE_SEARCH",
                label="Candidate search",
                outcome=CandidateOutcome.ONE,
                status_map=CANDIDATE_STATUS,
                reason=say(
                    "PO_ONE_CANDIDATE",
                    "One candidate PO {po}; a person must confirm it.",
                    po=str(rows[0].get("purchasing_document")),
                ),
                issue=("PO_CANDIDATE_CONFIRMATION", Severity.DECISION),
                detail_ref="po_candidates",
                detail={"candidates": rows},
            )
        else:
            search = _step(
                code="CANDIDATE_SEARCH",
                label="Candidate search",
                outcome=CandidateOutcome.MULTIPLE,
                status_map=CANDIDATE_STATUS,
                reason=say(
                    "PO_MULTIPLE_CANDIDATES",
                    "{count} candidate POs; a person must select one.",
                    count=str(len(matches)),
                ),
                issue=("PO_CANDIDATE_SELECTION", Severity.DECISION),
                detail_ref="po_candidates",
                detail={"candidates": rows},
            )

    # The non-PO route is only needed when there is no candidate to confirm.
    if search.outcome is CandidateOutcome.NONE:
        decision = evaluate_non_po(invoice, policy)
        outcome = _POLICY_TO_ELIGIBILITY[decision.outcome]
        issue = {
            EligibilityOutcome.NOT_ELIGIBLE: ("NON_PO_NOT_ELIGIBLE", Severity.DECISION),
            EligibilityOutcome.UNKNOWN_POLICY: (
                "NON_PO_POLICY_UNKNOWN",
                Severity.DECISION,
            ),
            EligibilityOutcome.PROHIBITED: ("NON_PO_PROHIBITED", Severity.BLOCKING),
        }.get(outcome)
        eligibility = _step(
            code="NON_PO_ELIGIBILITY",
            label="Non-PO eligibility",
            outcome=outcome,
            status_map=ELIGIBILITY_STATUS,
            reason=decision.reason,
            issue=issue,
            detail_ref="non_po",
            detail={
                "policy": policy.name if policy else None,
                "version": policy.version if policy else None,
            },
        )
    else:
        eligibility = _step(
            code="NON_PO_ELIGIBILITY",
            label="Non-PO eligibility",
            outcome=EligibilityOutcome.NOT_RUN,
            status_map=ELIGIBILITY_STATUS,
            reason=say(
                "NONPO_AWAITS_CANDIDATE",
                "Runs only if the candidate PO is rejected.",
            ),
            detail_ref="non_po",
        )

    return (recheck, search, eligibility)
