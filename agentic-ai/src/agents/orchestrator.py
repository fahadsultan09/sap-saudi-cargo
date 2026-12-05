from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from messages import has, say

from .classifier import ClassifierTriageAgent
from .contracts import AgentTrace, AgentWorkflowResult
from .plumb import PlumbReconciliationAgent
from .progress import progress_snapshot
from .reconciler import ReconcilerInvestigationAgent
from .result import AgentResult, Issue
from .scanner import ScannerExtractionAgent
from .verifier import VerifierMatchingAgent
from shared.status import Severity, Status

logger = logging.getLogger("sacc_agents")

# A printed PO label in front of the number: "PO", "P.O. No.", "PO#", "Purchase Order:".
_PO_LABEL = re.compile(
    r"^(?:p\.?\s*o\.?|purchase\s+order)(?:\s*(?:no\.?|number|#))?\s*[:#\-]?\s*(?=\d)",
    re.IGNORECASE,
)


def bare_po_number(value: Any) -> str:
    """The PO number without a printed label in front of it."""
    return _PO_LABEL.sub("", str(value or "").strip()).strip()


_TRACE_STATUS: dict[Status, str] = {
    Status.SUCCESS: "completed",
    Status.FAILED: "failed",
    Status.SKIPPED: "skipped",
    Status.WAITING: "waiting",
    Status.PROCESSING: "running",
}

_HOLDING = frozenset({Severity.BLOCKING, Severity.DECISION})


def _reasons_text(codes: list[str]) -> str:
    """Convert reason codes into readable business messages."""
    texts = [say(code, code) for code in codes]
    return ("; " if any(has(code) for code in codes) else ", ").join(texts)


def _step_view(step: Any) -> dict[str, Any]:
    """One step as the API and the screen show it."""
    return {
        "code": step.code,
        "label": step.label,
        "status": step.status.value,
        "outcome": str(step.outcome),  # a plain string on a replayed step
        "reason": step.reason,
        "needs_review": step.needs_review,
        "detail": dict(step.detail),
    }


_COMPARISON_STATUS = {"MATCH": "SUCCESS", "MISMATCH": "FAILED", "NOT_FOUND": "FAILED"}


def _comparison_steps(comparisons: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """SOURCE_CHECK rows as steps. Anything that was not compared is SKIPPED."""
    return [
        {
            "code": str(row.get("check", "")).upper(),
            "label": row.get("label", ""),
            "status": _COMPARISON_STATUS.get(row.get("result"), "SKIPPED"),
            "outcome": row.get("result"),
            "reason": row.get("message", ""),
            "detail": {
                "invoice": row.get("invoice"),
                "sap": row.get("sap"),
                "sap_table": row.get("sap_table"),
            },
        }
        for row in comparisons
    ]


def _finding_steps(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """RECONCILER findings as steps: a person has to look at each one."""
    return [
        {
            "code": finding.get("code", ""),
            "label": finding.get("label", ""),
            "status": "FAILED" if finding.get("outcome") == "FAIL" else "WAITING",
            "outcome": finding.get("outcome"),
            "reason": finding.get("reason", ""),
            "detail": {"source": finding.get("source")},
        }
        for finding in findings
    ]


def _trace(result: AgentResult) -> AgentTrace:
    """Convert a uniform AgentResult into an AgentTrace."""
    return AgentTrace(
        agent=result.agent,
        status=_TRACE_STATUS[result.status],
        duration_ms=result.duration_ms,
        summary=result.reason,
        details={
            "steps": [
                _step_view(step) for step in result.steps
            ]
        },
    )


# The steps each later agent will run, listed as PENDING while the case waits for first approval.
_PO_STEPS = (
    ("PO_LOOKUP", "PO lookup"),
    ("PO_REQUEST", "PO request"),
    ("PO_SUPPLIER", "PO supplier"),
    ("PO_HEADER", "PO details"),
    ("PO_RELEASE", "PO release"),
    ("LINE_MATCHING", "G/L & matching"),
    ("GRN_LOOKUP", "Goods receipt"),
    ("SES_LOOKUP", "SES lookup"),
    ("SES_REQUEST", "SES request"),
)
_NO_PO_STEPS = (
    ("PO_LOOKUP", "PO lookup"),
    ("PO_REQUEST", "PO request"),
    ("PO_HISTORY", "PO history"),
    ("SUPPLIER_ID", "Supplier identification"),
    ("PO_SUPPLIER", "PO supplier"),
    ("PO_HEADER", "PO details"),
    ("PO_RELEASE", "PO release"),
    ("LINE_MATCHING", "G/L & matching"),
    ("GRN_LOOKUP", "Goods receipt"),
    ("SES_LOOKUP", "SES lookup"),
    ("SES_REQUEST", "SES request"),
    ("CANDIDATE_SEARCH", "Candidate search"),
    ("NON_PO_ELIGIBILITY", "Non-PO eligibility"),
)
_SOURCE_STEPS = (
    ("PURCHASE_ORDER", "Purchase Order"),
    ("SUPPLIER", "Supplier"),
    ("SUPPLIER_STATUS", "Supplier Status"),
    ("BANK", "Bank account"),
    ("COMPANY_CODE", "Company Code"),
    ("CURRENCY", "Currency"),
    ("AMOUNT", "Net Amount"),
    ("INVOICE_DATE", "Invoice Date"),
)
_RECONCILER_STEPS = (("INVESTIGATION", "Investigation"),)


def _pending_traces(has_po: bool) -> list[AgentTrace]:
    """The agents that have not run yet, with default values: nothing here is a result."""
    reason = say("AGENT_PENDING_STEP", "Not run yet: waiting for first approval.")
    agents = (
        (
            "VERIFIER",
            _PO_STEPS if has_po else _NO_PO_STEPS,
            {"reason_codes": [], "missing_evidence": [], "checks": {}},
        ),
        ("SOURCE_CHECK", _SOURCE_STEPS, {"verdict": "PENDING", "discrepancies": 0}),
        ("RECONCILER", _RECONCILER_STEPS, {"finding_count": 0, "follow_up_actions": []}),
    )
    return [
        AgentTrace(
            agent=agent,
            status="pending",
            duration_ms=0,
            summary=say("AGENT_PENDING", "Pending: starts after the first approval."),
            details={
                **defaults,
                "steps": [
                    {
                        "code": code,
                        "label": label,
                        "status": "PENDING",
                        "outcome": None,
                        "reason": reason,
                        "detail": {},
                    }
                    for code, label in steps
                ],
            },
        )
        for agent, steps, defaults in agents
    ]


def _held_issues(result: AgentResult) -> list[Issue]:
    """Return mandatory issues that require human intervention."""
    return [
        issue
        for step in result.steps
        if step.mandatory
        for issue in step.issues
        if issue.severity in _HOLDING
    ]


_SCANNER_CHECK_CODES = {
    "VENDOR_VALIDATION": "vendor",
    "DUPLICATE_CHECK": "duplicate",
    "BANK_VALIDATION": "bank",
    "ZATCA": "zatca",
}

_OUTCOME_TO_CHECK = {
    "PASSED": "passed",
    "CLEAR": "passed",
    "FAILED": "failed",
    "POSSIBLE_DUPLICATE": "waiting",
    "NOT_CHECKED": "not_checked",
    "NOT_APPLICABLE": "not_applicable",
}


def _scanner_checks(result: AgentResult) -> dict[str, str]:
    """Scanner business checks, keyed the way the workflow reads validation['checks']."""
    checks: dict[str, str] = {}
    for step in result.steps:
        name = _SCANNER_CHECK_CODES.get(step.code)
        if name:
            value = getattr(step.outcome, "value", step.outcome)
            checks[name] = _OUTCOME_TO_CHECK.get(value, "not_checked")
    return checks


class APAgentOrchestrator:
    """Coordinates the AP agent flow:

    CLASSIFIER -> SCANNER -> VERIFIER -> SOURCE_CHECK -> RECONCILER

    PLUMB runs separately for payment advice.

    SCANNER owns extraction and finance validation.
    There is no separate FINANCE_RULES agent.

    The orchestrator does not approve invoices, mutate case state,
    or post financial transactions.
    """

    def __init__(
        self,
        *,
        classifier: Any | None = None,
        scanner: Any | None = None,
        verifier: Any | None = None,
        reconciler: Any | None = None,
        plumb: Any | None = None,
        source_check: Any | None = None,
    ):
        self.classifier = classifier or ClassifierTriageAgent()
        self.scanner = scanner or ScannerExtractionAgent()
        self.verifier = verifier or VerifierMatchingAgent()
        self.reconciler = reconciler or ReconcilerInvestigationAgent()
        self.plumb = plumb or PlumbReconciliationAgent()
        self.source_check = source_check

    def run(
        self,
        file_path: str | Path,
        file_name: str,
        *,
        extended_context: dict[str, Any] | None = None,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> AgentWorkflowResult:
        """Run the AP workflow and report completed steps through on_progress."""

        trace: list[AgentTrace] = []
        progress = on_progress or (lambda event: None)

        classification: dict[str, Any] = {}
        extraction: dict[str, Any] = {}

        # Compatibility only: no standalone finance rules execute.
        triage: dict[str, Any] = {}

        matching: dict[str, Any] = {}
        source_verdict: dict[str, Any] = {}
        investigation: dict[str, Any] = {}
        reconciliation: dict[str, Any] = {}

        def record(entry: AgentTrace) -> None:
            trace.append(entry)

            progress(
                {
                    "type": "step",
                    "step": entry.model_dump(),
                }
            )

            progress(
                progress_snapshot(
                    classification,
                    extraction,
                    triage,
                    matching,
                    source_verdict,
                )
            )

        overall_start = time.perf_counter()

        # ---------------------------------------------------------
        # CLASSIFIER
        # ---------------------------------------------------------

        logger.warning(
            "ORCH START agent=CLASSIFIER file=%s",
            file_name,
        )

        # A failed CLASSIFIER does not stop the flow. The document came in through the invoice upload,
        # so it continues as an invoice and the case is held for review with CLASSIFIER_FAILED.
        flow_holds: list[str] = []
        started = time.perf_counter()
        classifier_result: AgentResult | None = None
        try:
            classifier_result = self.classifier.run(
                file_path,
                file_name,
            )
            logger.warning(
                "ORCH SUCCESS agent=CLASSIFIER file=%s status=%s duration_ms=%s",
                file_name,
                classifier_result.status.value,
                classifier_result.duration_ms,
            )
            record(_trace(classifier_result))
            classifier_failure = (
                classifier_result.reason
                if classifier_result.status is Status.FAILED
                else None
            )
        except Exception as exc:
            logger.exception(
                "ORCH FAILED agent=CLASSIFIER file=%s",
                file_name,
            )
            classifier_failure = type(exc).__name__
            record(
                AgentTrace(
                    agent="CLASSIFIER",
                    status="failed",
                    duration_ms=int((time.perf_counter() - started) * 1000),
                    summary=say(
                        "CLASSIFIER_FAILED_CONTINUE",
                        "Classification failed ({error_type}); continuing as an invoice.",
                        error_type=classifier_failure,
                    ),
                )
            )

        if classifier_failure is None and classifier_result is not None:
            classification = dict(classifier_result.data)
        else:
            logger.warning(
                "ORCH CONTINUE agent=CLASSIFIER file=%s reason=%s assumed_document_type=invoice",
                file_name,
                classifier_failure,
            )
            classification = {
                "document_type": "invoice",
                "classification_failed": True,
                "classification_error": classifier_failure,
            }
            flow_holds.append("CLASSIFIER_FAILED")

        # ---------------------------------------------------------
        # SCANNER
        # Extraction + finance rules + field validation
        # ---------------------------------------------------------

        logger.warning(
            "ORCH START agent=SCANNER file=%s",
            file_name,
        )

        started = time.perf_counter()
        try:
            scanner_result = self.scanner.run(
                file_path,
                classification,
            )
            logger.warning(
                "ORCH SUCCESS agent=SCANNER file=%s status=%s duration_ms=%s",
                file_name,
                scanner_result.status.value,
                scanner_result.duration_ms,
            )
        except Exception as exc:
            # The SCANNER does not stop the flow either: record it as failed and continue empty.
            logger.exception(
                "ORCH FAILED agent=SCANNER file=%s",
                file_name,
            )
            scanner_result = AgentResult(
                agent="SCANNER",
                status=Status.FAILED,
                reason=say(
                    "SCANNER_FAILED_CONTINUE",
                    "Extraction failed ({error_type}); the later checks were not run.",
                    error_type=type(exc).__name__,
                ),
                duration_ms=int((time.perf_counter() - started) * 1000),
            )

        record(_trace(scanner_result))

        extraction = scanner_result.to_dict()

        converted = scanner_result.data.get("converted") or {}
        raw_job = scanner_result.data.get("raw_job") or {}

        # Extraction completed when the EXTRACTION step succeeded. A SCANNER that FAILED on a
        # business check (vendor, bank) still extracted, so only this decides whether VERIFIER runs.
        extracted = any(
            step.code == "EXTRACTION" and step.status is Status.SUCCESS
            for step in scanner_result.steps
        )
        not_invoice = any(
            step.code == "EXTRACTION" and step.status is Status.SKIPPED
            for step in scanner_result.steps
        )
        if not extracted and not not_invoice:
            flow_holds.append("SCANNER_EXTRACTION_FAILED")
            logger.warning(
                "ORCH CONTINUE agent=SCANNER file=%s reason=extraction_not_completed",
                file_name,
            )

        # ---------------------------------------------------------
        # VALIDATION
        # Scanner findings are the source of finance validation.
        # ---------------------------------------------------------

        held = _held_issues(scanner_result)

        blocking: list[str] = [issue.code for issue in held] + flow_holds

        validation = {
            "blocking": blocking,
            "decisions": [
                issue.code for issue in held if issue.severity is Severity.DECISION
            ],
            "checks": {
                "vendor": "not_checked",
                "po": "not_checked",
                "tax": "not_checked",
                "duplicate": "not_checked",
            },
            "ai_core": classification,
            "document_ai_job_id": raw_job.get("id"),
            "document_ai_status": raw_job.get("status"),
            "agent_trace": [entry.model_dump() for entry in trace],
            "agent_flow_duration_ms": int((time.perf_counter() - overall_start) * 1000),
            "agents": {},
        }

        # Scanner business checks (vendor, duplicate, bank, ZATCA) feed the same checks map.
        validation["checks"].update(_scanner_checks(scanner_result))

        # ---------------------------------------------------------
        # EXTENDED CONTEXT
        # ---------------------------------------------------------

        context = extended_context or {}
        run_extended = extended_context is not None

        invoice_fields = context.get("invoice_fields")

        if invoice_fields is None:
            invoice_fields = converted.get("invoice_source", {})

        invoice_fields = dict(invoice_fields or {})

        # Normalize fields without inventing missing values.
        if not invoice_fields.get("supplier_id"):
            invoice_fields["supplier_id"] = invoice_fields.get("vendor_number") or ""

        if not invoice_fields.get("po_number"):
            invoice_fields["po_number"] = (
                invoice_fields.get("purchase_order_number") or ""
            )

        # The extractor can keep the printed label ("PO 4500001234"); SAP keys are the bare EBELN.
        raw_po = str(invoice_fields.get("po_number") or "").strip()
        po_number = bare_po_number(raw_po)
        if po_number != raw_po:
            logger.info(
                "ORCH | stage=FIELDS | event=po_number_normalized | raw=%s | po_number=%s",
                raw_po,
                po_number,
            )
        invoice_fields["po_number"] = po_number

        if not invoice_fields.get("total_amount"):
            invoice_fields["total_amount"] = invoice_fields.get("gross_amount") or ""

        if not invoice_fields.get("line_items"):
            invoice_fields["line_items"] = converted.get("line_items") or []

        # Invoices already approved in AP Core: their quantities are no longer open to bill.
        invoice_fields["prior_invoices"] = context.get("prior_invoices") or []
        invoice_fields.setdefault("document_type", classification.get("document_type"))

        # The VERIFIER compares the invoice tax ID with LFA1 STCD1/STCD2 of the PO supplier.
        if not invoice_fields.get("supplier_tax_id"):
            invoice_fields["supplier_tax_id"] = (
                (converted.get("tax_ids") or {}).get("supplier_vat_number") or ""
            )

        # Bank details identify the supplier of an invoice without a PO.
        for key in ("iban", "bank_account", "bank_key"):
            if not invoice_fields.get(key):
                invoice_fields[key] = (converted.get("bank_details") or {}).get(key) or ""

        document_type = classification.get("document_type")
        sap_observation = context.get("sap_observation")

        # ---------------------------------------------------------
        # FIRST APPROVAL GATE: stop after the SCANNER. AP Core resumes with the VERIFIER once an
        # approver approves. With nothing extracted there is nothing to approve, so the run
        # continues and shows the failure.
        # ---------------------------------------------------------
        if (
            context.get("stop_after_scanner")
            and extracted
            and document_type in {"invoice", "credit_note"}
        ):
            validation["awaiting_first_approval"] = True
            for entry in _pending_traces(bool(po_number)):
                record(entry)
            # AP Core stores this copy, so it must include the pending agents.
            validation["agent_trace"] = [entry.model_dump() for entry in trace]
            logger.warning(
                "ORCH WAIT stage=FIRST_APPROVAL file=%s next=VERIFIER", file_name
            )
            return AgentWorkflowResult(
                classification=classification,
                extraction=extraction,
                triage=triage,
                agent_trace=trace,
                validation=validation,
                matching=matching,
                investigation=investigation,
                reconciliation=reconciliation,
            )

        # ---------------------------------------------------------
        # VERIFIER
        # ---------------------------------------------------------

        if run_extended and not extracted and "invoice_fields" not in context:
            # Nothing was extracted, so there is no PO or supplier to look up. Show it as skipped
            # rather than "no PO on the invoice", which would be wrong.
            logger.warning(
                "ORCH SKIPPED agent=VERIFIER file=%s reason=extraction_not_completed",
                file_name,
            )
            record(
                AgentTrace(
                    agent="VERIFIER",
                    status="skipped",
                    duration_ms=0,
                    summary=say(
                        "VERIFIER_SKIPPED_NO_EXTRACTION",
                        "Not run: extraction did not complete.",
                    ),
                )
            )
            matching = {
                "agent": "VERIFIER",
                "status": "SKIPPED",
                "result": "UNKNOWN",
                "match_status": "UNKNOWN",
                "reason_codes": ["EXTRACTION_NOT_COMPLETED"],
            }

        elif run_extended and (
            document_type in {"invoice", "credit_note"} or "invoice_fields" in context
        ):
            logger.warning(
                "ORCH START agent=VERIFIER file=%s",
                file_name,
            )

            started = time.perf_counter()

            try:
                verified = self.verifier.run(
                    invoice_fields,
                    sap_observation,
                )
                matching = {
                    **verified.data,
                    "steps": [_step_view(step) for step in verified.steps],
                }

                duration_ms = int((time.perf_counter() - started) * 1000)

                logger.warning(
                    "ORCH SUCCESS agent=VERIFIER file=%s " "result=%s duration_ms=%s",
                    file_name,
                    matching.get("result"),
                    duration_ms,
                )

                record(
                    AgentTrace(
                        agent="VERIFIER",
                        status="completed",
                        duration_ms=duration_ms,
                        summary=say(
                            "VERIFIER_DONE",
                            "PO check returned {result}.",
                            result=matching.get("result", "UNKNOWN"),
                        ),
                        details={
                            "reason_codes": matching.get("reason_codes", []),
                            "missing_evidence": matching.get("missing_evidence", []),
                            "checks": {
                                name: check.get("status")
                                for name, check in matching.get("checks", {}).items()
                            },
                            "success": bool(matching.get("success", False)),
                            "steps": matching.get("steps", []),
                        },
                    )
                )

                validation["checks"]["po"] = matching.get("result", "UNKNOWN")

                # PO supplier (EKKO LIFNR -> LFA1) against the invoice; not checked shows SKIPPED.
                supplier_status = (
                    matching.get("checks", {}).get("supplier", {}).get("status")
                )
                if supplier_status:
                    validation["checks"]["po_supplier"] = (
                        "SKIPPED" if supplier_status == "NOT_RUN" else supplier_status
                    )

                # PO release strategy. An unconfirmed release holds the case; the flow continues.
                release = matching.get("checks", {}).get("release", {})
                if release.get("status"):
                    validation["checks"]["po_release"] = (
                        "SKIPPED" if release["status"] == "NOT_RUN" else release["status"]
                    )
                    if release.get("details", {}).get("hold"):
                        validation["blocking"].append("PO_RELEASE_NOT_CONFIRMED")

                # AP Core checks these quantities again at final approval.
                grn_rows = matching.get("checks", {}).get("grn", {}).get("details", {}).get("lines")
                if grn_rows:
                    validation["grn"] = {
                        "po_number": matching.get("po_number"),
                        "lines": grn_rows,
                    }

                amount_rows = matching.get("checks", {}).get("po", {}).get("details", {}).get("amounts")
                if amount_rows:
                    validation["amounts"] = {
                        "po_number": matching.get("po_number"),
                        "rows": amount_rows,
                    }

                for name in ("lines", "grn", "ses"):
                    status = matching.get("checks", {}).get(name, {}).get("status")

                    if status and status not in {
                        "NOT_RUN",
                        "NOT_APPLICABLE",
                    }:
                        validation["checks"][name] = status

                    elif status == "NOT_APPLICABLE":
                        validation["checks"][name] = "NOT_APPLICABLE"

            except Exception as exc:
                logger.exception(
                    "ORCH FAILED agent=VERIFIER file=%s",
                    file_name,
                )

                matching = {
                    "agent": "VERIFIER",
                    "status": "ERROR",
                    "result": "UNKNOWN",
                    "match_status": "UNKNOWN",
                    "reason_codes": ["VERIFIER_EXECUTION_FAILED"],
                    "error_type": type(exc).__name__,
                }

                record(
                    AgentTrace(
                        agent="VERIFIER",
                        status="failed",
                        duration_ms=int((time.perf_counter() - started) * 1000),
                        summary=say(
                            "VERIFIER_FAILED",
                            "PO matching failed: {error_type}.",
                            error_type=type(exc).__name__,
                        ),
                    )
                )

        else:
            logger.warning(
                "ORCH SKIPPED agent=VERIFIER file=%s "
                "run_extended=%s document_type=%s",
                file_name,
                run_extended,
                document_type,
            )

        if matching:
            validation["verifier_matching"] = matching

        # No PO on the invoice but SAP points to exactly one: it is used as the invoice's PO,
        # recorded as taken from SAP. The normal checks decide whether it passes.
        suggestion = (matching or {}).get("suggested_po")
        if suggestion and not invoice_fields.get("po_number"):
            invoice_fields["po_number"] = suggestion["po_number"]
            validation["po_suggestion"] = {
                **suggestion,
                "source": "SAP",
            }
            logger.warning(
                "ORCH | stage=PO | event=from_sap | po_number=%s | found_by=%s",
                suggestion["po_number"],
                suggestion["found_by"],
            )
        else:
            suggestion = None

        # ---------------------------------------------------------
        # SOURCE_CHECK
        # ---------------------------------------------------------

        if (
            run_extended
            and self.source_check is not None
            and document_type in {"invoice", "credit_note"}
        ):
            logger.warning(
                "ORCH START agent=SOURCE_CHECK file=%s",
                file_name,
            )

            started = time.perf_counter()

            try:
                source_verdict = self.source_check.run(
                    invoice_fields,
                    on_check=lambda row: progress(
                        {
                            "type": "check",
                            "check": row,
                        }
                    ),
                    live_po_found=matching.get("po_found"),
                )
                if suggestion:
                    note = say(
                        "SRC_PO_FROM_SAP",
                        "PO {po_number} was found in SAP; it is not printed on the invoice.",
                        po_number=suggestion["po_number"],
                    )
                    source_verdict["summary"] = (
                        f"{note} {source_verdict.get('summary', '')}".strip()
                    )

                duration_ms = int((time.perf_counter() - started) * 1000)

                logger.warning(
                    "ORCH SUCCESS agent=SOURCE_CHECK file=%s "
                    "verdict=%s duration_ms=%s",
                    file_name,
                    source_verdict.get("status"),
                    duration_ms,
                )

                record(
                    AgentTrace(
                        agent="SOURCE_CHECK",
                        status="completed",
                        duration_ms=duration_ms,
                        summary=source_verdict.get("summary", ""),
                        details={
                            "verdict": source_verdict.get("status"),
                            "discrepancies": len(
                                source_verdict.get("discrepancies", [])
                            ),
                            "steps": _comparison_steps(
                                source_verdict.get("comparisons", [])
                            ),
                        },
                    )
                )

                outcome = {
                    "MATCH": "PASS",
                    "MISMATCH": "FAIL",
                }

                verifier_ran = validation["checks"]["po"] not in {
                    "not_checked",
                    "NOT_RUN",
                }

                if source_verdict.get("status") in outcome or not verifier_ran:
                    validation["checks"]["po"] = outcome.get(
                        source_verdict.get("status"),
                        "UNKNOWN",
                    )

                supplier = next(
                    (
                        row
                        for row in source_verdict.get("comparisons", [])
                        if row.get("check") == "supplier"
                    ),
                    None,
                )

                # Only overwrite the scanner's vendor result when SOURCE_CHECK compared a supplier.
                if supplier:
                    validation["checks"]["vendor"] = {
                        "MATCH": "passed",
                        "MISMATCH": "failed",
                    }.get(supplier.get("result"), "unknown")

            except Exception as exc:
                logger.exception(
                    "ORCH FAILED agent=SOURCE_CHECK file=%s",
                    file_name,
                )

                source_verdict = {
                    "agent": "SOURCE_CHECK",
                    "status": "ERROR",
                    "summary": say(
                        "SRC_DONE_ERROR",
                        "The SAP data check could not run: {error_type}.",
                        error_type=type(exc).__name__,
                    ),
                    "comparisons": [],
                    "discrepancies": [],
                }

                record(
                    AgentTrace(
                        agent="SOURCE_CHECK",
                        status="failed",
                        duration_ms=int((time.perf_counter() - started) * 1000),
                        summary=source_verdict["summary"],
                    )
                )

            validation["source_verdict"] = source_verdict

        else:
            logger.warning(
                "ORCH SKIPPED agent=SOURCE_CHECK file=%s "
                "run_extended=%s configured=%s document_type=%s",
                file_name,
                run_extended,
                self.source_check is not None,
                document_type,
            )

        # ---------------------------------------------------------
        # RECONCILER
        # ---------------------------------------------------------

        if run_extended:
            logger.warning(
                "ORCH START agent=RECONCILER file=%s",
                file_name,
            )

            started = time.perf_counter()

            try:
                # Never mutate the caller's original context list.
                rule_results = list(context.get("rule_results") or [])

                # VERIFIER findings.
                if matching and matching.get("result") in {
                    "FAIL",
                    "UNKNOWN",
                }:
                    rule_results.append(
                        {
                            "rule_code": "VERIFIER_PO_MATCH",
                            "outcome": matching["result"],
                            "reason": (
                                _reasons_text(matching.get("reason_codes", []))
                                or say(
                                    "RECON_PO_MATCH_FINDING",
                                    "PO matching requires review.",
                                )
                            ),
                        }
                    )

                # SAP source findings.
                if source_verdict.get("status") in {
                    "MISMATCH",
                    "NOT_FOUND",
                    "ERROR",
                }:
                    rule_results.append(
                        {
                            "rule_code": "SAP_DATA_CHECK",
                            "outcome": (
                                "FAIL"
                                if source_verdict["status"] == "MISMATCH"
                                else "UNKNOWN"
                            ),
                            "reason": (
                                "; ".join(source_verdict.get("discrepancies", []))
                                or source_verdict.get("summary", "")
                            ),
                        }
                    )

                sap_observations = context.get("sap_observations", [])

                if sap_observation and not sap_observations:
                    sap_observations = [sap_observation]

                investigation = self.reconciler.run(
                    rule_results=rule_results,
                    sap_observations=sap_observations,
                    extraction={"missing_fields": extraction.get("missing_fields", [])},
                )

                duration_ms = int((time.perf_counter() - started) * 1000)

                logger.warning(
                    "ORCH SUCCESS agent=RECONCILER file=%s "
                    "status=%s findings=%s duration_ms=%s",
                    file_name,
                    investigation.get("status"),
                    len(investigation.get("findings", [])),
                    duration_ms,
                )

                record(
                    AgentTrace(
                        agent="RECONCILER",
                        status="completed",
                        duration_ms=duration_ms,
                        summary=say(
                            "RECON_DONE",
                            "Investigation status: {status}.",
                            status=investigation.get("status"),
                        ),
                        details={
                            "finding_count": len(investigation.get("findings", [])),
                            "steps": _finding_steps(investigation.get("findings", [])),
                            "follow_up_actions": investigation.get(
                                "follow_up_actions", []
                            ),
                        },
                    )
                )

            except Exception as exc:
                logger.exception(
                    "ORCH FAILED agent=RECONCILER file=%s",
                    file_name,
                )

                investigation = {
                    "agent": "RECONCILER",
                    "status": "ERROR",
                    "recommendation": "manual_review",
                    "error_type": type(exc).__name__,
                }

                record(
                    AgentTrace(
                        agent="RECONCILER",
                        status="failed",
                        duration_ms=int((time.perf_counter() - started) * 1000),
                        summary=say(
                            "RECON_FAILED",
                            "Investigation failed: {error_type}.",
                            error_type=type(exc).__name__,
                        ),
                    )
                )

        else:
            logger.warning(
                "ORCH SKIPPED agent=RECONCILER file=%s run_extended=%s",
                file_name,
                run_extended,
            )

        # ---------------------------------------------------------
        # PLUMB
        # ---------------------------------------------------------

        if run_extended and (
            document_type == "payment_advice" or "payment_advice" in context
        ):
            payment_advice = context.get("payment_advice")
            posted_invoices = context.get("posted_invoices")

            if payment_advice is not None and posted_invoices is not None:
                logger.warning(
                    "ORCH START agent=PLUMB file=%s",
                    file_name,
                )

                started = time.perf_counter()

                try:
                    reconciliation = self.plumb.run(
                        payment_advice,
                        posted_invoices,
                    )

                    duration_ms = int((time.perf_counter() - started) * 1000)

                    logger.warning(
                        "ORCH SUCCESS agent=PLUMB file=%s "
                        "matched=%s unmatched=%s duration_ms=%s",
                        file_name,
                        reconciliation.get("matched_count", 0),
                        reconciliation.get("unmatched_count", 0),
                        duration_ms,
                    )

                    record(
                        AgentTrace(
                            agent="PLUMB",
                            status="completed",
                            duration_ms=duration_ms,
                            summary=say(
                                "PLUMB_DONE",
                                "Payment reconciliation candidates generated; "
                                "no financial state changed.",
                            ),
                            details={
                                "matched_count": reconciliation.get("matched_count", 0),
                                "unmatched_count": reconciliation.get(
                                    "unmatched_count", 0
                                ),
                            },
                        )
                    )

                except Exception as exc:
                    logger.exception(
                        "ORCH FAILED agent=PLUMB file=%s",
                        file_name,
                    )

                    reconciliation = {
                        "agent": "PLUMB",
                        "status": "ERROR",
                        "side_effects_performed": False,
                        "error_type": type(exc).__name__,
                    }

                    record(
                        AgentTrace(
                            agent="PLUMB",
                            status="failed",
                            duration_ms=int((time.perf_counter() - started) * 1000),
                            summary=say(
                                "PLUMB_FAILED",
                                "Reconciliation failed: {error_type}.",
                                error_type=type(exc).__name__,
                            ),
                        )
                    )

            else:
                reconciliation = {
                    "agent": "PLUMB",
                    "status": "INSUFFICIENT_INPUT",
                    "side_effects_performed": False,
                    "missing_inputs": [
                        name
                        for name, value in (
                            ("payment_advice", payment_advice),
                            ("posted_invoices", posted_invoices),
                        )
                        if value is None
                    ],
                }

                logger.warning(
                    "ORCH SKIPPED agent=PLUMB file=%s reason=INSUFFICIENT_INPUT",
                    file_name,
                )

        # ---------------------------------------------------------
        # FINAL VALIDATION
        # ---------------------------------------------------------

        validation["agent_trace"] = [entry.model_dump() for entry in trace]

        validation["agent_flow_duration_ms"] = int(
            (time.perf_counter() - overall_start) * 1000
        )

        if matching:
            validation["agents"]["verifier"] = {
                "status": (
                    "failed" if matching.get("status") == "ERROR" else "completed"
                ),
                "result": matching.get("result", "UNKNOWN"),
                "success": bool(matching.get("success", False)),
                "reason_codes": matching.get("reason_codes", []),
                "missing_evidence": matching.get("missing_evidence", []),
            }

        validation["matching"] = matching
        validation["investigation"] = investigation
        validation["reconciliation"] = reconciliation

        logger.warning(
            "ORCH COMPLETE file=%s agents=%s duration_ms=%s",
            file_name,
            [entry.agent for entry in trace],
            validation["agent_flow_duration_ms"],
        )

        return AgentWorkflowResult(
            classification=classification,
            extraction=extraction,
            triage=triage,
            agent_trace=trace,
            validation=validation,
            matching=matching,
            investigation=investigation,
            reconciliation=reconciliation,
        )
