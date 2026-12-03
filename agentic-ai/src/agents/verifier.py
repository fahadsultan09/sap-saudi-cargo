"""VERIFIER (VECTOR): checks the invoice against SAP evidence, read-only.

Steps, in screen order:
  PO_LOOKUP        the PO exists in SAP
  PO_REQUEST       a request to Operations is needed when the PO is not in SAP
  PO_HEADER        supplier, company code, currency and amount agree with the PO
  LINE_MATCHING    invoice lines match PO service lines
  SES_LOOKUP       the referenced service entry sheet exists and is accepted
  SES_REQUEST      a request for a service entry sheet is needed
  CANDIDATE_SEARCH (PRISM) no PO on the invoice, or PO not in SAP: search SAP for candidate POs
  NON_PO_ELIGIBILITY (rules) no candidate: apply the approved non-PO policy

The duplicate invoice check and the first approval step are disabled for now.
Missing SAP evidence is UNKNOWN (never PASS). This agent never approves, writes to SAP,
or assigns a PO. Money uses Decimal.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Any, Protocol

from messages import has, say
from shared.status import FAIL, PASS, UNKNOWN

from .non_po_policy import NonPoPolicy
from .po_discovery import discover_po
from .result import AgentResult, Issue, Step, build_result, derive_status, make_step
from shared.status import Severity, Status

logger = logging.getLogger("sacc_agents")

AGENT = "VERIFIER"
AMOUNT_RE = re.compile(r"^\d{1,3}(,\d{3})+(\.\d+)?$|^\d+(\.\d+)?$")
DEFAULT_TOLERANCE = Decimal("0.01")
NOT_RUN = "NOT_RUN"
NOT_APPLICABLE = "NOT_APPLICABLE"
MAX_REASON_CHARS = 2000


# ---- outcomes and their common status ---------------------------------------------------------
class CheckOutcome(StrEnum):
    PASSED = "PASSED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"  # SAP evidence missing or unreadable
    NOT_RUN = "NOT_RUN"  # this SAP data source does not provide the check
    NOT_APPLICABLE = "NOT_APPLICABLE"


CHECK_STATUS: dict[StrEnum, Status] = {
    CheckOutcome.PASSED: Status.SUCCESS,
    CheckOutcome.FAILED: Status.FAILED,
    CheckOutcome.UNKNOWN: Status.FAILED,
    CheckOutcome.NOT_RUN: Status.FAILED,
    CheckOutcome.NOT_APPLICABLE: Status.SKIPPED,
}
VERDICT_OUTCOME: dict[str, CheckOutcome] = {
    PASS: CheckOutcome.PASSED,
    FAIL: CheckOutcome.FAILED,
    UNKNOWN: CheckOutcome.UNKNOWN,
    NOT_RUN: CheckOutcome.NOT_RUN,
    NOT_APPLICABLE: CheckOutcome.NOT_APPLICABLE,
}


class LookupOutcome(StrEnum):
    FOUND = "FOUND"
    NOT_FOUND = "NOT_FOUND"
    NO_PO_NUMBER = "NO_PO_NUMBER"  # discovery takes over
    UNAVAILABLE = "UNAVAILABLE"  # SAP could not answer


LOOKUP_STATUS: dict[StrEnum, Status] = {
    LookupOutcome.FOUND: Status.SUCCESS,
    LookupOutcome.NOT_FOUND: Status.FAILED,
    LookupOutcome.NO_PO_NUMBER: Status.SKIPPED,
    LookupOutcome.UNAVAILABLE: Status.FAILED,
}


class RequestOutcome(StrEnum):
    NOT_NEEDED = "NOT_NEEDED"
    NEEDED = "NEEDED"  # a person must request it: waiting
    UNKNOWN = "UNKNOWN"
    NOT_REACHED = "NOT_REACHED"


REQUEST_STATUS: dict[StrEnum, Status] = {
    RequestOutcome.NOT_NEEDED: Status.SUCCESS,
    RequestOutcome.NEEDED: Status.WAITING,
    RequestOutcome.UNKNOWN: Status.FAILED,
    RequestOutcome.NOT_REACHED: Status.SKIPPED,
}


class ReachedOutcome(StrEnum):
    NOT_REACHED = "NOT_REACHED"


REACHED_STATUS: dict[StrEnum, Status] = {ReachedOutcome.NOT_REACHED: Status.SKIPPED}


# ---- messages ---------------------------------------------------------------------------------
REASON_TEXT = {
    "PO_NUMBER_MISSING": "the invoice has no PO number",
    "SAP_PO_CONTEXT_UNAVAILABLE": "no SAP data source answered for this PO",
    "PO_NOT_FOUND_IN_SAP": "the PO is not in SAP",
    "SAP_UNREACHABLE": "SAP could not be reached",
    "SAP_AUTH_FAILED": "SAP rejected the user name or password",
    "SAP_NOT_AUTHORIZED": "the SAP user is not authorized for this service",
    "SAP_SERVICE_NOT_FOUND": "the SAP service was not found",
    "SAP_REQUEST_REJECTED": "SAP rejected the request",
    "SAP_SERVER_ERROR": "SAP reported a server error",
    "SAP_ODATA_NOT_CONFIGURED": "the SAP OData service is not configured",
    "SAP_RESPONSE_INVALID": "SAP returned an unreadable answer",
    "SUPPLIER_MISMATCH": "the supplier differs from the PO",
    "COMPANY_CODE_MISMATCH": "the company code differs from the PO",
    "CURRENCY_MISMATCH": "the currency differs from the PO",
    "INVOICE_EXCEEDS_PO_AVAILABLE_AMOUNT": "the invoice amount is above the PO amount",
    "PO_HAS_NO_SERVICE_LINES": "the PO has no service lines",
    "INVOICE_LINES_MISSING": "the invoice has no line items",
    "LINE_AMOUNT_MISSING": "an invoice line has no amount",
    "LINE_NOT_ON_PO": "an invoice line matches no PO service line",
    "LINE_EXCEEDS_PO_LINE": "an invoice line is above its PO service line",
    "NO_SERVICE_ENTRY_SHEET": "no service entry sheet exists",
    "SES_NOT_FOUND": "the referenced service entry sheet does not exist",
    "SES_NOT_ACCEPTED": "the service entry sheet is not accepted",
}


def _why(check: Mapping[str, Any]) -> str:
    codes = check.get("reason_codes") or []
    if codes:
        return "; ".join(REASON_TEXT.get(code, code) for code in codes)
    missing = check.get("missing_evidence") or []
    return "missing " + ", ".join(missing) if missing else "no reason given"


def _reason_sentence(check: Mapping[str, Any]) -> str | None:
    for code in check.get("reason_codes") or []:
        if has(code):
            return say(code, "")
    return None


def _problem(check: Mapping[str, Any], failed: bool) -> str:
    sentence = _reason_sentence(check)
    if sentence:
        return sentence
    if failed:
        return say("STEP_GENERIC_FAILED", "Failed: {reason}.", reason=_why(check))
    return say("STEP_GENERIC_NOT_CHECKED", "Not checked: {reason}.", reason=_why(check))


def _result(
    status: str,
    reasons: list[str] | None = None,
    missing: list[str] | None = None,
    **details: Any,
) -> dict[str, Any]:
    return {
        "status": status,
        "reason_codes": reasons or [],
        "missing_evidence": missing or [],
        "details": details,
    }


def _sap_failure(exc: Exception) -> dict[str, Any]:
    kind = getattr(exc, "kind", None) or "SAP_READ_FAILED"
    return _result(
        UNKNOWN,
        [kind],
        ["sap_data"],
        error=str(exc) if getattr(exc, "kind", None) else type(exc).__name__,
    )


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not AMOUNT_RE.match(text):
        return None
    try:
        return Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


# ---- step builders ----------------------------------------------------------------------------
def _step(
    *,
    code: str,
    label: str,
    outcome: StrEnum,
    status_map: Mapping[StrEnum, Status],
    reason: str,
    detail_ref: str | None = None,
    detail: Mapping[str, Any] | None = None,
    mandatory: bool = True,
) -> Step:
    """Build a step; a failed mandatory step is BLOCKING, a waiting one is DECISION."""
    step = make_step(
        code=code,
        label=label,
        outcome=outcome,
        outcome_status=status_map,
        mandatory=mandatory,
        reason=reason[:MAX_REASON_CHARS],
        detail_ref=detail_ref,
        detail=dict(detail or {}),
    )
    issue_code = f"{code}_{outcome.value}"
    if step.status is Status.FAILED and mandatory:
        return replace(step, issues=(Issue(issue_code, Severity.BLOCKING, reason),))
    if step.status is Status.WAITING:
        return replace(step, issues=(Issue(issue_code, Severity.DECISION, reason),))
    return step


def _verdict_step(
    code: str,
    label: str,
    check: Mapping[str, Any],
    detail_ref: str,
    ok: str,
    not_applicable: str = "",
) -> Step:
    outcome = VERDICT_OUTCOME.get(check["status"], CheckOutcome.UNKNOWN)
    if outcome is CheckOutcome.PASSED:
        message = ok
    elif outcome is CheckOutcome.NOT_APPLICABLE:
        message = not_applicable or ok
    elif outcome is CheckOutcome.NOT_RUN:
        message = say("STEP_NOT_RUN", "Not run for this SAP data source.")
    else:
        message = _problem(check, outcome is CheckOutcome.FAILED)
    return _step(
        code=code,
        label=label,
        outcome=outcome,
        status_map=CHECK_STATUS,
        reason=message,
        detail_ref=detail_ref,
        detail=check.get("details"),
    )


def _not_reached(code: str, label: str, detail_ref: str) -> Step:
    return _step(
        code=code,
        label=label,
        outcome=ReachedOutcome.NOT_REACHED,
        status_map=REACHED_STATUS,
        reason=say("STEP_NOT_REACHED", "Not reached yet."),
        detail_ref=detail_ref,
    )


def _reason_for(status: Status, steps: tuple[Step, ...]) -> str:
    if status is Status.SUCCESS:
        return say("VERIFIER_DONE", "PO and service checks passed.")
    if status is Status.WAITING:
        waiting = [s for s in steps if s.status is Status.WAITING]
        return say(
            "VERIFIER_WAITING",
            "Waiting for: {items}.",
            items="; ".join(f"{s.label}: {s.reason}" for s in waiting),
        )
    if status is Status.FAILED:
        failed = [s for s in steps if s.status is Status.FAILED and s.mandatory]
        return say(
            "VERIFIER_BLOCKED",
            "PO checks need review: {problems}.",
            problems="; ".join(f"{s.label}: {s.reason}" for s in failed)[
                :MAX_REASON_CHARS
            ],
        )
    return say("VERIFIER_SKIPPED", "No PO checks ran.")


def _legacy(
    result: str,
    reasons: list[str],
    missing: list[str],
    po_number: str,
    evidence: list[dict[str, Any]],
    checks: Mapping[str, Mapping[str, Any]],
    po_found: bool | None,
) -> dict[str, Any]:
    """The keys the orchestrator, API and review screen read today. Remove once they move to steps."""
    return {
        "agent": AGENT,
        "result": result,
        "match_status": result,
        "decision_class": "DETERMINISTIC",
        "reason_codes": reasons,
        "missing_evidence": missing,
        "evidence": evidence,
        "po_number": po_number,
        "po_found": po_found,
        "success": result == PASS,
        "checks": dict(checks),
    }


class SAPReadOnlyPort(Protocol):
    """Read-only boundary. Implementations must never write to SAP.

    Used by VERIFIER:
      get_purchase_order_context(po_number, supplier_id) -> dict | None
      find_supplier_invoices(invoicing_party, reference) -> list[dict]   (duplicate check, disabled)
      find_purchase_orders(supplier_id, company_code) -> list[dict]      (candidate search)
      get_po_history(po_number) -> dict                                  (EKBE summary, optional)
    """

    def get_purchase_order_context(
        self, po_number: str, supplier_id: str | None = None
    ) -> dict[str, Any] | None: ...


class VerifierMatchingAgent:
    name = AGENT

    def __init__(
        self,
        sap_reader: SAPReadOnlyPort | None = None,
        *,
        non_po_policy: NonPoPolicy | None = None,
    ):
        self.sap_reader = sap_reader
        self.non_po_policy = non_po_policy

    @property
    def tolerance(self) -> Decimal:
        config = getattr(self.sap_reader, "config", None)
        return _decimal(getattr(config, "amount_tolerance", None)) or DEFAULT_TOLERANCE

    # ------------------------------------------------------------------ entry point
    def run(
        self, invoice: dict[str, Any], sap_observation: dict[str, Any] | None = None
    ) -> AgentResult:
        started = time.perf_counter()
        po_number = _text(invoice.get("po_number"))
        # No PO on the invoice but the document re-check found one: validate that reference in SAP.
        # It is not assigned as the invoice's PO; the lookup result is what the reviewer sees.
        if not po_number:
            evidence = [e for e in (invoice.get("po_evidence") or []) if e.get("value")]
            if evidence:
                po_number = _text(evidence[0]["value"])

        if not po_number:
            reason = ["PO_NUMBER_MISSING"]
            steps = (
                _step(
                    code="PO_LOOKUP",
                    label="PO lookup",
                    outcome=LookupOutcome.NO_PO_NUMBER,
                    status_map=LOOKUP_STATUS,
                    reason=say(
                        "VERIFIER_NO_PO",
                        "The invoice has no PO number; discovery follows.",
                    ),
                    detail_ref="po_lookup",
                ),
                _step(
                    code="PO_REQUEST",
                    label="PO request",
                    outcome=RequestOutcome.NOT_REACHED,
                    status_map=REQUEST_STATUS,
                    reason=say("VERIFIER_NO_PO_REQUEST", "Handled by PO discovery."),
                    detail_ref="po_request",
                ),
                _not_reached("PO_HEADER", "PO details", "po_details"),
                _not_reached("LINE_MATCHING", "G/L & matching", "line_matching"),
                _not_reached("SES_LOOKUP", "SES lookup", "ses_lookup"),
                _not_reached("SES_REQUEST", "SES request", "ses_request"),
                *self._discovery(invoice),
            )
            unknown = {
                n: _result(UNKNOWN, reason, ["po_number"])
                for n in ("po", "lines", "ses")
            }
            return self._finish(
                steps,
                started,
                legacy=_legacy(UNKNOWN, reason, ["po_number"], "", [], unknown, None),
            )

        observation, failure = sap_observation, None
        asked_reader = observation is None and self.sap_reader is not None
        if observation is None and self.sap_reader is not None:
            try:
                observation = self.sap_reader.get_purchase_order_context(
                    po_number, invoice.get("supplier_id")
                )
            except (
                Exception
            ) as exc:  # noqa: BLE001 - any SAP read failure degrades to UNKNOWN
                failure = _sap_failure(exc)

        if failure is not None:
            return self._unavailable(po_number, failure, started)

        if not observation and asked_reader:
            # SAP answered and has no such PO: a finding, not missing evidence.
            return self._not_found(invoice, po_number, started)

        if not observation:
            return self._unavailable(
                po_number,
                _result(
                    UNKNOWN,
                    ["SAP_PO_CONTEXT_UNAVAILABLE"],
                    ["read_only_sap_po_context"],
                ),
                started,
            )

        return self._found(invoice, po_number, observation, started)

    # ------------------------------------------------------------------ outcomes
    def _found(
        self,
        invoice: dict[str, Any],
        po_number: str,
        observation: dict[str, Any],
        started: float,
    ) -> AgentResult:
        checks = {
            "po": self._check_header(invoice, observation),
            "lines": self._check_lines(invoice, observation),
            "ses": self._check_ses(invoice, observation),
        }
        counted = [
            c["status"]
            for c in checks.values()
            if c["status"] not in {NOT_RUN, NOT_APPLICABLE}
        ]
        result = FAIL if FAIL in counted else UNKNOWN if UNKNOWN in counted else PASS

        reasons = list(checks["po"]["reason_codes"])
        for name in ("lines", "ses"):
            reasons += [r for r in checks[name]["reason_codes"] if r not in reasons]
        missing: list[str] = []
        for check in checks.values():
            missing += [m for m in check["missing_evidence"] if m not in missing]
        evidence = [
            {
                "source": observation.get("source", "SAP_READ_ONLY_OBSERVATION"),
                "po_number": po_number,
                "fetched_at": observation.get("fetched_at"),
                "snapshot_hash": observation.get("snapshot_hash"),
            }
        ]

        compared = len(checks["lines"]["details"].get("lines", []))
        header_ok = say(
            "STEP_PO_HEADER_OK", "Supplier, currency and amount agree with the PO."
        )
        steps = (
            _step(
                code="PO_LOOKUP",
                label="PO lookup",
                outcome=LookupOutcome.FOUND,
                status_map=LOOKUP_STATUS,
                reason=say(
                    "STEP_PO_FOUND", "PO {po_number} found in SAP.", po_number=po_number
                ),
                detail_ref="po_lookup",
            ),
            _step(
                code="PO_REQUEST",
                label="PO request",
                outcome=RequestOutcome.NOT_NEEDED,
                status_map=REQUEST_STATUS,
                reason=say(
                    "STEP_PO_REQUEST_NOT_NEEDED",
                    "No request to the Operations department is needed.",
                ),
                detail_ref="po_request",
            ),
            _verdict_step(
                "PO_HEADER", "PO details", checks["po"], "po_details", header_ok
            ),
            _verdict_step(
                "LINE_MATCHING",
                "G/L & matching",
                checks["lines"],
                "line_matching",
                say(
                    "STEP_LINES_OK",
                    "{matched} of {total} invoice lines matched PO service lines.",
                    matched=compared,
                    total=compared,
                ),
            ),
            _verdict_step(
                "SES_LOOKUP",
                "SES lookup",
                checks["ses"],
                "ses_lookup",
                say("STEP_SES_ACCEPTED", "Service entry sheet is accepted."),
                say(
                    "STEP_SES_NOT_REQUIRED",
                    "No service entry sheet is required for this PO.",
                ),
            ),
            self._ses_request_step(checks["ses"]),
        )
        return self._finish(
            steps,
            started,
            legacy=_legacy(result, reasons, missing, po_number, evidence, checks, True),
        )

    def _not_found(
        self, invoice: dict[str, Any], po_number: str, started: float
    ) -> AgentResult:
        reason = ["PO_NOT_FOUND_IN_SAP"]
        unknown = {n: _result(UNKNOWN, reason, []) for n in ("po", "lines", "ses")}
        steps = (
            _step(
                code="PO_LOOKUP",
                label="PO lookup",
                outcome=LookupOutcome.NOT_FOUND,
                status_map=LOOKUP_STATUS,
                reason=say(
                    "STEP_PO_NOT_FOUND",
                    "PO {po_number} was not found in SAP.",
                    po_number=po_number,
                ),
                detail_ref="po_lookup",
            ),
            _step(
                code="PO_REQUEST",
                label="PO request",
                outcome=RequestOutcome.NEEDED,
                status_map=REQUEST_STATUS,
                reason=say(
                    "STEP_PO_REQUEST_NEEDED",
                    "The PO is not in SAP: a request to the Operations department is needed.",
                ),
                detail_ref="po_request",
            ),
            _not_reached("PO_HEADER", "PO details", "po_details"),
            _not_reached("LINE_MATCHING", "G/L & matching", "line_matching"),
            _not_reached("SES_LOOKUP", "SES lookup", "ses_lookup"),
            _not_reached("SES_REQUEST", "SES request", "ses_request"),
            *self._discovery(invoice),
        )
        return self._finish(
            steps,
            started,
            legacy=_legacy(FAIL, reason, [], po_number, [], unknown, False),
        )

    def _unavailable(
        self, po_number: str, failure: dict[str, Any], started: float
    ) -> AgentResult:
        reason = list(failure["reason_codes"])
        missing = list(failure["missing_evidence"])
        checks = {n: failure for n in ("po", "lines", "ses")}
        incomplete = say(
            "STEP_PO_LOOKUP_INCOMPLETE",
            "PO lookup did not complete: {reason}.",
            reason=_why(failure),
        )
        not_checked = say(
            "STEP_PO_REQUEST_UNKNOWN", "Not checked: the PO lookup did not complete."
        )
        steps = (
            _step(
                code="PO_LOOKUP",
                label="PO lookup",
                outcome=LookupOutcome.UNAVAILABLE,
                status_map=LOOKUP_STATUS,
                reason=incomplete,
                detail_ref="po_lookup",
            ),
            _step(
                code="PO_REQUEST",
                label="PO request",
                outcome=RequestOutcome.UNKNOWN,
                status_map=REQUEST_STATUS,
                reason=not_checked,
                detail_ref="po_request",
            ),
            _verdict_step(
                "PO_HEADER", "PO details", failure, "po_details", not_checked
            ),
            _verdict_step(
                "LINE_MATCHING", "G/L & matching", failure, "line_matching", not_checked
            ),
            _verdict_step(
                "SES_LOOKUP", "SES lookup", failure, "ses_lookup", not_checked
            ),
            _step(
                code="SES_REQUEST",
                label="SES request",
                outcome=RequestOutcome.UNKNOWN,
                status_map=REQUEST_STATUS,
                reason=not_checked,
                detail_ref="ses_request",
            ),
        )
        return self._finish(
            steps,
            started,
            legacy=_legacy(UNKNOWN, reason, missing, po_number, [], checks, None),
        )

    # ------------------------------------------------------------------ shared steps
    def _ses_request_step(self, ses: Mapping[str, Any]) -> Step:
        verdict = ses["status"]
        if verdict in {PASS, NOT_APPLICABLE}:
            return _step(
                code="SES_REQUEST",
                label="SES request",
                outcome=RequestOutcome.NOT_NEEDED,
                status_map=REQUEST_STATUS,
                reason=say("STEP_SES_REQUEST_NOT_NEEDED", "No request is needed."),
                detail_ref="ses_request",
            )
        if verdict == FAIL:
            return _step(
                code="SES_REQUEST",
                label="SES request",
                outcome=RequestOutcome.NEEDED,
                status_map=REQUEST_STATUS,
                reason=say(
                    "STEP_SES_REQUEST_NEEDED",
                    "A request for an accepted service entry sheet is needed.",
                ),
                detail_ref="ses_request",
            )
        return _step(
            code="SES_REQUEST",
            label="SES request",
            outcome=RequestOutcome.UNKNOWN,
            status_map=REQUEST_STATUS,
            reason=_problem(ses, False),
            detail_ref="ses_request",
        )

    def _discovery(self, invoice: dict[str, Any]) -> tuple[Step, ...]:
        """PO discovery when there is no usable PO: candidate search and non-PO eligibility.

        The document re-check (LENS) runs in SCANNER, so only the SAP-side steps are returned.
        """
        steps = discover_po(
            invoice,
            evidence=(),
            candidates=self._candidates(invoice),
            policy=self.non_po_policy,
        )
        return steps[1:]

    def _candidates(self, invoice: dict[str, Any]) -> list[dict[str, Any]] | None:
        finder = getattr(self.sap_reader, "find_purchase_orders", None)
        if not callable(finder):
            return None

        supplier_id = _text(invoice.get("supplier_id"))
        company_code = _text(invoice.get("company_code"))

        if not supplier_id or not company_code:
            return []

        try:
            candidates = finder(
                supplier_id,
                company_code,
                currency=_text(invoice.get("currency")),
                invoice_amount=invoice.get("total_amount"),
                invoice_date=invoice.get("invoice_date"),
                invoice_lines=invoice.get("line_items") or invoice.get("lines") or [],
            )
            return list(candidates or [])

        except Exception:
            logger.exception("PO candidate search failed")
            return None

    def _finish(
        self,
        steps: tuple[Step, ...],
        started: float,
        *,
        legacy: dict[str, Any],
    ) -> AgentResult:
        status = derive_status(steps)
        return build_result(
            agent=AGENT,
            steps=steps,
            reason=_reason_for(status, steps),
            data=legacy,
            duration_ms=int((time.perf_counter() - started) * 1000),
        )

    # ------------------------------------------------------------------ PO header
    def _check_header(
        self, invoice: dict[str, Any], observation: dict[str, Any]
    ) -> dict[str, Any]:
        reasons: list[str] = []
        missing: list[str] = []
        skip_company_code = bool(
            getattr(
                getattr(self.sap_reader, "config", None), "skip_company_code", False
            )
        )
        skipped: list[str] = []

        def compare(field: str, code: str, normalize, optional: bool = False) -> None:
            ours, theirs = normalize(invoice.get(field)), normalize(
                observation.get(field)
            )
            if not ours or not theirs:
                if optional:
                    skipped.append(field)
                else:
                    missing.append(field)
            elif ours != theirs:
                reasons.append(code)

        compare("supplier_id", "SUPPLIER_MISMATCH", lambda v: _text(v).casefold())
        compare(
            "company_code",
            "COMPANY_CODE_MISMATCH",
            lambda v: _text(v).casefold(),
            optional=skip_company_code,
        )
        compare("currency", "CURRENCY_MISMATCH", lambda v: _text(v).upper())

        invoice_amount = _decimal(invoice.get("total_amount"))
        po_amount = _decimal(
            observation.get("available_amount", observation.get("total_amount"))
        )
        if invoice_amount is None or po_amount is None:
            missing.append("comparable_amount")
        elif invoice_amount > po_amount + self.tolerance:
            reasons.append("INVOICE_EXCEEDS_PO_AVAILABLE_AMOUNT")

        if not observation.get("fetched_at"):
            missing.append("fetched_at")
        status = FAIL if reasons else UNKNOWN if missing else PASS
        return _result(
            status, reasons, missing, **({"skipped_checks": skipped} if skipped else {})
        )

    # ------------------------------------------------------------------ line level
    def _check_lines(
        self, invoice: dict[str, Any], observation: dict[str, Any]
    ) -> dict[str, Any]:
        if "service_lines" not in observation:
            return _result(NOT_RUN)
        po_lines = [
            line for line in observation["service_lines"] if not line.get("is_deleted")
        ]
        if not po_lines:
            return _result(UNKNOWN, ["PO_HAS_NO_SERVICE_LINES"], ["po_service_lines"])
        invoice_lines = [
            line for line in (invoice.get("line_items") or []) if isinstance(line, dict)
        ]
        if not invoice_lines:
            return _result(UNKNOWN, ["INVOICE_LINES_MISSING"], ["invoice_line_items"])

        used: set[int] = set()
        rows: list[dict[str, Any]] = []
        reasons: list[str] = []
        unknown = False
        for position, line in enumerate(invoice_lines, start=1):
            amount = _decimal(line.get("total_amount"))
            row: dict[str, Any] = {
                "invoice_line": position,
                "description": _text(line.get("description")),
                "amount": None if amount is None else str(amount),
            }
            if amount is None:
                row.update(result=UNKNOWN, reason="LINE_AMOUNT_MISSING")
                unknown = True
                rows.append(row)
                continue
            index, how = self._find_po_line(line, amount, po_lines, used)
            if index is None:
                row.update(result=FAIL, reason="LINE_NOT_ON_PO")
                reasons.append("LINE_NOT_ON_PO")
            else:
                used.add(index)
                po_line = po_lines[index]
                po_value = _decimal(po_line.get("net_value"))
                row.update(
                    po_item=po_line.get("po_item"),
                    service_line=po_line.get("service_line"),
                    po_amount=po_line.get("net_value"),
                    matched_by=how,
                )
                if po_value is not None and amount > po_value + self.tolerance:
                    row.update(result=FAIL, reason="LINE_EXCEEDS_PO_LINE")
                    reasons.append("LINE_EXCEEDS_PO_LINE")
                else:
                    row["result"] = PASS
            rows.append(row)
        status = FAIL if reasons else UNKNOWN if unknown else PASS
        codes = list(
            dict.fromkeys(reasons + (["LINE_AMOUNT_MISSING"] if unknown else []))
        )
        return _result(
            status, codes, ["invoice_line_amount"] if unknown else [], lines=rows
        )

    def _find_po_line(
        self,
        line: dict[str, Any],
        amount: Decimal,
        po_lines: list[dict[str, Any]],
        used: set[int],
    ) -> tuple[int | None, str]:
        free = [i for i in range(len(po_lines)) if i not in used]
        by_amount = [
            i
            for i in free
            if (v := _decimal(po_lines[i].get("net_value"))) is not None
            and abs(v - amount) <= self.tolerance
        ]
        wanted = _text(line.get("item_number"))
        if by_amount:
            preferred = [
                i
                for i in by_amount
                if wanted
                and wanted
                in (po_lines[i].get("po_item"), po_lines[i].get("service_line"))
            ]
            return (preferred or by_amount)[0], "amount"
        description = _text(line.get("description")).casefold()
        if description:
            for i in free:
                text = _text(po_lines[i].get("text")).casefold()
                number = _text(po_lines[i].get("service_number")).casefold()
                if (text and (text in description or description in text)) or (
                    number and number in description
                ):
                    return i, "description"
        return None, ""

    # ------------------------------------------------------------------ service entry sheet
    def _check_ses(
        self, invoice: dict[str, Any], observation: dict[str, Any]
    ) -> dict[str, Any]:
        if "service_entry_sheets" not in observation:
            return _result(NOT_RUN)
        sheets = [
            s for s in observation["service_entry_sheets"] if not s.get("is_deleted")
        ]
        service_po = any(
            not line.get("is_deleted") for line in observation.get("service_lines", [])
        )
        reference = _text(invoice.get("service_entry_sheet")) or next(
            (
                _text(line.get("service_entry_sheet"))
                for line in (invoice.get("line_items") or [])
                if isinstance(line, dict) and _text(line.get("service_entry_sheet"))
            ),
            "",
        )
        summary = [
            {
                "number": s.get("number"),
                "approval_status": s.get("approval_status"),
                "is_accepted": s.get("is_accepted"),
            }
            for s in sheets
        ]
        if not sheets:
            if service_po or reference:
                return _result(
                    FAIL,
                    ["NO_SERVICE_ENTRY_SHEET"],
                    sheets=summary,
                    referenced=reference,
                )
            return _result(NOT_APPLICABLE, sheets=summary)
        if reference:
            match = next(
                (
                    s
                    for s in sheets
                    if s.get("number", "").lstrip("0") == reference.lstrip("0")
                ),
                None,
            )
            if match is None:
                return _result(
                    FAIL, ["SES_NOT_FOUND"], sheets=summary, referenced=reference
                )
            if not match.get("is_accepted"):
                return _result(
                    FAIL, ["SES_NOT_ACCEPTED"], sheets=summary, referenced=reference
                )
            return _result(PASS, sheets=summary, referenced=reference)
        if not any(s.get("is_accepted") for s in sheets):
            return _result(FAIL, ["SES_NOT_ACCEPTED"], sheets=summary)
        return _result(PASS, sheets=summary)

    # ------------------------------------------------------------------ duplicate invoice
    # DISABLED for now: not called from run(). Re-enable with a DUPLICATE_CHECK step.
    def _check_duplicate(
        self, invoice: dict[str, Any], observation: dict[str, Any]
    ) -> dict[str, Any]:
        finder = getattr(self.sap_reader, "find_supplier_invoices", None)
        if finder is None:
            return _result(NOT_RUN)
        party = _text(invoice.get("supplier_id")) or _text(invoice.get("vendor_number"))
        reference = _text(invoice.get("invoice_number"))
        missing = (["supplier_id"] if not party else []) + (
            ["invoice_number"] if not reference else []
        )
        if missing:
            return _result(
                UNKNOWN,
                [f"{m.upper()}_MISSING_FOR_DUPLICATE_CHECK" for m in missing],
                missing,
            )
        try:
            found = finder(party, reference)
        except Exception as exc:  # noqa: BLE001
            return _sap_failure(exc)
        company = _text(invoice.get("company_code")).casefold()
        found = [
            row
            for row in found
            if not (
                company
                and _text(row.get("company_code"))
                and _text(row.get("company_code")).casefold() != company
            )
        ]
        if found:
            return _result(
                FAIL,
                ["DUPLICATE_INVOICE"],
                existing=found,
                supplier_id=party,
                reference=reference,
            )
        return _result(PASS, existing=[], supplier_id=party, reference=reference)
