from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from messages import has, say
from shared.statuses import COMPLETED, FAIL, PASS, UNKNOWN

AMOUNT_RE = re.compile(r"^\d{1,3}(,\d{3})+(\.\d+)?$|^\d+(\.\d+)?$")
DEFAULT_TOLERANCE = Decimal("0.01")
# Statuses that do not count towards the overall result.
NOT_COUNTED = {"NOT_RUN", "NOT_APPLICABLE"}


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


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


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
    """A SAP read that failed is UNKNOWN (never PASS). Reader errors carry a stable `kind`."""
    kind = getattr(exc, "kind", None) or "SAP_READ_FAILED"
    return _result(
        "UNKNOWN",
        [kind],
        ["sap_data"],
        error=str(exc) if getattr(exc, "kind", None) else type(exc).__name__,
    )


# Short phrases for the messages shown on the review screen.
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
    "DUPLICATE_INVOICE": "the invoice already exists in SAP",
    "SUPPLIER_ID_MISSING_FOR_DUPLICATE_CHECK": "the vendor number is missing",
    "INVOICE_NUMBER_MISSING_FOR_DUPLICATE_CHECK": "the invoice number is missing",
}


def _why(check: dict[str, Any]) -> str:
    codes = check.get("reason_codes") or []
    if codes:
        return "; ".join(REASON_TEXT.get(code, code) for code in codes)
    missing = check.get("missing_evidence") or []
    return "missing " + ", ".join(missing) if missing else "no reason given"


def _step(
    step: str,
    label: str,
    status: str,
    message: str,
    reasons: list[str] | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One screen step. `success` is the tick (PASS or not applicable); `ran` = the step reached a verdict."""
    return {
        "step": step,
        "label": label,
        "ran": status in {PASS, FAIL, "NOT_APPLICABLE"},
        "success": status in {PASS, "NOT_APPLICABLE"},
        "status": status,
        "message": message,
        "reason_codes": reasons or [],
        "details": details or {},
    }


def _reason_sentence(check: dict[str, Any]) -> str | None:
    """The business sentence of the first reason code that has one in the catalog."""
    for code in check.get("reason_codes") or []:
        if has(code):
            return say(code, "")
    return None


def _problem(check: dict[str, Any], failed: bool) -> str:
    """Message for a failed or not-checked step: the reason's own sentence, else the generic wrapper."""
    sentence = _reason_sentence(check)
    if sentence:
        return sentence
    if failed:
        return say("STEP_GENERIC_FAILED", "Failed: {reason}.", reason=_why(check))
    return say("STEP_GENERIC_NOT_CHECKED", "Not checked: {reason}.", reason=_why(check))


def _step_from_check(
    step: str, label: str, check: dict[str, Any], ok: str, na: str = ""
) -> dict[str, Any]:
    status = check["status"]
    if status == PASS:
        message = ok
    elif status == "NOT_APPLICABLE":
        message = na or ok
    elif status == "NOT_RUN":
        message = say("STEP_NOT_RUN", "Not run for this SAP data source.")
    else:
        message = _problem(check, status == FAIL)
    return _step(step, label, status, message, check["reason_codes"], check["details"])


class SAPReadOnlyPort(Protocol):
    """Read-only boundary. Implementations must never write to SAP.

    Optional extras the VERIFIER uses when the reader offers them:
      find_supplier_invoices(invoicing_party, reference) -> list[dict]   (duplicate check)
    and, inside the PO context: `service_lines` (line check) and `service_entry_sheets` (SES check).
    """

    def get_purchase_order_context(
        self, po_number: str, supplier_id: str | None = None
    ) -> dict[str, Any] | None: ...


class VerifierMatchingAgent:
    """VERIFIER: checks the invoice against supplied or read-only SAP evidence.

    Checks: PO header (supplier, company code, currency, amount), invoice lines against the PO service
    lines and service entry sheet status (the duplicate invoice check is disabled for now). Missing evidence is
    UNKNOWN, never PASS.
    It never approves, writes to SAP, or changes case state. Money uses Decimal.

    Output follows the shared status vocabulary: `status` = did the step run (completed), `result` =
    what the check decided (PASS | FAIL | UNKNOWN). `match_status` repeats `result` for older readers.
    """

    name = "VERIFIER"

    def __init__(self, sap_reader: SAPReadOnlyPort | None = None):
        self.sap_reader = sap_reader

    @property
    def tolerance(self) -> Decimal:
        config = getattr(self.sap_reader, "config", None)
        return _decimal(getattr(config, "amount_tolerance", None)) or DEFAULT_TOLERANCE

    # ------------------------------------------------------------------ entry point
    def run(
        self, invoice: dict[str, Any], sap_observation: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        po_number = _text(invoice.get("po_number"))
        if not po_number:
            reason = ["PO_NUMBER_MISSING"]
            # DISABLED for now (duplicate check): add "duplicate" back to this list to switch it on again.
            checks = {
                name: _result(UNKNOWN, reason, ["po_number"])
                for name in ("po", "lines", "ses")
            }
            return self._output(
                UNKNOWN,
                reason,
                ["po_number"],
                po_number,
                [],
                checks,
                po_state="no_number",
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
            ) as exc:  # noqa: BLE001 - any SAP read failure must degrade to UNKNOWN
                failure = _sap_failure(exc)
        if failure is not None:
            return self._without_context(
                po_number, failure["reason_codes"], failure["missing_evidence"], failure
            )
        if not observation and asked_reader:
            # SAP answered and has no such PO: that is a finding, not missing evidence.
            return self._without_context(
                po_number, ["PO_NOT_FOUND_IN_SAP"], [], po_state="not_found"
            )
        if not observation:
            return self._without_context(
                po_number, ["SAP_PO_CONTEXT_UNAVAILABLE"], ["read_only_sap_po_context"]
            )

        checks = {
            "po": self._check_header(invoice, observation),
            "lines": self._check_lines(invoice, observation),
            "ses": self._check_ses(invoice, observation),
            # DISABLED for now (duplicate check): the SAP search for an existing invoice is not run.
            # "duplicate": self._check_duplicate(invoice, observation),
        }
        counted = [
            c["status"] for c in checks.values() if c["status"] not in NOT_COUNTED
        ]
        result = FAIL if FAIL in counted else UNKNOWN if UNKNOWN in counted else PASS

        header = checks["po"]
        reasons = list(header["reason_codes"])
        for name in ("lines", "ses"):  # DISABLED for now: "duplicate"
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
        return self._output(result, reasons, missing, po_number, evidence, checks)

    def _without_context(
        self,
        po_number: str,
        reasons: list[str],
        missing: list[str],
        failure: dict[str, Any] | None = None,
        po_state: str = "unavailable",
    ) -> dict[str, Any]:
        # DISABLED for now (duplicate check): add "duplicate" back to this list to switch it on again.
        checks = {
            name: _result(UNKNOWN, reasons, missing) for name in ("po", "lines", "ses")
        }
        not_found = po_state == "not_found"
        checks["po"] = failure or _result(
            FAIL if not_found else UNKNOWN, reasons, missing
        )
        return self._output(
            FAIL if not_found else UNKNOWN,
            reasons,
            missing,
            po_number,
            [],
            checks,
            po_state="error" if failure else po_state,
        )

    def _output(
        self,
        result: str,
        reason_codes: list[str],
        missing: list[str],
        po_number: str,
        evidence: list[dict[str, Any]],
        checks: dict[str, dict[str, Any]],
        po_state: str = "found",
    ) -> dict[str, Any]:
        return {
            "agent": self.name,
            "status": COMPLETED,
            "result": result,
            "match_status": result,  # alias of `result` for readers not yet moved to the shared vocabulary
            "decision_class": "DETERMINISTIC",
            "reason_codes": reason_codes,
            "missing_evidence": missing,
            "recommendation": (
                "continue_to_other_checks" if result == PASS else "manual_review"
            ),
            "evidence": evidence,
            "po_number": po_number,
            # True: live SAP returned the PO. False: SAP answered and has no such PO. None: not known
            # (no PO number, no SAP source, or SAP could not be read).
            "po_found": {"found": True, "not_found": False}.get(po_state),
            "success": result == PASS,
            "checks": checks,
            "steps": self._steps(po_number, checks, po_state),
        }

    # ------------------------------------------------------------------ steps for the review screen
    def _steps(
        self, po_number: str, checks: dict[str, dict[str, Any]], po_state: str
    ) -> list[dict[str, Any]]:
        """Every screen step with a boolean `success`, in screen order. po_state: found | not_found |
        no_number | unavailable | error."""
        po, lines, ses = (checks[name] for name in ("po", "lines", "ses"))
        label = {
            # DISABLED for now: "first_approval" (the approval matrix is not connected yet).
            # "first_approval": say("STEP_LABEL_FIRST_APPROVAL", "First approval"),
            "po_lookup": say("STEP_LABEL_PO_LOOKUP", "PO lookup"),
            "po_request": say("STEP_LABEL_PO_REQUEST", "PO request"),
            "po_header": say("STEP_LABEL_PO_HEADER", "PO details"),
            "line_matching": say("STEP_LABEL_LINE_MATCHING", "G/L & matching"),
            "ses_lookup": say("STEP_LABEL_SES_LOOKUP", "SES lookup"),
            "ses_request": say("STEP_LABEL_SES_REQUEST", "SES request"),
            # DISABLED for now: "duplicate_check".
            # "duplicate_check": say("STEP_LABEL_DUPLICATE_CHECK", "Duplicate check"),
        }
        # DISABLED for now: the "first approval" step (the approval matrix is not connected yet).
        # steps = [_step("first_approval", label["first_approval"], "NOT_IMPLEMENTED",
        #                say("STEP_FIRST_APPROVAL_NOT_IMPLEMENTED", "The approval matrix is not connected yet."))]
        steps: list[dict[str, Any]] = []
        if po_state == "found":
            steps += [
                _step(
                    "po_lookup",
                    label["po_lookup"],
                    PASS,
                    say(
                        "STEP_PO_FOUND",
                        "PO {po_number} found in SAP.",
                        po_number=po_number,
                    ),
                ),
                _step(
                    "po_request",
                    label["po_request"],
                    PASS,
                    say(
                        "STEP_PO_REQUEST_NOT_NEEDED",
                        "No request to the Operations department is needed.",
                    ),
                ),
            ]
        elif po_state == "not_found":
            steps += [
                _step(
                    "po_lookup",
                    label["po_lookup"],
                    FAIL,
                    say(
                        "STEP_PO_NOT_FOUND",
                        "PO {po_number} was not found in SAP.",
                        po_number=po_number,
                    ),
                    ["PO_NOT_FOUND_IN_SAP"],
                ),
                _step(
                    "po_request",
                    label["po_request"],
                    FAIL,
                    say(
                        "STEP_PO_REQUEST_NEEDED",
                        "The PO is not in SAP: a request to the Operations department is needed.",
                    ),
                ),
            ]
        else:
            incomplete = _reason_sentence(po) or say(
                "STEP_PO_LOOKUP_INCOMPLETE",
                "PO lookup did not complete: {reason}.",
                reason=_why(po),
            )
            steps += [
                _step(
                    "po_lookup",
                    label["po_lookup"],
                    UNKNOWN,
                    incomplete,
                    po["reason_codes"],
                ),
                _step(
                    "po_request",
                    label["po_request"],
                    UNKNOWN,
                    say(
                        "STEP_PO_REQUEST_UNKNOWN",
                        "Not checked: the PO lookup did not complete.",
                    ),
                    po["reason_codes"],
                ),
            ]

        header = (
            po
            if po_state == "found"
            else _result(UNKNOWN, po["reason_codes"], po["missing_evidence"])
        )
        header_ok = say(
            "STEP_PO_HEADER_OK", "Supplier, currency and amount agree with the PO."
        )
        if header["details"].get("skipped_checks"):
            header_ok += " " + say(
                "STEP_PO_HEADER_COMPANY_SKIPPED", "Company code was not compared."
            )
        steps.append(
            _step_from_check("po_header", label["po_header"], header, header_ok)
        )

        compared = len(lines["details"].get("lines", []))
        steps.append(
            _step_from_check(
                "line_matching",
                label["line_matching"],
                lines,
                say(
                    "STEP_LINES_OK",
                    "{matched} of {total} invoice lines matched PO service lines.",
                    matched=compared,
                    total=compared,
                ),
            )
        )

        sheets = ses["details"].get("sheets", [])
        sheet = ses["details"].get("referenced") or next(
            (x["number"] for x in sheets if x.get("is_accepted")), ""
        )
        steps.append(
            _step_from_check(
                "ses_lookup",
                label["ses_lookup"],
                ses,
                say(
                    "STEP_SES_ACCEPTED",
                    "Service entry sheet {sheet} is accepted.",
                    sheet=sheet,
                ),
                say(
                    "STEP_SES_NOT_REQUIRED",
                    "No service entry sheet is required for this PO.",
                ),
            )
        )
        if ses["status"] in {PASS, "NOT_APPLICABLE"}:
            steps.append(
                _step(
                    "ses_request",
                    label["ses_request"],
                    PASS,
                    say("STEP_SES_REQUEST_NOT_NEEDED", "No request is needed."),
                )
            )
        elif ses["status"] == FAIL:
            steps.append(
                _step(
                    "ses_request",
                    label["ses_request"],
                    FAIL,
                    say(
                        "STEP_SES_REQUEST_NEEDED",
                        "A request for an accepted service entry sheet is needed.",
                    ),
                    ses["reason_codes"],
                )
            )
        else:
            steps.append(
                _step(
                    "ses_request",
                    label["ses_request"],
                    UNKNOWN,
                    _problem(ses, False),
                    ses["reason_codes"],
                )
            )

        # DISABLED for now: the "duplicate check" step.
        # existing = ", ".join(f"{x.get('supplier_invoice')}/{x.get('fiscal_year')}"
        #                      for x in duplicate["details"].get("existing", []))
        # step = _step_from_check("duplicate_check", label["duplicate_check"], duplicate,
        #                         say("STEP_DUPLICATE_NONE", "No invoice with this vendor and reference exists in SAP."))
        # if duplicate["status"] == FAIL and existing:
        #     step["message"] = say("STEP_DUPLICATE_FOUND", "Failed: the invoice already exists in SAP ({existing}).",
        #                           existing=existing)
        # steps.append(step)
        return steps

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
                    skipped.append(
                        field
                    )  # configured to be skipped when a side has no value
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
            return _result("NOT_RUN")
        po_lines = [
            line for line in observation["service_lines"] if not line.get("is_deleted")
        ]
        if not po_lines:
            return _result("UNKNOWN", ["PO_HAS_NO_SERVICE_LINES"], ["po_service_lines"])
        invoice_lines = [
            line for line in (invoice.get("line_items") or []) if isinstance(line, dict)
        ]
        if not invoice_lines:
            return _result("UNKNOWN", ["INVOICE_LINES_MISSING"], ["invoice_line_items"])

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
                row.update(result="UNKNOWN", reason="LINE_AMOUNT_MISSING")
                unknown = True
                rows.append(row)
                continue
            index, how = self._find_po_line(line, amount, po_lines, used)
            if index is None:
                row.update(result="FAIL", reason="LINE_NOT_ON_PO")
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
                    row.update(result="FAIL", reason="LINE_EXCEEDS_PO_LINE")
                    reasons.append("LINE_EXCEEDS_PO_LINE")
                else:
                    row["result"] = "PASS"
            rows.append(row)
        status = "FAIL" if reasons else "UNKNOWN" if unknown else "PASS"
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
            return _result("NOT_RUN")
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
                    "FAIL",
                    ["NO_SERVICE_ENTRY_SHEET"],
                    sheets=summary,
                    referenced=reference,
                )
            return _result("NOT_APPLICABLE", sheets=summary)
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
                    "FAIL", ["SES_NOT_FOUND"], sheets=summary, referenced=reference
                )
            if not match.get("is_accepted"):
                return _result(
                    "FAIL", ["SES_NOT_ACCEPTED"], sheets=summary, referenced=reference
                )
            return _result("PASS", sheets=summary, referenced=reference)
        if not any(s.get("is_accepted") for s in sheets):
            return _result("FAIL", ["SES_NOT_ACCEPTED"], sheets=summary)
        return _result("PASS", sheets=summary)

    # ------------------------------------------------------------------ duplicate invoice
    # DISABLED for now: not called from run() (see the commented line there).
    def _check_duplicate(
        self, invoice: dict[str, Any], observation: dict[str, Any]
    ) -> dict[str, Any]:
        finder = getattr(self.sap_reader, "find_supplier_invoices", None)
        if finder is None:
            return _result("NOT_RUN")
        party = _text(invoice.get("supplier_id")) or _text(invoice.get("vendor_number"))
        reference = _text(invoice.get("invoice_number"))
        missing = (["supplier_id"] if not party else []) + (
            ["invoice_number"] if not reference else []
        )
        if missing:
            return _result(
                "UNKNOWN",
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
                "FAIL",
                ["DUPLICATE_INVOICE"],
                existing=found,
                supplier_id=party,
                reference=reference,
            )
        return _result("PASS", existing=[], supplier_id=party, reference=reference)
