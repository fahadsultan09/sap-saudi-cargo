from __future__ import annotations

import logging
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
from shared.status import Severity, Status
from .verifier import VerifierMatchingAgent

logger = logging.getLogger("sacc_agents")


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


def _trace(result: AgentResult) -> AgentTrace:
    """Convert a uniform AgentResult into an AgentTrace."""
    return AgentTrace(
        agent=result.agent,
        status=_TRACE_STATUS[result.status],
        duration_ms=result.duration_ms,
        summary=result.reason,
        details={
            "steps": [
                {
                    "code": step.code,
                    "status": step.status.value,
                    "reason": step.reason,
                }
                for step in result.steps
            ]
        },
    )


def _held_issues(result: AgentResult) -> list[Issue]:
    """Return mandatory issues that require human intervention."""
    return [
        issue
        for step in result.steps
        if step.mandatory
        for issue in step.issues
        if issue.severity in _HOLDING
    ]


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

        try:
            classifier_result = self.classifier.run(
                file_path,
                file_name,
            )
        except Exception as exc:
            logger.exception(
                "ORCH FAILED agent=CLASSIFIER file=%s",
                file_name,
            )
            raise RuntimeError(
                say(
                    "CLASSIFIER_RUN_ABORTED",
                    "CLASSIFIER classification failed: {error_type}",
                    error_type=type(exc).__name__,
                )
            ) from exc

        logger.warning(
            "ORCH SUCCESS agent=CLASSIFIER file=%s status=%s duration_ms=%s",
            file_name,
            classifier_result.status.value,
            classifier_result.duration_ms,
        )

        record(_trace(classifier_result))

        if classifier_result.status is Status.FAILED:
            raise RuntimeError(
                say(
                    "CLASSIFIER_RUN_ABORTED",
                    "CLASSIFIER classification failed: {error_type}",
                    error_type=classifier_result.reason,
                )
            )

        classification = classifier_result.data

        # ---------------------------------------------------------
        # SCANNER
        # Extraction + finance rules + field validation
        # ---------------------------------------------------------

        logger.warning(
            "ORCH START agent=SCANNER file=%s",
            file_name,
        )

        try:
            scanner_result = self.scanner.run(
                file_path,
                classification,
            )
        except Exception as exc:
            logger.exception(
                "ORCH FAILED agent=SCANNER file=%s",
                file_name,
            )
            raise RuntimeError(
                say(
                    "SCANNER_RUN_ABORTED",
                    "SCANNER extraction failed: {error_type}",
                    error_type=type(exc).__name__,
                )
            ) from exc

        logger.warning(
            "ORCH SUCCESS agent=SCANNER file=%s status=%s duration_ms=%s",
            file_name,
            scanner_result.status.value,
            scanner_result.duration_ms,
        )

        record(_trace(scanner_result))

        extraction = scanner_result.to_dict()

        converted = scanner_result.data.get("converted") or {}
        raw_job = scanner_result.data.get("raw_job") or {}

        # ---------------------------------------------------------
        # VALIDATION
        # Scanner findings are the source of finance validation.
        # ---------------------------------------------------------

        held = _held_issues(scanner_result)

        blocking: list[str] = [issue.code for issue in held]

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

        if not invoice_fields.get("total_amount"):
            invoice_fields["total_amount"] = invoice_fields.get("gross_amount") or ""

        if not invoice_fields.get("line_items"):
            invoice_fields["line_items"] = converted.get("line_items") or []

        document_type = classification.get("document_type")
        sap_observation = context.get("sap_observation")

        # ---------------------------------------------------------
        # VERIFIER
        # ---------------------------------------------------------

        if run_extended and (
            document_type in {"invoice", "credit_note"} or "invoice_fields" in context
        ):
            logger.warning(
                "ORCH START agent=VERIFIER file=%s",
                file_name,
            )

            started = time.perf_counter()

            try:
                matching = self.verifier.run(
                    invoice_fields,
                    sap_observation,
                ).data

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

                for name in ("lines", "ses"):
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

                validation["checks"]["vendor"] = (
                    {
                        "MATCH": "PASS",
                        "MISMATCH": "FAIL",
                    }.get(supplier.get("result"), "UNKNOWN")
                    if supplier
                    else "UNKNOWN"
                )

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
                            "finding_count": len(investigation.get("findings", []))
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
