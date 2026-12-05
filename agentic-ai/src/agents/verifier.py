"""VERIFIER (VECTOR): checks the invoice against SAP evidence, read-only.

Steps, in screen order:
  PO_LOOKUP        the PO exists in SAP
  PO_REQUEST       a request to Operations is needed when the PO is not in SAP
  PO_HEADER        supplier, company code, currency and amount agree with the PO
  LINE_MATCHING    invoice lines match PO service lines
  GRN_LOOKUP       goods lines: the quantity billed is covered by goods receipts
  SES_LOOKUP       the referenced service entry sheet exists and is accepted
  SES_REQUEST      a request for a service entry sheet is needed
  CANDIDATE_SEARCH (PRISM) no PO on the invoice, or PO not in SAP: search SAP for candidate POs
  NON_PO_ELIGIBILITY (rules) no candidate: apply the approved non-PO policy

The duplicate invoice check is disabled for now. In the AP Console flow this agent runs only
after the first approval (see AP Core).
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
from .po_discovery import discover_po, identify_supplier
from .source_check import _same_name  # one name rule for VERIFIER and SOURCE_CHECK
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
    DELETED = "DELETED"  # EKKO LOEKZ set: the PO cannot be invoiced


LOOKUP_STATUS: dict[StrEnum, Status] = {
    LookupOutcome.FOUND: Status.SUCCESS,
    LookupOutcome.NOT_FOUND: Status.FAILED,
    LookupOutcome.NO_PO_NUMBER: Status.SKIPPED,
    LookupOutcome.UNAVAILABLE: Status.FAILED,
    LookupOutcome.DELETED: Status.FAILED,
}


class SupplierOutcome(StrEnum):
    """PO supplier (EKKO LIFNR -> LFA1) against the invoice. Worst finding wins, in this order."""

    BLOCKED = "BLOCKED"  # LFA1 LOEVM set
    NOT_IN_MASTER = "NOT_IN_MASTER"  # LIFNR not in LFA1
    MISMATCH = "MISMATCH"  # NAME1 or STCD1/STCD2 differs from the invoice: red
    REVIEW = "REVIEW"  # SPERR or SPERM set
    PASSED = "PASSED"
    NOT_CHECKED = "NOT_CHECKED"  # nothing to compare, or the SAP source has no supplier master


SUPPLIER_STATUS: dict[StrEnum, Status] = {
    SupplierOutcome.BLOCKED: Status.FAILED,
    SupplierOutcome.NOT_IN_MASTER: Status.FAILED,
    SupplierOutcome.MISMATCH: Status.FAILED,
    SupplierOutcome.REVIEW: Status.WAITING,
    SupplierOutcome.PASSED: Status.SUCCESS,
    SupplierOutcome.NOT_CHECKED: Status.SKIPPED,
}
SUPPLIER_LEGACY: dict[SupplierOutcome, str] = {
    SupplierOutcome.BLOCKED: FAIL,
    SupplierOutcome.NOT_IN_MASTER: FAIL,
    SupplierOutcome.MISMATCH: FAIL,
    SupplierOutcome.REVIEW: UNKNOWN,
    SupplierOutcome.PASSED: PASS,
    SupplierOutcome.NOT_CHECKED: NOT_RUN,
}


class HistoryOutcome(StrEnum):
    """Scenario 2: the invoice number in EKBE (BELNR or Reference)."""

    ONE = "ONE"  # a person must confirm the PO
    MULTIPLE = "MULTIPLE"
    NONE = "NONE"
    NOT_CHECKED = "NOT_CHECKED"
    UNAVAILABLE = "UNAVAILABLE"


HISTORY_STATUS: dict[StrEnum, Status] = {
    HistoryOutcome.ONE: Status.WAITING,
    HistoryOutcome.MULTIPLE: Status.WAITING,
    HistoryOutcome.NONE: Status.SKIPPED,
    HistoryOutcome.NOT_CHECKED: Status.SKIPPED,
    HistoryOutcome.UNAVAILABLE: Status.FAILED,
}


class IdentifyOutcome(StrEnum):
    """Scenario 3: the supplier of an invoice without a PO."""

    IDENTIFIED = "IDENTIFIED"
    NOT_FOUND = "NOT_FOUND"
    NOT_CHECKED = "NOT_CHECKED"
    UNAVAILABLE = "UNAVAILABLE"


IDENTIFY_STATUS: dict[StrEnum, Status] = {
    IdentifyOutcome.IDENTIFIED: Status.SUCCESS,
    IdentifyOutcome.NOT_FOUND: Status.FAILED,
    IdentifyOutcome.NOT_CHECKED: Status.SKIPPED,
    IdentifyOutcome.UNAVAILABLE: Status.FAILED,
}

IDENTIFIED_BY = {
    "NUMBER_AND_NAME": "supplier number and name",
    "NUMBER_ONLY": "supplier number (no name on the invoice)",
    "TAX_ID": "tax ID",
    "BANK": "bank account",
}


class ReleaseOutcome(StrEnum):
    """Has the PO itself been released? This is not the approval of the invoice."""

    RELEASED = "RELEASED"
    PARTIAL = "PARTIAL"
    NOT_RELEASED = "NOT_RELEASED"
    NO_STRATEGY = "NO_STRATEGY"  # no classic release strategy: never assumed approved
    CONFLICT = "CONFLICT"  # release fields and configuration disagree
    DELETED = "DELETED"
    NOT_CHECKED = "NOT_CHECKED"
    UNAVAILABLE = "UNAVAILABLE"


RELEASE_STATUS: dict[StrEnum, Status] = {
    ReleaseOutcome.RELEASED: Status.SUCCESS,
    ReleaseOutcome.PARTIAL: Status.WAITING,
    ReleaseOutcome.NOT_RELEASED: Status.WAITING,
    ReleaseOutcome.NO_STRATEGY: Status.WAITING,
    ReleaseOutcome.CONFLICT: Status.WAITING,
    ReleaseOutcome.DELETED: Status.FAILED,
    ReleaseOutcome.NOT_CHECKED: Status.SKIPPED,
    ReleaseOutcome.UNAVAILABLE: Status.FAILED,
}
RELEASE_LEGACY: dict[ReleaseOutcome, str] = {
    ReleaseOutcome.RELEASED: PASS,
    ReleaseOutcome.PARTIAL: FAIL,
    ReleaseOutcome.NOT_RELEASED: FAIL,
    ReleaseOutcome.NO_STRATEGY: UNKNOWN,
    ReleaseOutcome.CONFLICT: UNKNOWN,
    ReleaseOutcome.DELETED: FAIL,
    ReleaseOutcome.NOT_CHECKED: NOT_RUN,
    ReleaseOutcome.UNAVAILABLE: UNKNOWN,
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
    "PO_DELETED": "the PO is marked for deletion in SAP",
    "SUPPLIER_NOT_IN_MASTER": "the PO's supplier is not in the SAP supplier master",
    "SUPPLIER_DELETED": "the PO's supplier is marked for deletion in SAP",
    "SUPPLIER_NAME_MISMATCH": "the supplier name differs from SAP",
    "SUPPLIER_TAX_ID_MISMATCH": "the supplier tax ID differs from SAP",
    "SUPPLIER_POSTING_BLOCKED": "the supplier has a posting block in SAP",
    "SUPPLIER_PURCHASING_BLOCKED": "the supplier has a purchasing block in SAP",
    "COMPANY_CODE_MISMATCH": "the company code differs from the PO",
    "CURRENCY_MISMATCH": "the currency differs from the PO",
    "INVOICE_EXCEEDS_PO_AVAILABLE_AMOUNT": "the invoice amount is above the PO amount",
    "PO_HAS_NO_SERVICE_LINES": "the PO has no service lines",
    "INVOICE_LINES_MISSING": "the invoice has no line items",
    "LINE_AMOUNT_MISSING": "an invoice line has no amount",
    "LINE_NOT_ON_PO": "an invoice line matches no PO line",
    "LINE_EXCEEDS_PO_LINE": "an invoice line is above its PO line",
    "LINE_PRICE_ABOVE_PO": "the unit price is above the PO price",
    "NO_GOODS_RECEIPT": "no goods receipt is posted for the PO line",
    "INVOICE_QTY_EXCEEDS_RECEIVED": "the billed quantity is above the quantity received",
    "GRN_QUANTITY_MISSING": "the billed or received quantity is missing",
    "GOODS_ALREADY_INVOICED": "the quantity received has already been invoiced",
    "GRN_LINE_NOT_MATCHED": "an invoice line could not be matched to a PO goods line",
    "NO_SERVICE_ENTRY_SHEET": "no service entry sheet exists",
    "SES_NOT_FOUND": "the referenced service entry sheet does not exist",
    "SES_NOT_ACCEPTED": "the service entry sheet is not accepted",
    "SES_AMOUNT_EXCEEDED": "the invoice net amount is above the service entry sheet value",
    "SES_AMOUNT_MISSING": "the invoice or service entry sheet amount is missing",
    "SES_ALREADY_INVOICED": "earlier approved invoices have used the service entry sheet value",
    "PO_AMOUNT_ALREADY_INVOICED": "earlier approved invoices have used the PO amount",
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


def _suggested_po(
    history_step: Step,
    history: Mapping[str, Any] | None,
    supplier_check: Mapping[str, Any],
    steps: tuple[Step, ...],
) -> dict[str, str] | None:
    """The one PO discovery points to in SAP, or None when there is not exactly one usable PO."""

    def outcome(step: Step) -> str:
        return str(getattr(step.outcome, "value", step.outcome))

    if history is not None:
        if history.get("po_deleted") or supplier_check.get("status") == FAIL:
            return None
        return {"po_number": history["po_number"], "found_by": "PO_HISTORY"}
    if outcome(history_step) == "MULTIPLE":
        return None
    for step in steps:
        if step.code == "CANDIDATE_SEARCH" and outcome(step) == "ONE":
            po_number = _text(step.detail["candidates"][0].get("purchasing_document"))
            if po_number:
                return {"po_number": po_number, "found_by": "SUPPLIER_SEARCH"}
    return None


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


def _match_po_item(
    line: Mapping[str, Any], po_lines: list[dict[str, Any]], only_line: bool
) -> dict[str, Any] | None:
    """The PO item of an invoice line: by item number, then description, else the only item
    when the invoice also has just one line."""
    wanted = _text(line.get("item_number")).lstrip("0")
    match = next((p for p in po_lines if wanted and p["item"] == wanted), None)
    description = _text(line.get("description")).casefold()
    if match is None and description:
        match = next(
            (
                p
                for p in po_lines
                if (text := _text(p.get("text")).casefold())
                and (text in description or description in text)
            ),
            None,
        )
    if match is None and only_line and len(po_lines) == 1:
        match = po_lines[0]
    return match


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
            return self._no_po(invoice, started)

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
        po_deleted = bool(observation.get("po_deleted"))
        supplier_outcome, supplier_reason, supplier_check = self._check_po_supplier(
            invoice, observation
        )
        logger.info(
            "VERIFIER | stage=PO_SUPPLIER | po=%s | po_deleted=%s | outcome=%s | reasons=%s",
            po_number,
            po_deleted,
            supplier_outcome.value,
            supplier_check["reason_codes"],
        )
        release_step, release_check = self._po_release(po_number)
        checks = {
            "po": self._check_header(invoice, observation),
            "supplier": supplier_check,
            "lines": self._check_lines(invoice, observation),
            "grn": self._check_grn(invoice, observation),
            "ses": self._check_ses(invoice, observation),
        }
        self._deduct_billed(invoice, observation, checks)
        if po_deleted:
            checks["po"]["status"] = FAIL
            checks["po"]["reason_codes"].insert(0, "PO_DELETED")
        counted = [
            c["status"]
            for c in checks.values()
            if c["status"] not in {NOT_RUN, NOT_APPLICABLE}
        ]
        result = FAIL if FAIL in counted else UNKNOWN if UNKNOWN in counted else PASS

        reasons = list(checks["po"]["reason_codes"])
        for name in ("supplier", "lines", "grn", "ses"):
            reasons += [r for r in checks[name]["reason_codes"] if r not in reasons]
        missing: list[str] = []
        for check in checks.values():
            missing += [m for m in check["missing_evidence"] if m not in missing]
        # Added after the result: PO release is reported on its own, not as a PO data mismatch.
        checks["release"] = release_check
        reasons += [r for r in release_check["reason_codes"] if r not in reasons]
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
                outcome=LookupOutcome.DELETED if po_deleted else LookupOutcome.FOUND,
                status_map=LOOKUP_STATUS,
                reason=(
                    say(
                        "STEP_PO_DELETED",
                        "PO {po_number} is marked for deletion in SAP; it cannot be invoiced.",
                        po_number=po_number,
                    )
                    if po_deleted
                    else say(
                        "STEP_PO_FOUND",
                        "PO {po_number} found in SAP.",
                        po_number=po_number,
                    )
                ),
                detail_ref="po_lookup",
                detail={
                    "deletion_indicator": observation.get("po_deletion_indicator", "")
                },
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
            _step(
                code="PO_SUPPLIER",
                label="PO supplier",
                outcome=supplier_outcome,
                status_map=SUPPLIER_STATUS,
                reason=supplier_reason,
                detail_ref="po_supplier",
                detail=supplier_check["details"],
            ),
            _verdict_step(
                "PO_HEADER", "PO details", checks["po"], "po_details", header_ok
            ),
            release_step,
            _verdict_step(
                "LINE_MATCHING",
                "G/L & matching",
                checks["lines"],
                "line_matching",
                say(
                    "STEP_LINES_OK",
                    "{matched} of {total} invoice lines matched PO lines.",
                    matched=compared,
                    total=compared,
                ),
            ),
            _verdict_step(
                "GRN_LOOKUP",
                "Goods receipt",
                checks["grn"],
                "grn_lookup",
                say("STEP_GRN_OK", "Goods receipts cover the quantity billed."),
                say(
                    "STEP_GRN_NOT_REQUIRED",
                    "No goods receipt is required for this PO.",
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

    # ------------------------------------------------------------------ no PO on the invoice
    def _no_po(self, invoice: dict[str, Any], started: float) -> AgentResult:
        """Scenario 2 (invoice number -> EKBE -> PO), then Scenario 3 (identify the supplier).

        When exactly one usable PO is found in SAP, it is used as the invoice's PO: the PO,
        release, line and SES checks run on it and decide the result. Otherwise no PO is assigned.
        """
        history_step, history = self._po_from_history(invoice)
        if history is not None:
            po_number = history["po_number"]
            supplier_id = _text(history.get("po_supplier_id"))
            identify_step = self._identify_step(
                IdentifyOutcome.NOT_CHECKED,
                say(
                    "STEP_SUPPLIER_FROM_PO",
                    "Not needed: the supplier is read from PO {po_number}.",
                    po_number=po_number,
                ),
            )
            observation: dict[str, Any] | None = history
        else:
            identify_step, supplier_id, observation = self._identify(invoice)

        if observation is not None:
            # Scenario 1 step 2: LFA1 deletion, blocks, name and tax ID against the invoice.
            outcome, reason, supplier_check = self._check_po_supplier(invoice, observation)
        else:
            outcome = SupplierOutcome.NOT_CHECKED
            reason = say(
                "STEP_SUPPLIER_NOT_COMPARED", "Not checked: no SAP supplier to compare."
            )
            supplier_check = _result(SUPPLIER_LEGACY[outcome])
        logger.info(
            "VERIFIER | stage=PO_SUPPLIER | supplier_id=%s | outcome=%s | reasons=%s",
            supplier_id,
            outcome.value,
            supplier_check["reason_codes"],
        )

        # Search POs with the supplier found in SAP, not the number printed on the invoice.
        searchable = invoice
        if supplier_id is not None:
            searchable = {**invoice, "supplier_id": supplier_id}
        only_po = history["po_number"] if history is not None else ""

        steps = (
            _step(
                code="PO_LOOKUP",
                label="PO lookup",
                outcome=LookupOutcome.NO_PO_NUMBER,
                status_map=LOOKUP_STATUS,
                reason=say(
                    "VERIFIER_NO_PO", "The invoice has no PO number; discovery follows."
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
            history_step,
            identify_step,
            _step(
                code="PO_SUPPLIER",
                label="PO supplier",
                outcome=outcome,
                status_map=SUPPLIER_STATUS,
                reason=reason,
                detail_ref="po_supplier",
                detail=supplier_check["details"],
            ),
            _not_reached("PO_HEADER", "PO details", "po_details"),
            _not_reached("LINE_MATCHING", "G/L & matching", "line_matching"),
            _not_reached("GRN_LOOKUP", "Goods receipt", "grn_lookup"),
            _not_reached("SES_LOOKUP", "SES lookup", "ses_lookup"),
            _not_reached("SES_REQUEST", "SES request", "ses_request"),
            *self._discovery(searchable, only_po=only_po),
        )
        missing = ["po_number"]
        unknown = {
            n: _result(UNKNOWN, ["PO_NUMBER_MISSING"], missing)
            for n in ("po", "lines", "grn", "ses")
        }
        reasons = ["PO_NUMBER_MISSING"] + supplier_check["reason_codes"]
        legacy = _legacy(
            UNKNOWN,
            reasons,
            missing,
            "",
            [],
            {**unknown, "supplier": supplier_check},
            None,
        )
        suggestion = _suggested_po(history_step, history, supplier_check, steps)
        if suggestion:
            legacy["suggested_po"] = suggestion
            steps, legacy = self._check_suggested_po(
                invoice, suggestion["po_number"], supplier_id, steps, legacy, started
            )
        return self._finish(steps, started, legacy=legacy)

    def _check_suggested_po(
        self,
        invoice: dict[str, Any],
        po_number: str,
        supplier_id: str | None,
        steps: tuple[Step, ...],
        legacy: dict[str, Any],
        started: float,
    ) -> tuple[tuple[Step, ...], dict[str, Any]]:
        """PO details, release, lines and SES on the PO found in SAP. SAP errors leave them not reached."""
        try:
            observation = self.sap_reader.get_purchase_order_context(po_number)
            if not observation:
                return steps, legacy
            # The invoice prints no company code, so the PO's is used, as for a printed PO.
            assumed = {
                **invoice,
                "po_number": po_number,
                "supplier_id": _text(invoice.get("supplier_id")) or supplier_id,
                "company_code": _text(invoice.get("company_code"))
                or observation.get("company_code"),
            }
            found = self._found(assumed, po_number, observation, started)
        except Exception:  # noqa: BLE001 - the flow continues
            logger.exception("VERIFIER | stage=SUGGESTED_PO | event=failed")
            return steps, legacy

        ran = {s.code: s for s in found.steps}
        used = say(
            "STEP_PO_FOUND_IN_SAP",
            "PO {po_number} found in SAP and used; it is not printed on the invoice.",
            po_number=po_number,
        )
        not_needed = say("STEP_PO_NOT_NEEDED_FOUND", "Not needed: the PO was found in SAP.")
        merged: list[Step] = []
        for step in steps:
            if step.code in {"PO_LOOKUP", "PO_REQUEST", "PO_HEADER", "GRN_LOOKUP", "SES_LOOKUP", "SES_REQUEST"}:
                if step.code == "PO_LOOKUP":
                    step = replace(ran["PO_LOOKUP"], reason=used)
                else:
                    step = ran[step.code]
            elif step.code == "LINE_MATCHING":
                merged.append(ran["PO_RELEASE"])
                step = ran[step.code]
            elif step.code in {"PO_HISTORY", "CANDIDATE_SEARCH"} and step.status is Status.WAITING:
                # The one PO this search found is the one in use: nothing is left to confirm.
                step = replace(step, status=Status.SUCCESS, reason=used, issues=())
            elif step.code == "NON_PO_ELIGIBILITY":
                step = replace(step, reason=not_needed)
            merged.append(step)

        logger.info(
            "VERIFIER | stage=SAP_PO | po=%s | result=%s | lines=%s | ses=%s | release=%s",
            po_number,
            found.data["result"],
            found.data["checks"]["lines"]["status"],
            found.data["checks"]["ses"]["status"],
            found.data["checks"]["release"]["status"],
        )
        return tuple(merged), {**found.data, "suggested_po": legacy["suggested_po"]}

    def _po_from_history(
        self, invoice: dict[str, Any]
    ) -> tuple[Step, dict[str, Any] | None]:
        """The PO step and, when exactly one PO matches, that PO's SAP context."""
        number = _text(invoice.get("invoice_number"))
        finder = getattr(self.sap_reader, "find_pos_by_history_document", None)
        observation = None
        detail: dict[str, Any] = {"invoice_number": number}
        if not callable(finder):
            outcome = HistoryOutcome.NOT_CHECKED
            reason = say(
                "STEP_HISTORY_NO_SOURCE",
                "Not checked: this SAP data source does not provide PO history search.",
            )
        elif not number:
            outcome = HistoryOutcome.NOT_CHECKED
            reason = say(
                "STEP_HISTORY_NO_NUMBER", "Not checked: the invoice has no invoice number."
            )
        else:
            try:
                pos = finder(number)
                detail["purchase_orders"] = pos
                if len(pos) == 1:
                    observation = self.sap_reader.get_purchase_order_context(pos[0])
                if observation is not None:
                    outcome = HistoryOutcome.ONE
                    reason = say(
                        "STEP_HISTORY_ONE",
                        "PO history has invoice number {number} on PO {po_number}; a person must confirm it.",
                        number=number,
                        po_number=observation["po_number"],
                    )
                    if observation.get("po_deleted"):
                        reason += " " + say(
                            "STEP_HISTORY_DELETED", "This PO is marked for deletion in SAP."
                        )
                elif len(pos) > 1:
                    outcome = HistoryOutcome.MULTIPLE
                    reason = say(
                        "STEP_HISTORY_MULTIPLE",
                        "PO history has invoice number {number} on several POs: {pos}.",
                        number=number,
                        pos=", ".join(pos),
                    )
                else:
                    outcome = HistoryOutcome.NONE
                    reason = say(
                        "STEP_HISTORY_NONE",
                        "No PO history entry has invoice number {number}.",
                        number=number,
                    )
            except Exception as exc:  # noqa: BLE001 - the flow continues
                logger.exception("VERIFIER | stage=PO_HISTORY | event=failed")
                observation = None
                outcome = HistoryOutcome.UNAVAILABLE
                reason = say(
                    "STEP_HISTORY_FAILED",
                    "PO history search did not complete: {reason}.",
                    reason=_why(_sap_failure(exc)),
                )
        logger.info(
            "VERIFIER | stage=PO_HISTORY | invoice_number=%s | outcome=%s | pos=%s",
            number,
            outcome.value,
            detail.get("purchase_orders", []),
        )
        step = _step(
            code="PO_HISTORY",
            label="PO history",
            outcome=outcome,
            status_map=HISTORY_STATUS,
            reason=reason,
            detail_ref="po_history",
            detail=detail,
        )
        return step, observation

    def _identify_step(
        self,
        outcome: IdentifyOutcome,
        reason: str,
        detail: Mapping[str, Any] | None = None,
    ) -> Step:
        return _step(
            code="SUPPLIER_ID",
            label="Supplier identification",
            outcome=outcome,
            status_map=IDENTIFY_STATUS,
            reason=reason,
            detail_ref="supplier_id",
            detail=detail,
        )

    def _identify(
        self, invoice: dict[str, Any]
    ) -> tuple[Step, str | None, dict[str, Any] | None]:
        """(step, supplier ID, supplier observation). ID None: this source cannot identify."""
        if not callable(getattr(self.sap_reader, "find_vendors_by_bank", None)):
            step = self._identify_step(
                IdentifyOutcome.NOT_CHECKED,
                say(
                    "STEP_SUPPLIER_ID_NO_SOURCE",
                    "Not checked: this SAP data source does not provide supplier search.",
                ),
            )
            return step, None, None
        master = None
        detail: dict[str, Any] = {}
        supplier_id = ""
        try:
            detail = identify_supplier(
                self.sap_reader,
                supplier_number=invoice.get("vendor_number"),
                name=invoice.get("supplier_name"),
                tax_id=invoice.get("supplier_tax_id"),
                iban=invoice.get("iban"),
                bank_account=invoice.get("bank_account"),
                bank_key=invoice.get("bank_key"),
            )
            supplier_id = detail["vendor_id"]
            if supplier_id:
                master = self.sap_reader.get_vendor_master(supplier_id)
        except Exception as exc:  # noqa: BLE001 - the flow continues
            logger.exception("VERIFIER | stage=SUPPLIER_ID | event=failed")
            outcome = IdentifyOutcome.UNAVAILABLE
            reason = say(
                "STEP_SUPPLIER_ID_FAILED",
                "Supplier search did not complete: {reason}.",
                reason=_why(_sap_failure(exc)),
            )
        else:
            if supplier_id:
                outcome = IdentifyOutcome.IDENTIFIED
                reason = say(
                    "STEP_SUPPLIER_IDENTIFIED",
                    "Supplier {supplier_id} identified by {method}.",
                    supplier_id=supplier_id,
                    method=IDENTIFIED_BY[detail["method"]],
                )
            elif detail["tried"]:
                outcome = IdentifyOutcome.NOT_FOUND
                reason = say(
                    "STEP_SUPPLIER_NOT_IDENTIFIED",
                    "No single SAP supplier matches by {tried}.",
                    tried=", ".join(detail["tried"]),
                )
                if detail["number_name_mismatch"]:
                    reason += " " + say(
                        "STEP_SUPPLIER_NUMBER_OTHER_NAME",
                        "The supplier number on the invoice belongs to {sap_name}.",
                        sap_name=detail["number_name_mismatch"],
                    )
            else:
                outcome = IdentifyOutcome.NOT_CHECKED
                reason = say(
                    "STEP_SUPPLIER_ID_NOTHING",
                    "Not checked: the invoice has no supplier number, tax ID or bank account.",
                )
        logger.info(
            "VERIFIER | stage=SUPPLIER_ID | outcome=%s | method=%s | supplier_id=%s | tried=%s",
            outcome.value,
            detail.get("method") or "none",
            supplier_id,
            detail.get("tried", []),
        )
        observation = (
            {"po_supplier_id": supplier_id, "po_supplier": master} if supplier_id else None
        )
        return self._identify_step(outcome, reason, detail), supplier_id, observation

    def _not_found(
        self, invoice: dict[str, Any], po_number: str, started: float
    ) -> AgentResult:
        reason = ["PO_NOT_FOUND_IN_SAP"]
        unknown = {n: _result(UNKNOWN, reason, []) for n in ("po", "lines", "grn", "ses")}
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
            _not_reached("GRN_LOOKUP", "Goods receipt", "grn_lookup"),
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
        checks = {n: failure for n in ("po", "lines", "grn", "ses")}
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
                "GRN_LOOKUP", "Goods receipt", failure, "grn_lookup", not_checked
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

    def _discovery(
        self, invoice: dict[str, Any], *, only_po: str = ""
    ) -> tuple[Step, ...]:
        """PO discovery when there is no usable PO: candidate search and non-PO eligibility.

        The document re-check (LENS) runs in SCANNER, so only the SAP-side steps are returned.
        """
        candidates = self._candidates(invoice)
        if only_po and candidates is not None:
            # PO history already named the PO: offer that one for confirmation.
            candidates = [c for c in candidates if c.get("purchasing_document") == only_po]
        steps = discover_po(
            invoice,
            evidence=(),
            candidates=candidates,
            policy=self.non_po_policy,
        )
        return steps[1:]

    def _candidates(self, invoice: dict[str, Any]) -> list[dict[str, Any]] | None:
        finder = getattr(self.sap_reader, "find_purchase_orders", None)
        if not callable(finder):
            return None

        supplier_id = _text(invoice.get("supplier_id"))
        company_code = _text(invoice.get("company_code"))

        if not supplier_id:
            return []
        # No company code on the invoice: search all of the supplier's POs rather than report
        # "no candidate" without searching.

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

    # ------------------------------------------------------------------ PO supplier (Scenario 1)
    def _check_po_supplier(
        self, invoice: dict[str, Any], observation: dict[str, Any]
    ) -> tuple[SupplierOutcome, str, dict[str, Any]]:
        """EKKO LIFNR -> LFA1, then against the invoice.

        LOEVM set: blocked. LIFNR not in LFA1: failed. NAME1 or STCD1/STCD2 differs: red.
        SPERR or SPERM set: review. Nothing on the invoice to compare: not checked (skipped).
        """
        if "po_supplier" not in observation:
            outcome = SupplierOutcome.NOT_CHECKED
            reason = say(
                "STEP_PO_SUPPLIER_NO_SOURCE",
                "Not checked: this SAP data source does not provide the supplier master.",
            )
            return outcome, reason, _result(SUPPLIER_LEGACY[outcome])

        lifnr = _text(observation.get("po_supplier_id"))
        if not lifnr:
            outcome = SupplierOutcome.NOT_CHECKED
            reason = say(
                "STEP_PO_SUPPLIER_NONE", "Not checked: the PO has no supplier in SAP."
            )
            return outcome, reason, _result(SUPPLIER_LEGACY[outcome])

        master = observation.get("po_supplier")
        if master is None:
            outcome = SupplierOutcome.NOT_IN_MASTER
            reason = say(
                "STEP_PO_SUPPLIER_NOT_IN_MASTER",
                "The PO's supplier {supplier_id} is not in the SAP supplier master.",
                supplier_id=lifnr,
            )
            return (
                outcome,
                reason,
                _result(FAIL, ["SUPPLIER_NOT_IN_MASTER"], [], supplier_id=lifnr),
            )

        invoice_name = _text(invoice.get("supplier_name"))
        invoice_tax = "".join(_text(invoice.get("supplier_tax_id")).split())
        sap_taxes = ["".join(t.split()) for t in master.get("tax_ids") or []]

        # (outcome, reason code, message), collected in the order they are checked.
        findings: list[tuple[SupplierOutcome, str, str]] = []
        compared: list[str] = []
        not_compared: list[str] = []

        if master.get("is_deleted"):
            findings.append(
                (
                    SupplierOutcome.BLOCKED,
                    "SUPPLIER_DELETED",
                    say(
                        "STEP_PO_SUPPLIER_DELETED",
                        "Supplier {supplier_id} is marked for deletion in SAP.",
                        supplier_id=lifnr,
                    ),
                )
            )

        if invoice_name:
            compared.append("name")
            if not _same_name(invoice_name, master.get("name", "")):
                findings.append(
                    (
                        SupplierOutcome.MISMATCH,
                        "SUPPLIER_NAME_MISMATCH",
                        say(
                            "STEP_PO_SUPPLIER_NAME_MISMATCH",
                            "Supplier name on the invoice ({invoice_name}) differs from SAP ({sap_name}).",
                            invoice_name=invoice_name,
                            sap_name=master.get("name") or "blank",
                        ),
                    )
                )
        else:
            not_compared.append("name (not on the invoice)")

        if invoice_tax and sap_taxes:
            compared.append("tax ID")
            if invoice_tax not in sap_taxes:
                findings.append(
                    (
                        SupplierOutcome.MISMATCH,
                        "SUPPLIER_TAX_ID_MISMATCH",
                        say(
                            "STEP_PO_SUPPLIER_TAX_MISMATCH",
                            "Supplier tax ID on the invoice ({invoice_tax}) differs from SAP ({sap_tax}).",
                            invoice_tax=invoice_tax,
                            sap_tax=", ".join(sap_taxes),
                        ),
                    )
                )
        elif not invoice_tax:
            not_compared.append("tax ID (not on the invoice)")
        else:
            not_compared.append("tax ID (none in SAP)")

        for flag, code, text in (
            ("posting_block", "SUPPLIER_POSTING_BLOCKED", "a posting block"),
            ("purchasing_block", "SUPPLIER_PURCHASING_BLOCKED", "a purchasing block"),
        ):
            if master.get(flag):
                findings.append(
                    (
                        SupplierOutcome.REVIEW,
                        code,
                        say(
                            "STEP_" + code,
                            "Supplier {supplier_id} has {block} in SAP.",
                            supplier_id=lifnr,
                            block=text,
                        ),
                    )
                )

        details = {
            "supplier_id": lifnr,
            "sap_name": master.get("name", ""),
            "sap_tax_ids": sap_taxes,
            "invoice_name": invoice_name,
            "invoice_tax_id": invoice_tax,
            "compared": compared,
            "not_compared": not_compared,
            "findings": [
                {"level": o.value, "code": c, "message": m} for o, c, m in findings
            ],
        }

        if findings:
            order = list(SupplierOutcome)
            outcome = min((f[0] for f in findings), key=order.index)
            reason = " ".join(m for _, _, m in findings)
            codes = [c for _, c, _ in findings]
            return outcome, reason, _result(SUPPLIER_LEGACY[outcome], codes, [], **details)

        if not compared:
            outcome = SupplierOutcome.NOT_CHECKED
            reason = say(
                "STEP_PO_SUPPLIER_NOTHING",
                "Not checked: the invoice has no supplier name or tax ID to compare.",
            )
            return outcome, reason, _result(SUPPLIER_LEGACY[outcome], [], [], **details)

        outcome = SupplierOutcome.PASSED
        reason = say(
            "STEP_PO_SUPPLIER_OK",
            "Supplier {sap_name} ({supplier_id}) matches the invoice: {compared}.",
            sap_name=master.get("name") or lifnr,
            supplier_id=lifnr,
            compared=" and ".join(compared),
        )
        if not_compared:
            reason += " " + say(
                "STEP_PO_SUPPLIER_PARTIAL",
                "Not compared: {items}.",
                items=", ".join(not_compared),
            )
        return outcome, reason, _result(PASS, [], [], **details)

    # ------------------------------------------------------------------ PO release strategy
    def _po_release(self, po_number: str) -> tuple[Step, dict[str, Any]]:
        """The PO release step and its check. Read-only: it approves nothing."""
        reader = getattr(self.sap_reader, "get_po_release", None)
        detail: dict[str, Any] = {}
        hold = False
        if not callable(reader):
            outcome = ReleaseOutcome.NOT_CHECKED
            reason = say(
                "STEP_RELEASE_NO_SOURCE",
                "Not checked: this SAP data source does not provide release data.",
            )
        else:
            try:
                release = reader(po_number)
                if release is None:
                    outcome = ReleaseOutcome.NOT_CHECKED
                    reason = say(
                        "STEP_RELEASE_NO_HEADER",
                        "Not checked: PO {po_number} has no header record.",
                        po_number=po_number,
                    )
                else:
                    outcome, reason, detail = self._assess_release(
                        release,
                        getattr(self.sap_reader, "final_release_indicators", frozenset()),
                    )
                hold = outcome is not ReleaseOutcome.RELEASED
            except Exception as exc:  # noqa: BLE001 - the flow continues
                logger.exception("VERIFIER | stage=PO_RELEASE | event=failed")
                outcome = ReleaseOutcome.UNAVAILABLE
                hold = True
                reason = say(
                    "STEP_RELEASE_FAILED",
                    "PO release check did not complete: {reason}.",
                    reason=_why(_sap_failure(exc)),
                )
        logger.info(
            "VERIFIER | stage=PO_RELEASE | po=%s | outcome=%s | hold=%s | missing_tables=%s",
            po_number,
            outcome.value,
            hold,
            detail.get("missing_tables", []),
        )
        step = _step(
            code="PO_RELEASE",
            label="PO release",
            outcome=outcome,
            status_map=RELEASE_STATUS,
            reason=reason,
            detail_ref="po_release",
            detail=detail,
        )
        codes = [] if outcome is ReleaseOutcome.RELEASED else [f"PO_RELEASE_{outcome.value}"]
        check = _result(
            RELEASE_LEGACY[outcome], codes, [], outcome=outcome.value, hold=hold, **detail
        )
        return step, check

    def _assess_release(
        self, release: Mapping[str, Any], final_indicators: frozenset[str]
    ) -> tuple[ReleaseOutcome, str, dict[str, Any]]:
        group, strategy = release["release_group"], release["strategy"]
        indicator, state = release["indicator"], release["state"]
        incomplete = bool(release["incomplete"])
        missing = list(release["missing_tables"])
        # FRGZU: an "X" in position n means the strategy's n-th release code has been executed.
        done = {n for n, flag in enumerate(state, start=1) if flag == "X"}
        levels = []
        pending_found = False
        for level in release["levels"]:
            if level["position"] in done:
                progress = "Approved"
            elif not pending_found:
                progress, pending_found = "Pending", True
            else:
                progress = "Not started"
            levels.append({**level, "level": len(levels) + 1, "status": progress})
        detail = {
            "created_by": release["created_by"],
            "created_on": release["created_on"][:10],
            "company_code": release["company_code"],
            "document_type": release["document_type"],
            "supplier_id": release["vendor_id"],
            "purchasing_org": release["purchasing_org"],
            "purchasing_group": release["purchasing_group"],
            "release_group": group,
            "release_strategy": strategy,
            "release_indicator": indicator,
            "release_state": state,
            "release_incomplete": release["incomplete"],
            "levels": levels,
            "missing_tables": missing,
        }
        creator = (
            say(
                "STEP_RELEASE_CREATOR",
                "PO created by {user} on {date}.",
                user=release["created_by"],
                date=release["created_on"][:10] or "an unknown date",
            )
            if release["created_by"]
            else say("STEP_RELEASE_NO_CREATOR", "SAP has no creator for this PO.")
        )

        def answer(outcome: ReleaseOutcome, code: str, text: str, **values: Any):
            parts = [say(code, text, **values)]
            for level in levels:
                if level["approvers"]:
                    who = ", ".join(level["approvers"])
                elif level["approvers"] == []:
                    who = "no approver found"
                else:
                    who = "approver not determined"
                name = f" {level['description']}" if level["description"] else ""
                parts.append(
                    f"Level {level['level']} {level['code']}{name}: {who}, {level['status']}."
                )
            if missing:
                parts.append(
                    say(
                        "STEP_RELEASE_MISSING_TABLES",
                        "Not available in the SAP export: {tables}.",
                        tables=", ".join(missing),
                    )
                )
            parts.append(creator)
            return outcome, " ".join(parts), detail

        if release["deleted"]:
            return answer(
                ReleaseOutcome.DELETED,
                "STEP_RELEASE_DELETED",
                "The PO is marked for deletion in SAP.",
            )
        if not (group and strategy):
            return answer(
                ReleaseOutcome.NO_STRATEGY,
                "STEP_RELEASE_NO_STRATEGY",
                "The PO has no classic release strategy. This does not mean it is approved: "
                "check Flexible Workflow or the PO type configuration.",
            )
        what = f"Release strategy {group}/{strategy}, indicator {indicator or 'blank'}, state {state or 'blank'}."
        codes_missing = [l["code"] for l in levels if l["code_configured"] is False]
        if (
            set(state) - {"X", " "}
            or release["strategy_configured"] is False
            or codes_missing
            or (levels and done - {l["position"] for l in levels})
        ):
            return answer(
                ReleaseOutcome.CONFLICT,
                "STEP_RELEASE_CONFIG",
                "{what} It does not match the release configuration; the PO needs a configuration review.",
                what=what,
            )
        pending = [l for l in levels if l["status"] != "Approved"]
        is_final = indicator in final_indicators if final_indicators else None
        if (is_final and (incomplete or pending)) or (
            is_final is False and levels and not pending and not incomplete
        ):
            return answer(
                ReleaseOutcome.CONFLICT,
                "STEP_RELEASE_CONFLICT",
                "{what} The release fields contradict each other; the PO needs a configuration review.",
                what=what,
            )
        if pending or incomplete or is_final is False:
            if done:
                return answer(
                    ReleaseOutcome.PARTIAL,
                    "STEP_RELEASE_PARTIAL",
                    "{what} The PO is only partly released.",
                    what=what,
                )
            return answer(
                ReleaseOutcome.NOT_RELEASED,
                "STEP_RELEASE_NONE",
                "{what} The PO is not released.",
                what=what,
            )
        if is_final:
            return answer(
                ReleaseOutcome.RELEASED,
                "STEP_RELEASE_OK",
                "{what} The PO is fully released.",
                what=what,
            )
        return answer(
            ReleaseOutcome.NOT_CHECKED,
            "STEP_RELEASE_NO_INDICATORS",
            "{what} Not confirmed: SAP_FINAL_RELEASE_INDICATORS is not configured.",
            what=what,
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

        # LIFNR is zero-padded in some exports and not in others.
        compare(
            "supplier_id", "SUPPLIER_MISMATCH", lambda v: _text(v).lstrip("0").casefold()
        )
        compare(
            "company_code",
            "COMPANY_CODE_MISMATCH",
            lambda v: _text(v).casefold(),
            optional=skip_company_code,
        )
        compare("currency", "CURRENCY_MISMATCH", lambda v: _text(v).upper())

        # PO values (EKPO/ESLL net value) exclude VAT, so compare the invoice net amount. Fall back to
        # the total only when the invoice has no net amount.
        invoice_net = _decimal(invoice.get("net_amount"))
        invoice_amount = (
            invoice_net if invoice_net is not None else _decimal(invoice.get("total_amount"))
        )
        po_amount = _decimal(
            observation.get("available_amount", observation.get("total_amount"))
        )
        logger.info(
            "VERIFIER | stage=PO_HEADER | event=amount | basis=%s | invoice=%s | po=%s",
            "net" if invoice_net is not None else "total",
            invoice_amount,
            po_amount,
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
        goods = [
            item
            for item in observation.get("goods_receipt_lines") or []
            if item.get("goods_receipt_expected")
        ]
        billed: dict[str, Decimal] = {}  # per goods item: it may be billed on several lines
        if not po_lines and not goods:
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
            item = (
                _match_po_item(line, goods, not po_lines and len(invoice_lines) == 1)
                if index is None
                else None
            )
            if item is not None:
                billed[item["item"]] = billed.get(item["item"], Decimal("0")) + amount
                value = _decimal(item.get("net_value"))
                row.update(
                    po_item=item["item"],
                    po_amount=item.get("net_value"),
                    matched_by="po_item",
                )
                if value is None:
                    row.update(result=UNKNOWN, reason="LINE_AMOUNT_MISSING")
                    unknown = True
                elif billed[item["item"]] > value + self.tolerance:
                    row.update(result=FAIL, reason="LINE_EXCEEDS_PO_LINE")
                    reasons.append("LINE_EXCEEDS_PO_LINE")
                else:
                    row["result"] = PASS
            elif index is None:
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
            for code in self._price_problems(line, item, row):
                if row.get("result") != FAIL:
                    row.update(result=FAIL, reason=code)
                reasons.append(code)
            rows.append(row)
        status = FAIL if reasons else UNKNOWN if unknown else PASS
        codes = list(
            dict.fromkeys(reasons + (["LINE_AMOUNT_MISSING"] if unknown else []))
        )
        return _result(
            status, codes, ["invoice_line_amount"] if unknown else [], lines=rows
        )

    def _price_problems(
        self,
        line: Mapping[str, Any],
        item: Mapping[str, Any] | None,
        row: dict[str, Any],
    ) -> list[str]:
        """A goods line's unit price must not be above the PO's (a lower price passes). A line
        without a unit price is not checked. Service lines are not compared by price: their units
        may differ."""
        price = _decimal(line.get("unit_price"))
        po_price = _decimal((item or {}).get("unit_price"))
        problems: list[str] = []
        if price is not None:
            row["unit_price"] = str(price)
        if po_price is not None:
            row["po_unit_price"] = str(po_price)
        if price is not None and po_price is not None and price > po_price + self.tolerance:
            problems.append("LINE_PRICE_ABOVE_PO")
        return problems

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

    # ------------------------------------------------------------------ goods receipt (GRN)
    def _check_grn(
        self, invoice: dict[str, Any], observation: dict[str, Any]
    ) -> dict[str, Any]:
        """For PO lines that expect goods, the quantity billed must not exceed the quantity still
        open: received (net of reversals), less what SAP has invoiced, less what was approved in
        this application and is not in SAP yet. An invoice line is matched to a PO item by item number,
        then description, else the only goods line when both sides have just one line."""
        if "goods_receipt_lines" not in observation:
            return _result(NOT_RUN)
        po_lines = observation["goods_receipt_lines"]
        goods = [p for p in po_lines if p.get("goods_receipt_expected")]
        if not goods:
            return _result(NOT_APPLICABLE)
        invoice_lines = [
            line for line in (invoice.get("line_items") or []) if isinstance(line, dict)
        ]
        if not invoice_lines:
            return _result(UNKNOWN, ["INVOICE_LINES_MISSING"], ["invoice_line_items"])

        billed: dict[str, Decimal] = {}
        unknown: list[str] = []
        for line in invoice_lines:
            match = _match_po_item(line, po_lines, len(invoice_lines) == 1)
            if match is None:
                unknown.append("GRN_LINE_NOT_MATCHED")
                continue
            if not match.get("goods_receipt_expected"):
                continue  # a service line on the same PO: the SES check covers it
            quantity = _decimal(line.get("quantity"))
            if quantity is None:
                unknown.append("GRN_QUANTITY_MISSING")
                continue
            billed[match["item"]] = billed.get(match["item"], Decimal("0")) + quantity

        approved, unreadable = self._approved_quantities(invoice, observation, po_lines)
        rows: list[dict[str, Any]] = []
        failed: list[str] = []
        for po_line in goods:
            if po_line["item"] not in billed:
                continue
            quantity = billed[po_line["item"]]
            received = _decimal(po_line.get("received_quantity"))
            in_sap = _decimal(po_line.get("invoiced_quantity", "0"))
            here = approved.get(po_line["item"], Decimal("0"))
            row = {
                "po_item": po_line["item"],
                "billed_quantity": str(quantity),
                "received_quantity": po_line.get("received_quantity"),
                "invoiced_in_sap": po_line.get("invoiced_quantity", "0"),
                "approved_not_in_sap": str(here),
                "invoiced_references": po_line.get("invoiced_references") or [],
            }
            rows.append(row)
            if received is None or in_sap is None or po_line["item"] in unreadable:
                unknown.append("GRN_QUANTITY_MISSING")
                continue
            open_quantity = received - in_sap - here
            row["open_quantity"] = str(open_quantity)
            if received <= 0:
                failed.append("NO_GOODS_RECEIPT")
            elif quantity > received:
                failed.append("INVOICE_QTY_EXCEEDS_RECEIVED")
            elif quantity > open_quantity:
                failed.append("GOODS_ALREADY_INVOICED")
        codes = list(dict.fromkeys(failed + unknown))
        status = FAIL if failed else UNKNOWN if unknown else PASS
        return _result(
            status, codes, ["goods_receipt_quantity"] if unknown else [], lines=rows
        )

    def _approved_quantities(
        self,
        invoice: Mapping[str, Any],
        observation: Mapping[str, Any],
        po_lines: list[dict[str, Any]],
    ) -> tuple[dict[str, Decimal], set[str]]:
        """Quantity per PO item on invoices approved here (sent by AP Core) that SAP does not
        hold yet. Also the items whose total cannot be known."""

        def key(value: Any) -> str:
            return _text(value).lstrip("0").casefold()

        po = key(observation.get("po_number") or invoice.get("po_number"))
        in_sap = {key(ref) for p in po_lines for ref in p.get("invoiced_references") or []}
        totals: dict[str, Decimal] = {}
        unreadable: set[str] = set()
        for prior in invoice.get("prior_invoices") or []:
            number = key(prior.get("invoice_number"))
            if key(prior.get("po_number")) != po or (number and number in in_sap):
                continue  # another PO, or already counted from SAP
            lines = [l for l in prior.get("line_items") or [] if isinstance(l, dict)]
            sign = -1 if prior.get("document_type") == "credit_note" else 1
            if not lines:
                unreadable.update(p["item"] for p in po_lines)
            for line in lines:
                match = _match_po_item(line, po_lines, len(lines) == 1)
                quantity = _decimal(line.get("quantity"))
                if match is None:
                    unreadable.update(p["item"] for p in po_lines)
                elif quantity is None:
                    unreadable.add(match["item"])
                else:
                    item = match["item"]
                    totals[item] = totals.get(item, Decimal("0")) + sign * abs(quantity)
        return totals, unreadable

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
            return self._check_ses_amount(
                invoice, [match], sheets=summary, referenced=reference
            )
        accepted = [s for s in sheets if s.get("is_accepted")]
        if not accepted:
            return _result(FAIL, ["SES_NOT_ACCEPTED"], sheets=summary)
        return self._check_ses_amount(invoice, accepted, sheets=summary)

    def _check_ses_amount(
        self,
        invoice: dict[str, Any],
        counted: list[dict[str, Any]],
        **details: Any,
    ) -> dict[str, Any]:
        """The invoice net amount must not exceed the value of the accepted sheet(s): the one
        quoted on the invoice, else all of the PO's. A lower amount passes (part billing)."""
        invoice_net = _decimal(invoice.get("net_amount"))
        values = [_decimal(s.get("net_value")) for s in counted]
        if invoice_net is None or any(v is None for v in values):
            missing = ["invoice_net_amount"] if invoice_net is None else ["ses_net_value"]
            return _result(UNKNOWN, ["SES_AMOUNT_MISSING"], missing, **details)
        total = sum(values, Decimal("0"))
        details.update(invoice_net_amount=str(invoice_net), ses_net_value=str(total))
        if invoice_net > total + self.tolerance:
            return _result(FAIL, ["SES_AMOUNT_EXCEEDED"], **details)
        return _result(PASS, **details)

    # ------------------------------------------------------------------ amounts already used
    def _deduct_billed(
        self,
        invoice: Mapping[str, Any],
        observation: Mapping[str, Any],
        checks: dict[str, dict[str, Any]],
    ) -> None:
        """For services, invoices approved here have used part of the entry sheet, PO line and
        PO values: this invoice must fit in what is left. What it bills against each is kept in
        checks["po"], for the invoices that follow and the re-check at final approval.
        Goods are controlled by quantity (see _check_grn)."""
        live = [l for l in observation.get("service_lines") or [] if not l.get("is_deleted")]
        if not live:
            return
        net = _decimal(invoice.get("net_amount"))
        if net is None:
            net = _decimal(invoice.get("total_amount"))
        # key -> [check it belongs to, billed by this invoice, limit]
        billed: dict[str, list[Any]] = {}

        def add(key: str, check: str, amount: Decimal | None, limit: Decimal | None) -> None:
            if amount is None or limit is None:
                return
            billed.setdefault(key, [check, Decimal("0"), limit])[1] += abs(amount)

        goods = any(
            i.get("goods_receipt_expected") for i in observation.get("goods_receipt_lines") or []
        )
        if not goods:  # on a mixed PO the total is of the service lines only
            add("PO", "po", net, _decimal(
                observation.get("available_amount", observation.get("total_amount"))
            ))
        for row in checks["lines"]["details"].get("lines", []):
            if "service_line" in row:
                add(
                    f"LINE {row.get('po_item')}/{row.get('service_line')}",
                    "lines",
                    _decimal(row.get("amount")),
                    _decimal(row.get("po_amount")),
                )

        def number(value: Any) -> str:
            return _text(value).lstrip("0")

        sheets = {
            number(s.get("number")): _decimal(s.get("net_value"))
            for s in observation.get("service_entry_sheets") or []
            if s.get("is_accepted") and not s.get("is_deleted")
        }
        if sheets and None not in sheets.values():
            quoted = number(checks["ses"]["details"].get("referenced"))
            if quoted in sheets:
                add(f"SHEET {quoted}", "ses", net, sheets[quoted])
            # invoices that quote no sheet draw on all of them together
            add("ALL_SHEETS", "ses", net, sum(sheets.values(), Decimal("0")))

        po = number(observation.get("po_number") or invoice.get("po_number"))
        used: dict[str, Decimal] = {}
        for prior in invoice.get("prior_invoices") or []:
            if number(prior.get("po_number")) != po:
                continue
            sign = -1 if prior.get("document_type") == "credit_note" else 1
            for row in prior.get("amounts") or []:
                value = _decimal(row.get("billed"))
                if value is not None:
                    used[row.get("key")] = used.get(row.get("key"), Decimal("0")) + sign * value

        rows = []
        credit = invoice.get("document_type") == "credit_note"
        for key, (name, amount, limit) in billed.items():
            before = used.get(key, Decimal("0"))
            rows.append(
                {"key": key, "billed": str(amount), "limit": str(limit), "used": str(before)}
            )
            # An amount above the limit on its own is already reported by that check.
            if credit or before <= 0 or amount > limit + self.tolerance:
                continue
            if amount > limit - before + self.tolerance:
                code = "SES_ALREADY_INVOICED" if name == "ses" else "PO_AMOUNT_ALREADY_INVOICED"
                checks[name]["status"] = FAIL
                if code not in checks[name]["reason_codes"]:
                    checks[name]["reason_codes"].append(code)
        checks["po"]["details"]["amounts"] = rows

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
