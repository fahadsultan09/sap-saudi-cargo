"""SCANNER (LENS): extracts invoice fields, then runs the header, line and business checks.

Extraction is engine-agnostic: the engine comes from triage.extraction.get_engine(), and every
result is checked against the pipeline contract. After a valid extraction the SCANNER runs the
steps shown in the UI:
  - header fields and line items, with the values read and what SAP says about each header field
  - net amount, gross amount (arithmetic)
  - vendor validation, duplicate check, bank validation (SAP, through the injected reader)
  - ZATCA compliance (applicability from the supplier country)

The document re-check (LENS) searches the extracted text for PO references and records each one
with its evidence. VERIFIER validates the PO. The scanner reads the PO header only to flag the
header fields (found, company code, currency); that lookup changes no verdict.

Each step has its own status (common Status constants). The agent status is derived from its
mandatory steps. run() never raises: every outcome comes back as an AgentResult.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

from messages import say
from shared.status import COMPLETED, job_state  # engine job status, not an agent status

from triage.checks import (
    FAIL,
    PASS,
    NOT_CHECKED,
    CheckResult,
    _dec,
    check_arithmetic,
    check_bank,
    check_duplicate,
    check_vendor,
    check_zatca,
    normalize_iban,
)
from triage.extraction import (
    ContractError,
    ExtractionError,
    get_engine,
    validate_contract,
)

from .finance_rules import FinanceFindings, evaluate_finance_rules
from .source_check import _same_name
from .result import AgentResult, Issue, Step, build_result, derive_status, make_step
from shared.status import Severity, Status

logger = logging.getLogger("sacc_agents")

AGENT = "SCANNER"
EXTRACTABLE = frozenset({"invoice", "credit_note"})
ALLOWED_SUFFIXES = frozenset(
    {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}
)  # confirm
MAX_FILE_BYTES = 20 * 1024 * 1024  # confirm
DEFAULT_TIMEOUT_S = 120.0
MAX_REASON_CHARS = 2000

# Engine calls run on worker threads so a hung engine can be abandoned after the timeout.
_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="scanner")


# ---- per-step outcomes and their common status -----------------------------------------------
class ExtractionOutcome(StrEnum):
    EXTRACTED = "EXTRACTED"
    NOT_INVOICE = "NOT_INVOICE"
    INPUT_REJECTED = "INPUT_REJECTED"
    ENGINE_TIMEOUT = "ENGINE_TIMEOUT"
    ENGINE_ERROR = "ENGINE_ERROR"
    JOB_FAILED = "JOB_FAILED"
    BAD_FORMAT = "BAD_FORMAT"
    CONVERSION_ERROR = "CONVERSION_ERROR"


EXTRACTION_STATUS: dict[StrEnum, Status] = {
    ExtractionOutcome.EXTRACTED: Status.SUCCESS,
    ExtractionOutcome.NOT_INVOICE: Status.SKIPPED,
    ExtractionOutcome.INPUT_REJECTED: Status.FAILED,
    ExtractionOutcome.ENGINE_TIMEOUT: Status.FAILED,
    ExtractionOutcome.ENGINE_ERROR: Status.FAILED,
    ExtractionOutcome.JOB_FAILED: Status.FAILED,
    ExtractionOutcome.BAD_FORMAT: Status.FAILED,
    ExtractionOutcome.CONVERSION_ERROR: Status.FAILED,
}


class HeaderOutcome(StrEnum):
    READ = "READ"  # required fields present; review flags may still be set
    INCOMPLETE = "INCOMPLETE"  # a required field is missing
    CONFIDENCE_HOLD = (
        "CONFIDENCE_HOLD"  # overall confidence below threshold: a person decides
    )
    RULES_ERROR = "RULES_ERROR"  # the finance rules could not run


HEADER_STATUS: dict[StrEnum, Status] = {
    HeaderOutcome.READ: Status.SUCCESS,
    HeaderOutcome.INCOMPLETE: Status.FAILED,
    HeaderOutcome.CONFIDENCE_HOLD: Status.WAITING,
    HeaderOutcome.RULES_ERROR: Status.FAILED,
}


class LineOutcome(StrEnum):
    READ = "READ"
    NO_LINES = "NO_LINES"  # the finance rules require line items on every invoice


LINE_STATUS: dict[StrEnum, Status] = {
    LineOutcome.READ: Status.SUCCESS,
    LineOutcome.NO_LINES: Status.FAILED,
}


class CheckOutcome(StrEnum):
    PASSED = "PASSED"
    WARNING = "WARNING"  # passed with something to look at: does not block
    FAILED = "FAILED"
    NOT_CHECKED = "NOT_CHECKED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


CHECK_STATUS: dict[StrEnum, Status] = {
    CheckOutcome.PASSED: Status.SUCCESS,
    CheckOutcome.WARNING: Status.SUCCESS,
    CheckOutcome.FAILED: Status.FAILED,
    CheckOutcome.NOT_CHECKED: Status.SKIPPED,  # not checked: shown, does not block
    CheckOutcome.NOT_APPLICABLE: Status.SKIPPED,
}
CHECK_OUTCOME_BY_VERDICT: dict[str, CheckOutcome] = {
    "PASS": CheckOutcome.PASSED,
    "WARNING": CheckOutcome.WARNING,
    "FAIL": CheckOutcome.FAILED,
    "NOT_CHECKED": CheckOutcome.NOT_CHECKED,
    "NOT_APPLICABLE": CheckOutcome.NOT_APPLICABLE,
}


class DuplicateOutcome(StrEnum):
    CLEAR = "CLEAR"
    POSSIBLE_DUPLICATE = "POSSIBLE_DUPLICATE"  # a person decides: not a hard fail
    NOT_CHECKED = "NOT_CHECKED"


DUPLICATE_STATUS: dict[StrEnum, Status] = {
    DuplicateOutcome.CLEAR: Status.SUCCESS,
    DuplicateOutcome.POSSIBLE_DUPLICATE: Status.WAITING,
    DuplicateOutcome.NOT_CHECKED: Status.SKIPPED,
}
DUPLICATE_BY_VERDICT: dict[str, DuplicateOutcome] = {
    "PASS": DuplicateOutcome.CLEAR,
    "FAIL": DuplicateOutcome.POSSIBLE_DUPLICATE,
    "NOT_CHECKED": DuplicateOutcome.NOT_CHECKED,
}


class DependencyOutcome(StrEnum):
    NOT_RUN = "NOT_RUN"  # an earlier step failed, so this one did not run


NOT_RUN_STATUS: dict[StrEnum, Status] = {DependencyOutcome.NOT_RUN: Status.SKIPPED}

# (code, label, business check name, detail panel the UI opens)
CHECK_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("NET_AMOUNT", "Net amount", "net_amount", "line_total"),
    ("GROSS_AMOUNT", "Gross amount", "gross_amount", "gross_total"),
    ("VENDOR_VALIDATION", "Vendor validation", "vendor", "vendor_details"),
    ("DUPLICATE_CHECK", "Duplicate check", "duplicate", "duplicate"),
    ("BANK_VALIDATION", "Bank validation", "bank", "bank_details"),
    ("ZATCA", "ZATCA compliance", "zatca", "zatca"),
)


class RecheckOutcome(StrEnum):
    REFERENCE_FOUND = "REFERENCE_FOUND"  # VERIFIER validates it in SAP
    NOT_FOUND = "NOT_FOUND"  # nothing found; VERIFIER runs candidate search


# Both outcomes are a completed check: the re-check itself never blocks.
RECHECK_STATUS: dict[StrEnum, Status] = {
    RecheckOutcome.REFERENCE_FOUND: Status.SUCCESS,
    RecheckOutcome.NOT_FOUND: Status.SUCCESS,
}

# A labelled PO number ("PO 4500001234", "Order No: 4500001234", "Buyer reference 4500001234").
PO_LABEL_RE = re.compile(
    r"(?:purchase\s*order|p\.?\s*o\.?|order\s*(?:no\.?|number)|buyer\s*reference)\s*[:#.\-]?\s*(\d{6,12})",
    re.IGNORECASE,
)
# SAP purchasing documents are 10 digits starting with 45 in this system.
SAP_PO_RE = re.compile(r"(?<!\d)(45\d{8})(?!\d)")


def _po_references(converted: Mapping[str, Any]) -> list[dict[str, Any]]:
    """PO references found in the extracted text, one entry per value, with where they were found."""
    found: dict[str, dict[str, Any]] = {}
    for source in ("detailed_extraction", "classification_extraction"):
        for entity in converted.get(source, []) or []:
            if not isinstance(entity, Mapping):
                continue
            text = next(
                (
                    str(entity[key]).strip()
                    for key in ("stringValue", "rawValue")
                    if entity.get(key) not in (None, "")
                    and not isinstance(entity.get(key), bool)
                ),
                "",
            )
            if not text:
                continue
            values = set(SAP_PO_RE.findall(text)) | set(PO_LABEL_RE.findall(text))
            for value in sorted(values):
                found.setdefault(
                    value,
                    {
                        "value": value,
                        "page": entity.get("page", "?"),
                        "field": str(entity.get("name", "")),
                        "method": "extracted_text",
                    },
                )
    return list(found.values())


# ---- step data shown in the UI: what was read, and what SAP says about it -----------------------
HEADER_KEYS = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "supplier_id",
    "company_code",
    "currency",
    "total_amount",
    "po_number",
    "company_name",
    "net_amount",
    "tax_amount",
)
# Without these the Header fields step shows FAILED. It is not mandatory: AP Core enforces them.
HEADER_REQUIRED = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "currency",
    "total_amount",
)


def _text(value: Any) -> str:
    return str(value if value is not None else "").strip()


def _mask(value: Any) -> str:
    text = "".join(_text(value).split())
    return f"{text[:4]}****{text[-4:]}" if len(text) > 8 else text


def _bare_po(value: Any) -> str:
    """The PO number without its label ("PO 4500001234" -> "4500001234")."""
    text = _text(value)
    found = SAP_PO_RE.search(text) or PO_LABEL_RE.search(text)
    return found.group(1) if found else text


def _flag(checked: bool, ok: bool | None, note: str, sap_value: Any = None) -> dict[str, Any]:
    return {
        "sap_checked": checked,
        "sap_ok": ok if checked else None,
        "sap_value": sap_value if checked else None,
        "note": note,
    }


def _header_data(
    original: Mapping[str, Any], src: Mapping[str, Any], facts: Mapping[str, Any]
) -> dict[str, Any]:
    """Header values with, per field, where the value came from and what SAP says about it."""
    vendor, po, invoices = facts.get("vendor"), facts.get("po"), facts.get("invoices")
    values: dict[str, Any] = {k: _text(original.get(k)) for k in HEADER_KEYS}
    values["po_number"] = _bare_po(values["po_number"])
    sources: dict[str, str | None] = {
        k: "INVOICE" if values[k] else None for k in HEADER_KEYS
    }
    printed_id = _text(original.get("vendor_number") or original.get("supplier_id"))
    values["supplier_id"] = printed_id
    sources["supplier_id"] = "INVOICE" if printed_id else None
    if vendor:
        values["supplier_id"] = vendor["vendor_id"]
        if not printed_id:
            sources["supplier_id"] = "SAP"
    elif not printed_id and src.get("supplier_id"):
        values["supplier_id"], sources["supplier_id"] = _text(src["supplier_id"]), "SAP"
    if not values["company_code"] and po and po.get("company_code"):
        values["company_code"], sources["company_code"] = po["company_code"], "SAP"

    checks = {
        k: _flag(False, None, "Not compared with SAP at this stage") for k in HEADER_KEYS
    }
    if facts.get("vendor_checked"):
        found = bool(vendor)
        checks["supplier_id"] = _flag(
            True,
            found and not facts.get("vendor_failed"),
            "Supplier found in SAP" if found else "Supplier not found in SAP",
            vendor["vendor_id"] if vendor else None,
        )
        if vendor and values["supplier_name"]:
            same = _same_name(values["supplier_name"], vendor.get("name", ""))
            checks["supplier_name"] = _flag(
                True,
                same,
                "Name matches SAP" if same else "Name differs from SAP",
                vendor.get("name"),
            )
    if invoices is not None:
        checks["invoice_number"] = _flag(
            True,
            not invoices,
            "Not already booked in SAP" if not invoices else "Already booked in SAP",
        )
    if facts.get("po_checked"):
        found = bool(po) and not po.get("po_deleted")
        checks["po_number"] = _flag(
            True,
            found,
            "PO found in SAP" if found else ("PO is deleted in SAP" if po else "PO not found in SAP"),
            po.get("po_number") if po else None,
        )
    if po:
        for key, label in (("company_code", "Company code"), ("currency", "Currency")):
            sap_value = _text(po.get(key))
            if not (sap_value and values[key]):
                continue
            if sources[key] == "SAP":
                checks[key] = _flag(True, True, f"{label} taken from the PO", sap_value)
                continue
            same = values[key].upper() == sap_value.upper()
            checks[key] = _flag(
                True,
                same,
                f"{label} matches the PO" if same else f"{label} differs from the PO",
                sap_value,
            )

    return {
        "values": values,
        "fields": {
            k: {
                "value": values[k],
                "filled": bool(values[k]),
                "source": sources[k],
                **checks[k],
            }
            for k in HEADER_KEYS
        },
        "missing": [k for k in HEADER_KEYS if not values[k]],
        "sap": {
            "vendor_found": bool(vendor) if facts.get("vendor_checked") else None,
            "po_found": bool(po) if facts.get("po_checked") else None,
            "invoice_already_in_sap": None if invoices is None else bool(invoices),
        },
    }


def _check_data(
    name: str, converted: Mapping[str, Any], facts: Mapping[str, Any], verdict: str
) -> dict[str, Any]:
    """The figures behind one business check, for its "See ..." panel."""
    src = converted.get("invoice_source") or {}
    currency = _text(src.get("currency"))
    net, tax, gross = (_dec(src.get(k)) for k in ("net_amount", "tax_amount", "total_amount"))
    matches = {"PASS": True, "FAIL": False}.get(verdict)
    number = lambda value: None if value is None else str(value)  # noqa: E731
    vendor = facts.get("vendor")

    if name == "net_amount":
        lines = converted.get("line_items") or []
        amounts = [_dec(li.get("total_amount")) for li in lines]
        total = sum(amounts) if amounts and None not in amounts else None
        return {
            "currency": currency,
            "lines": [
                {
                    "line": i,
                    "description": _text(li.get("description")),
                    "amount": number(amount),
                }
                for i, (li, amount) in enumerate(zip(lines, amounts), start=1)
            ],
            "lines_total": number(total),
            "net_amount": number(net),
            "difference": number(None if total is None or net is None else total - net),
            "matches": matches,
        }
    if name == "gross_amount":
        expected = None if net is None or tax is None else net + tax
        return {
            "currency": currency,
            "net_amount": number(net),
            "tax_amount": number(tax),
            "net_plus_tax": number(expected),
            "gross_amount": number(gross),
            "difference": number(None if expected is None or gross is None else expected - gross),
            "matches": matches,
        }

    if name == "vendor":
        tax_id = _text((converted.get("tax_ids") or {}).get("supplier_vat_number"))
        printed_id = _text(facts.get("printed_id"))
        rows = []
        if vendor:
            sap_tax = vendor.get("tax_ids") or []
            for field, label, invoice_value, sap_value, same in (
                (
                    "vendor_id",
                    "Supplier number",
                    printed_id,
                    vendor["vendor_id"],
                    printed_id.lstrip("0") == vendor["vendor_id"].lstrip("0"),
                ),
                (
                    "name",
                    "Supplier name",
                    _text(src.get("supplier_name")),
                    _text(vendor.get("name")),
                    _same_name(_text(src.get("supplier_name")), _text(vendor.get("name"))),
                ),
                (
                    "tax_id",
                    "Tax number",
                    tax_id,
                    ", ".join(sap_tax),
                    "".join(tax_id.split()) in {"".join(t.split()) for t in sap_tax},
                ),
            ):
                rows.append(
                    {
                        "field": field,
                        "label": label,
                        "invoice": invoice_value,
                        "sap": sap_value,
                        # None: one side is empty, so there is nothing to compare.
                        "match": same if invoice_value and sap_value else None,
                    }
                )
        return {
            "fetched_from_sap": bool(facts.get("vendor_checked")),
            "vendor_found": bool(vendor) if facts.get("vendor_checked") else None,
            "vendor_id": vendor["vendor_id"] if vendor else None,
            "country": vendor.get("country") if vendor else None,
            "blocked_for_posting": vendor.get("posting_block") if vendor else None,
            "deleted_in_sap": vendor.get("is_deleted") if vendor else None,
            "comparisons": rows,
        }

    if name == "bank":
        accounts = facts.get("accounts")
        iban = normalize_iban((converted.get("bank_details") or {}).get("iban"))
        return {
            "fetched_from_sap": accounts is not None,
            "invoice_iban": _mask(iban),
            "sap_accounts": [
                {
                    "bank_key": a.get("bank_key"),
                    "account": _mask(a.get("account")),
                    "iban": _mask(a.get("iban")),
                }
                for a in accounts or []
            ],
            "matches": matches,
        }
    if name == "duplicate":
        invoices = facts.get("invoices")
        return {
            "fetched_from_sap": invoices is not None,
            "supplier_id": vendor["vendor_id"] if vendor else None,
            "invoice_number": _text(src.get("invoice_number")),
            "already_in_sap": None if invoices is None else bool(invoices),
            "sap_documents": list(invoices or []),
        }
    if name == "zatca":
        country = _text(vendor.get("country") if vendor else "")
        return {
            "fetched_from_sap": bool(country),
            "supplier_country": country or None,
            "applicable": country == "SA" if country else None,
        }
    return {}


def _empty_converted() -> dict[str, Any]:
    return {
        "invoice_source": {},
        "field_locations": {},
        "line_items": [],
        "classification_extraction": [],
        "detailed_extraction": [],
        "bank_details": {},
        "tax_ids": {},
    }


def _ms_since(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _step(
    *,
    code: str,
    label: str,
    outcome: StrEnum,
    status_map: Mapping[StrEnum, Status],
    mandatory: bool,
    reason: str,
    detail_ref: str | None = None,
    detail: Mapping[str, Any] | None = None,
) -> Step:
    """Build a step and attach the issue its status implies (BLOCKING for a failed mandatory step,
    DECISION for a waiting one)."""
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


def _not_run_steps(reason: str) -> tuple[Step, ...]:
    """Steps that depend on an extraction that did not complete. Shown as SKIPPED, never SUCCESS."""
    steps = [
        ("HEADER_FIELDS", "Header fields", "fields"),
        ("LINE_ITEMS", "Line items", "lines"),
    ]
    steps += [(code, label, ref) for code, label, _, ref in CHECK_SPECS]
    return tuple(
        _step(
            code=code,
            label=label,
            outcome=DependencyOutcome.NOT_RUN,
            status_map=NOT_RUN_STATUS,
            mandatory=True,
            reason=reason,
            detail_ref=ref,
        )
        for code, label, ref in steps
    )


def _join(steps: tuple[Step, ...] | list[Step]) -> str:
    return "; ".join(f"{s.label}: {s.reason}" for s in steps)


@dataclass(frozen=True)
class SupplierResolution:
    """verdict: PASS, WARNING, FAIL, or NOT_CHECKED (a person has to decide)."""

    verdict: str
    message: str
    supplier_id: str = ""  # set only when the supplier is accepted
    method: str = ""  # SUPPLIER_ID, VAT, IBAN or NAME


def _resolve_supplier(
    reader: Any,
    src: Mapping[str, Any],
    bank: Mapping[str, Any],
    tax_ids: Mapping[str, Any],
) -> SupplierResolution:
    """Find and confirm the SAP supplier of an invoice.

    The first of these that is on the invoice and finds someone decides: supplier ID,
    VAT number, IBAN / bank account, then name and address. A VAT number only finds a
    candidate: the IBAN and name confirm it. SAP errors are raised.
    """
    number = _text(src.get("vendor_number") or src.get("supplier_id"))
    name = _text(src.get("supplier_name"))
    vat = _text(tax_ids.get("supplier_vat_number"))
    iban = "".join(_text(bank.get("iban")).split()).upper()
    account, bank_key = _text(bank.get("bank_account")), _text(bank.get("bank_key"))
    read_master = getattr(reader, "get_vendor_master", None) or reader.get_vendor

    def lookup(method: str, *args: Any, **kwargs: Any) -> list[str]:
        find = getattr(reader, method, None)
        return list(find(*args, **kwargs)) if callable(find) else []

    def iban_belongs(supplier_id: str) -> bool | None:
        """None when there is nothing to compare."""
        if not iban:
            return None
        known = {
            "".join(_text(a.get("iban")).split()).upper()
            for a in reader.get_vendor_bank_accounts(supplier_id) or []
        } - {""}
        return iban in known if known else None

    def review(message: str) -> SupplierResolution:
        return SupplierResolution("NOT_CHECKED", message)

    def several(found_by: str, ids: list[str]) -> SupplierResolution:
        return review(
            say(
                "SCANNER_SUPPLIER_MULTIPLE",
                "Several suppliers match the {found_by}: {suppliers}. Select the correct one.",
                found_by=found_by,
                suppliers=", ".join(ids),
            )
        )

    def accept(
        master: Mapping[str, Any], method: str, verdict: str, message: str
    ) -> SupplierResolution:
        supplier_id = _text(master.get("vendor_id"))
        if any(master.get(k) for k in ("is_deleted", "posting_block", "purchasing_block")):
            return review(
                say(
                    "SCANNER_SUPPLIER_BLOCKED",
                    "Supplier {supplier} is blocked or marked for deletion in SAP.",
                    supplier=supplier_id,
                )
            )
        return SupplierResolution(verdict, message, supplier_id, method)

    def wrong_iban(supplier_id: str) -> SupplierResolution:
        return SupplierResolution(
            "FAIL",
            say(
                "SCANNER_SUPPLIER_IBAN_MISMATCH",
                "The IBAN on the invoice is not registered to supplier {supplier}.",
                supplier=supplier_id,
            ),
        )

    # 1. Supplier ID printed on the invoice. It is never swapped for another supplier.
    if number:
        master = read_master(number)
        if not master:
            return SupplierResolution(
                "FAIL",
                say(
                    "SCANNER_SUPPLIER_ID_UNKNOWN",
                    "Supplier ID {supplier} on the invoice does not exist in SAP.",
                    supplier=number,
                ),
            )
        supplier_id = _text(master.get("vendor_id"))
        confirmed = iban_belongs(supplier_id)
        if confirmed is False:
            return wrong_iban(supplier_id)
        if confirmed:
            return accept(
                master,
                "SUPPLIER_ID",
                "PASS",
                say(
                    "SCANNER_SUPPLIER_CONFIRMED",
                    "Supplier {supplier} confirmed in SAP.",
                    supplier=supplier_id,
                ),
            )
        if not name:
            return review(
                say(
                    "SCANNER_SUPPLIER_UNCONFIRMED",
                    "Supplier {supplier} could not be confirmed by bank account or name.",
                    supplier=supplier_id,
                )
            )
        if not _same_name(name, _text(master.get("name"))):
            return SupplierResolution(
                "FAIL",
                say(
                    "SCANNER_SUPPLIER_NAME_MISMATCH",
                    "Supplier number {vendor_id} belongs to {sap_name} in SAP, not to the supplier on the invoice.",
                    vendor_id=supplier_id,
                    sap_name=_text(master.get("name")),
                ),
            )
        return accept(
            master,
            "SUPPLIER_ID",
            "WARNING",
            say(
                "SCANNER_SUPPLIER_NAME_ONLY",
                "Supplier {supplier} matches by name, but the bank account could not be verified.",
                supplier=supplier_id,
            ),
        )

    # 2. VAT registration number.
    if vat:
        ids = lookup("find_vendors_by_tax_id", vat)
        if len(ids) > 1:
            return several("VAT number", ids)
        master = read_master(ids[0]) if ids else None
        if master:
            supplier_id = _text(master.get("vendor_id"))
            confirmed = iban_belongs(supplier_id)
            if confirmed is False:
                return wrong_iban(supplier_id)
            same = _same_name(name, _text(master.get("name")))
            if confirmed and same:
                return accept(
                    master,
                    "VAT",
                    "PASS",
                    say(
                        "SCANNER_SUPPLIER_CONFIRMED",
                        "Supplier {supplier} confirmed in SAP.",
                        supplier=supplier_id,
                    ),
                )
            if confirmed:
                return accept(
                    master,
                    "VAT",
                    "WARNING",
                    say(
                        "SCANNER_SUPPLIER_NAME_DIFFERS",
                        "Supplier {supplier} was found, but the name on the invoice differs from SAP.",
                        supplier=supplier_id,
                    ),
                )
            if same:
                return accept(
                    master,
                    "VAT",
                    "WARNING",
                    say(
                        "SCANNER_SUPPLIER_NAME_ONLY",
                        "Supplier {supplier} matches by name, but the bank account could not be verified.",
                        supplier=supplier_id,
                    ),
                )
            return review(
                say(
                    "SCANNER_SUPPLIER_UNCONFIRMED",
                    "Supplier {supplier} could not be confirmed by bank account or name.",
                    supplier=supplier_id,
                )
            )

    # 3. IBAN, or bank account and bank key.
    if iban or (account and bank_key):
        ids = lookup("find_vendors_by_bank", iban=iban, account=account, bank_key=bank_key)
        if len(ids) > 1:
            return several("bank account", ids)
        master = read_master(ids[0]) if ids else None
        if master:
            supplier_id = _text(master.get("vendor_id"))
            if _same_name(name, _text(master.get("name"))):
                return accept(
                    master,
                    "IBAN",
                    "PASS",
                    say(
                        "SCANNER_SUPPLIER_CONFIRMED",
                        "Supplier {supplier} confirmed in SAP.",
                        supplier=supplier_id,
                    ),
                )
            return accept(
                master,
                "IBAN",
                "WARNING",
                say(
                    "SCANNER_SUPPLIER_NAME_DIFFERS",
                    "Supplier {supplier} was found, but the name on the invoice differs from SAP.",
                    supplier=supplier_id,
                ),
            )

    # 4. Name pattern, narrowed by address when SAP has one that appears on the invoice.
    if name:
        printed = " ".join(_text(tax_ids.get("supplier_address")).casefold().split())

        def address_matches(candidate: Mapping[str, Any]) -> bool:
            return any(
                part and part in printed
                for part in (
                    " ".join(_text(candidate.get(k)).casefold().split())
                    for k in ("street", "city")
                )
            )

        candidates = [
            c
            for c in lookup("list_vendor_names")
            if _same_name(name, _text(c.get("name")))
        ]
        candidates = [c for c in candidates if address_matches(c)] or candidates
        if len(candidates) > 1:
            return several("supplier name", [_text(c["vendor_id"]) for c in candidates])
        master = read_master(candidates[0]["vendor_id"]) if candidates else None
        if master:
            return accept(
                master,
                "NAME",
                "WARNING",
                say(
                    "SCANNER_SUPPLIER_BY_NAME",
                    "Supplier {supplier} was matched by name and address only. Please verify it.",
                    supplier=_text(master.get("vendor_id")),
                )
                if address_matches(candidates[0])
                else say(
                    "SCANNER_SUPPLIER_BY_NAME_NO_ADDRESS",
                    "Supplier {supplier} was matched by name only; the address was not confirmed. Please verify it.",
                    supplier=_text(master.get("vendor_id")),
                ),
            )

    return review(
        say(
            "SCANNER_SUPPLIER_NOT_FOUND",
            "No supplier in SAP matches the details on this invoice.",
        )
    )


class ScannerExtractionAgent:
    name = AGENT

    def __init__(
        self,
        client: Any | None = None,
        *,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        sap_reader: Any | None = None,
    ):
        self._client = client
        self._timeout_s = timeout_s
        self._sap = sap_reader

    def _engine(self) -> Any:
        if self._client is None:
            self._client = get_engine()
        return self._client

    # ---- entry point ----------------------------------------------------------------------
    def run(
        self, file_path: str | Path, classification: Mapping[str, Any]
    ) -> AgentResult:
        started = time.perf_counter()
        path = Path(file_path)
        kind = str(classification.get("document_type") or "other").strip().lower()
        logger.info(
            "SCANNER | stage=RUN | event=started | file=%s | document_type=%s | timeout_s=%s",
            path.name,
            kind,
            self._timeout_s,
        )
        if kind not in EXTRACTABLE:
            logger.info(
                "SCANNER | stage=RUN | event=skipped | file=%s | reason=unsupported_document_type | document_type=%s",
                path.name,
                kind,
            )
            reason = say(
                "SCANNER_SKIPPED_NOT_INVOICE",
                "CLASSIFIER classified document as {kind}; SCANNER only processes invoices and credit notes.",
                kind=kind,
            )
            step = _step(
                code="EXTRACTION",
                label="Extraction",
                outcome=ExtractionOutcome.NOT_INVOICE,
                status_map=EXTRACTION_STATUS,
                mandatory=True,
                reason=reason,
            )
            return self._finish((step,), started)

        logger.info(
            "SCANNER | stage=INPUT_VALIDATION | event=started | file=%s", path.name
        )
        problem = self._input_problem(path)
        if problem:
            logger.warning(
                "SCANNER | stage=INPUT_VALIDATION | event=rejected | file=%s | reason=%s",
                path.name,
                problem,
            )
            return self._failed_extraction(
                ExtractionOutcome.INPUT_REJECTED, problem, started
            )

        logger.info(
            "SCANNER | stage=INPUT_VALIDATION | event=completed | file=%s", path.name
        )
        engine_started = time.perf_counter()
        try:
            engine = self._engine()
            engine_name = getattr(engine, "name", type(engine).__name__)
            logger.info(
                "SCANNER | stage=ENGINE_UPLOAD | event=started | file=%s | engine=%s",
                path.name,
                engine_name,
            )
            future = _EXECUTOR.submit(engine.upload_and_process, file_path=str(path))
            job = self._as_job(future.result(timeout=self._timeout_s))
            logger.info(
                "SCANNER | stage=ENGINE_UPLOAD | event=completed | file=%s | engine=%s | duration_ms=%d",
                path.name,
                engine_name,
                _ms_since(engine_started),
            )
        except FutureTimeout:
            logger.error(
                "SCANNER | stage=ENGINE_UPLOAD | event=timeout | file=%s | timeout_s=%s | duration_ms=%d",
                path.name,
                self._timeout_s,
                _ms_since(engine_started),
            )
            return self._failed_extraction(
                ExtractionOutcome.ENGINE_TIMEOUT,
                say(
                    "SCANNER_TIMEOUT",
                    "Document AI did not finish within {seconds} seconds.",
                    seconds=f"{self._timeout_s:g}",
                ),
                started,
            )
        except ExtractionError:
            logger.exception(
                "SCANNER | stage=ENGINE_UPLOAD | event=extraction_error | file=%s | duration_ms=%d",
                path.name,
                _ms_since(engine_started),
            )
            return self._failed_extraction(
                ExtractionOutcome.ENGINE_ERROR,
                say(
                    "SCANNER_ENGINE_FAILED",
                    "Extraction engine could not process the document.",
                ),
                started,
            )
        except Exception:
            logger.exception(
                "SCANNER | stage=ENGINE_UPLOAD | event=failed | file=%s | duration_ms=%d",
                path.name,
                _ms_since(engine_started),
            )
            return self._failed_extraction(
                ExtractionOutcome.ENGINE_ERROR,
                say("SCANNER_ENGINE_ERROR", "Extraction engine error."),
                started,
            )
        logger.info(
            "SCANNER | stage=ENGINE_JOB | event=received | file=%s | job_id=%s | raw_status=%s",
            path.name,
            job.get("id"),
            job.get("status"),
        )
        job_status = job_state(job.get("status"))
        raw_job = {
            "id": job.get("id"),
            "status": job_status,
            "engine": job.get("engine") or engine.name,
        }
        logger.info(
            "SCANNER | stage=ENGINE_JOB | event=normalized | file=%s | job_id=%s | status=%s | engine=%s",
            path.name,
            raw_job.get("id"),
            job_status,
            raw_job.get("engine"),
        )
        if job_status != COMPLETED:
            logger.error(
                "SCANNER | stage=ENGINE_JOB | event=not_completed | file=%s | job_id=%s | status=%s",
                path.name,
                raw_job.get("id"),
                job.get("status"),
            )
            return self._failed_extraction(
                ExtractionOutcome.JOB_FAILED,
                say(
                    "SCANNER_JOB_STATUS",
                    "Document AI job ended with status {status}.",
                    status=job.get("status"),
                ),
                started,
                raw_job=raw_job,
            )

        conversion_started = time.perf_counter()
        try:
            logger.info(
                "SCANNER | stage=CONVERSION | event=started | file=%s | job_id=%s",
                path.name,
                raw_job.get("id"),
            )
            converted = engine.convert_results(job)
            logger.info(
                "SCANNER | stage=CONVERSION | event=completed | file=%s | duration_ms=%d | line_items=%d | detailed_entities=%d | classification_entities=%d",
                path.name,
                _ms_since(conversion_started),
                (
                    len(converted.get("line_items", []) or [])
                    if isinstance(converted, Mapping)
                    else -1
                ),
                (
                    len(converted.get("detailed_extraction", []) or [])
                    if isinstance(converted, Mapping)
                    else -1
                ),
                (
                    len(converted.get("classification_extraction", []) or [])
                    if isinstance(converted, Mapping)
                    else -1
                ),
            )
            contract_started = time.perf_counter()
            logger.info(
                "SCANNER | stage=CONTRACT_VALIDATION | event=started | file=%s",
                path.name,
            )
            validate_contract(converted, strict=True)
            logger.info(
                "SCANNER | stage=CONTRACT_VALIDATION | event=passed | file=%s | duration_ms=%d",
                path.name,
                _ms_since(contract_started),
            )
        except ContractError as exc:
            logger.exception(
                "SCANNER | stage=CONTRACT_VALIDATION | event=failed | file=%s | duration_ms=%d",
                path.name,
                _ms_since(conversion_started),
            )

            return self._failed_extraction(
                ExtractionOutcome.BAD_FORMAT,
                say(
                    "SCANNER_BAD_FORMAT",
                    "Extraction result did not match the pipeline format.",
                ),
                started,
                raw_job=raw_job,
            )
        except Exception:
            logger.exception(
                "SCANNER | stage=CONVERSION | event=failed | file=%s | duration_ms=%d",
                path.name,
                _ms_since(conversion_started),
            )
            return self._failed_extraction(
                ExtractionOutcome.CONVERSION_ERROR,
                say("SCANNER_CONVERSION_ERROR", "Result conversion error."),
                started,
                raw_job=raw_job,
            )

        return self._from_converted(
            converted, raw_job, started, classification, path.name
        )

    # ---- steps after a valid extraction ---------------------------------------------------
    def _from_converted(
        self,
        converted: Mapping[str, Any],
        raw_job: dict[str, Any],
        started: float,
        classification: Mapping[str, Any],
        file_name: str,
    ) -> AgentResult:
        # Work on a copy, so SAP lookups can record the resolved supplier in invoice_source.
        src = dict(converted.get("invoice_source") or {})
        converted = {**converted, "invoice_source": src}

        logger.info(
            "SCANNER | stage=POST_EXTRACTION | event=started | file=%s | job_id=%s",
            file_name,
            raw_job.get("id"),
        )
        lines = converted.get("line_items", []) or []

        logger.info(
            "SCANNER | stage=EXTRACTED_STRUCTURE | event=field_presence | "
            "vendor_number=%s | supplier_id=%s | vendor_id=%s | "
            "invoice_number=%s | country=%s | supplier_country=%s",
            bool(src.get("vendor_number")),
            bool(src.get("supplier_id")),
            bool(src.get("vendor_id")),
            bool(src.get("invoice_number")),
            bool(src.get("country")),
            bool(src.get("supplier_country")),
        )
        logger.warning(
            "SCANNER | stage=EXTRACTED_STRUCTURE | event=field_counts | "
            "line_items=%d | detailed_entities=%d | classification_entities=%d",
            len(lines),
            len(converted.get("detailed_extraction", []) or []),
            len(converted.get("classification_extraction", []) or []),
        )
        steps: list[Step] = [
            _step(
                code="EXTRACTION",
                label="Extraction",
                outcome=ExtractionOutcome.EXTRACTED,
                status_map=EXTRACTION_STATUS,
                mandatory=True,
                reason=say(
                    "SCANNER_EXTRACTED",
                    "Extraction completed with {engine}.",
                    engine=raw_job.get("engine", ""),
                ),
            )
        ]

        # LENS re-check: look for a PO reference in the extracted text (no SAP call here).
        recheck_started = time.perf_counter()
        logger.info(
            "SCANNER | stage=DOCUMENT_RECHECK | event=started | file=%s", file_name
        )
        po_evidence = _po_references(converted)
        logger.info(
            "SCANNER | stage=DOCUMENT_RECHECK | event=completed | file=%s | references_found=%d | duration_ms=%d | evidence_fields=%s",
            file_name,
            len(po_evidence),
            _ms_since(recheck_started),
            [item.get("field") for item in po_evidence],
        )
        steps.append(
            _step(
                code="DOCUMENT_RECHECK",
                label="Document re-check",
                outcome=(
                    RecheckOutcome.REFERENCE_FOUND
                    if po_evidence
                    else RecheckOutcome.NOT_FOUND
                ),
                status_map=RECHECK_STATUS,
                mandatory=True,
                reason=(
                    say(
                        "SCANNER_PO_REFERENCE_FOUND",
                        "PO reference {value} found in the document.",
                        value=po_evidence[0]["value"],
                    )
                    if po_evidence
                    else say(
                        "SCANNER_PO_REFERENCE_NONE",
                        "No PO reference found in the document.",
                    )
                ),
                detail_ref="po_discovery",
                detail={"references": po_evidence},
            )
        )
        logger.info(
            "SCANNER | stage=DOCUMENT_RECHECK | event=step_completed | file=%s | outcome=%s | count=%d",
            file_name,
            getattr(steps[-1].outcome, "value", steps[-1].outcome),
            len(po_evidence),
        )
        # Finance rules are intentionally disabled while the remaining SCANNER flow is tested.
        finance: FinanceFindings | None = None
        triage: dict[str, Any] = {}
        logger.warning("SCANNER finance rules: disabled")
        header: Step | None = None  # no Header fields step while the rules are off
        if finance is not None:
            # The PO reference is VERIFIER's concern, so its PO rows are not reported here.
            low = tuple(f for f in finance.low_confidence_fields if f != "po_number")
            advisory = tuple(n for n in finance.advisory_notes if "po_number" not in n)
            overall_hold = any(
                r.get("rule_id") == "OVERALL_CONFIDENCE" for r in finance.blocking_rules
            )

            if finance.missing_fields:
                outcome, reason = HeaderOutcome.INCOMPLETE, say(
                    "SCANNER_HEADER_MISSING",
                    "Missing required fields: {fields}.",
                    fields=", ".join(finance.missing_fields),
                )
            elif overall_hold:
                outcome, reason = HeaderOutcome.CONFIDENCE_HOLD, say(
                    "SCANNER_HEADER_CONFIDENCE",
                    "Overall extraction confidence is below the threshold.",
                )
            else:
                outcome, reason = HeaderOutcome.READ, say(
                    "SCANNER_HEADER_READ", "Header fields read."
                )

            header = _step(
                code="HEADER_FIELDS",
                label="Header fields",
                outcome=outcome,
                status_map=HEADER_STATUS,
                mandatory=True,
                reason=reason,
                detail_ref="fields",
                detail={
                    "missing": list(finance.missing_fields),
                    "low_confidence": list(low),
                },
            )
            review = [Issue("LOW_CONFIDENCE_FIELD", Severity.REVIEW, f) for f in low]
            review += [
                Issue("HEADER_ADVISORY", Severity.REVIEW, note) for note in advisory
            ]
            if review:
                header = replace(
                    header, needs_review=True, issues=header.issues + tuple(review)
                )

            triage = {
                "review_required": bool(finance.blocking_rules),
                "review_reason": "; ".join(
                    str(r.get("description", "")) for r in finance.blocking_rules
                )
                or None,
                "missing_fields": list(finance.missing_fields),
                "low_confidence_fields": list(low),
                "advisory_notes": list(advisory),
                "confidence": finance.confidence,
                "finance_rules": list(finance.rules),
            }
        checks_started = time.perf_counter()
        logger.info("SCANNER business_checks.start file=%s", file_name)
        original = dict(src)  # what the invoice says, before SAP resolves the supplier
        by_name = {c.name: c for c in self._business_checks(converted)}
        logger.info(
            "SCANNER business_checks.finish file=%s | check_count=%d | duration_ms=%d",
            file_name,
            len(by_name),
            _ms_since(checks_started),
        )
        facts = self._sap_facts(src, by_name.get("vendor"))
        facts["printed_id"] = _text(
            original.get("vendor_number") or original.get("supplier_id")
        )
        header_data = _header_data(original, src, facts)

        if header is None:
            values = header_data["values"]
            absent = [k for k in HEADER_REQUIRED if not values[k]]
            read = sum(1 for v in values.values() if v)
            header = _step(
                code="HEADER_FIELDS",
                label="Header fields",
                outcome=HeaderOutcome.INCOMPLETE if absent else HeaderOutcome.READ,
                status_map=HEADER_STATUS,
                mandatory=False,
                reason=(
                    say(
                        "SCANNER_HEADER_MISSING",
                        "Missing required fields: {fields}.",
                        fields=", ".join(absent),
                    )
                    if absent
                    else say(
                        "SCANNER_HEADER_READ_COUNT",
                        "{count} of {total} header fields read.",
                        count=read,
                        total=len(values),
                    )
                ),
                detail_ref="fields",
                detail=header_data,
            )
        else:
            header = replace(header, detail={**header_data, **header.detail})
        steps.append(header)
        logger.info(
            "SCANNER | stage=HEADER_FIELDS | event=completed | file=%s | outcome=%s | status=%s | missing=%s | sap=%s",
            file_name,
            getattr(header.outcome, "value", header.outcome),
            header.status,
            header_data["missing"],
            header_data["sap"],
        )

        if lines:
            line_outcome = LineOutcome.READ
            line_reason = say(
                "SCANNER_LINES_READ", "{count} line items read.", count=len(lines)
            )
        else:
            line_outcome = LineOutcome.NO_LINES
            line_reason = say("SCANNER_LINES_NONE", "No line items on this invoice.")
        line_step = _step(
            code="LINE_ITEMS",
            label="Line items",
            outcome=line_outcome,
            status_map=LINE_STATUS,
            mandatory=True,
            reason=line_reason,
            detail_ref="lines",
            detail={
                "count": len(lines),
                "items": [dict(li) for li in lines],
            },
        )
        steps.append(line_step)
        logger.info(
            "SCANNER | stage=LINE_ITEMS | event=completed | file=%s | outcome=%s | count=%d",
            file_name,
            line_outcome.value,
            len(lines),
        )

        for code, label, name, ref in CHECK_SPECS:
            check = by_name.get(name) or CheckResult(
                name, NOT_CHECKED, "Check did not run"
            )
            step = self._check_step(code, label, name, ref, check)
            step = replace(
                step,
                detail={
                    **step.detail,
                    **_check_data(name, converted, facts, str(check.status)),
                },
            )
            steps.append(step)
            logger.info(
                "SCANNER | stage=CHECK_RESULT | event=completed | file=%s | check=%s | verdict=%s | outcome=%s | status=%s",
                file_name,
                name,
                check.status,
                getattr(step.outcome, "value", step.outcome),
                step.status,
            )

        logger.info(
            "SCANNER | stage=POST_EXTRACTION | event=completed | file=%s", file_name
        )
        return self._finish(
            tuple(steps),
            started,
            raw_job=raw_job,
            converted=dict(converted),
            triage=triage,
            po_evidence=po_evidence,
        )

    @staticmethod
    def _check_step(
        code: str, label: str, name: str, ref: str, check: CheckResult
    ) -> Step:
        verdict = str(check.status)
        logger.debug(
            "SCANNER | stage=CHECK_MAPPING | event=started | check=%s | verdict=%s",
            name,
            verdict,
        )
        if name == "duplicate":
            outcome: StrEnum = DUPLICATE_BY_VERDICT.get(
                verdict, DuplicateOutcome.NOT_CHECKED
            )
            status_map = DUPLICATE_STATUS
        else:
            outcome = CHECK_OUTCOME_BY_VERDICT.get(verdict, CheckOutcome.NOT_CHECKED)
            status_map = CHECK_STATUS
        step = _step(
            code=code,
            label=label,
            outcome=outcome,
            status_map=status_map,
            mandatory=True,
            reason=check.message,
            detail_ref=ref,
            detail={
                "verdict": verdict,
                "details": dict(getattr(check, "details", None) or {}),
            },
        )
        if (getattr(check, "details", None) or {}).get("needs_decision"):
            return replace(step, status=Status.WAITING, needs_review=True)
        return replace(step, needs_review=True) if verdict == "WARNING" else step

    # ---- result assembly ------------------------------------------------------------------
    def _failed_extraction(
        self,
        outcome: ExtractionOutcome,
        reason: str,
        started: float,
        *,
        raw_job: dict[str, Any] | None = None,
    ) -> AgentResult:
        extraction = _step(
            code="EXTRACTION",
            label="Extraction",
            outcome=outcome,
            status_map=EXTRACTION_STATUS,
            mandatory=True,
            reason=reason,
        )
        return self._finish(
            (
                extraction,
                *_not_run_steps(
                    say("SCANNER_NOT_RUN", "Not run: extraction did not complete.")
                ),
            ),
            started,
            raw_job=raw_job,
        )

    def _finish(
        self,
        steps: tuple[Step, ...],
        started: float,
        *,
        raw_job: dict[str, Any] | None = None,
        converted: dict[str, Any] | None = None,
        triage: dict[str, Any] | None = None,
        po_evidence: list[dict[str, Any]] | None = None,
    ) -> AgentResult:
        status = derive_status(steps)
        engine = (raw_job or {}).get("engine", "")
        reason = _reason_for(status, steps, engine)
        failed = [
            getattr(s, "code", "UNKNOWN") for s in steps if s.status is Status.FAILED
        ]
        waiting = [
            getattr(s, "code", "UNKNOWN") for s in steps if s.status is Status.WAITING
        ]
        skipped = [
            getattr(s, "code", "UNKNOWN") for s in steps if s.status is Status.SKIPPED
        ]
        logger.info(
            "SCANNER | stage=FINAL_RESULT | event=completed | status=%s | duration_ms=%d | total_steps=%d | failed_steps=%s | waiting_steps=%s | skipped_steps=%s | job_id=%s",
            status,
            _ms_since(started),
            len(steps),
            failed,
            waiting,
            skipped,
            (raw_job or {}).get("id"),
        )
        logger.info(
            "SCANNER finish status=%s | duration_ms=%d | failed_steps=%s | skipped_steps=%s",
            status,
            _ms_since(started),
            failed,
            skipped,
        )
        return build_result(
            agent=AGENT,
            steps=steps,
            reason=reason,
            data={
                "raw_job": raw_job or {},
                "converted": converted or _empty_converted(),
                # Finance findings for the orchestrator and the review screen (not a step themselves).
                "triage": triage or {},
                # PO references found by the document re-check; VERIFIER validates them in SAP.
                "po_evidence": po_evidence or [],
            },
            duration_ms=_ms_since(started),
        )

    # ---- business checks ------------------------------------------------------------------
    def _business_checks(self, converted: Mapping[str, Any]) -> list[CheckResult]:
        src = converted.get("invoice_source", {})
        bank = converted.get("bank_details", {})
        tax_ids = converted.get("tax_ids", {}) or {}
        line_totals = [li.get("total_amount") for li in converted.get("line_items", [])]

        arithmetic_started = time.perf_counter()
        logger.info(
            "SCANNER | stage=ARITHMETIC_CHECK | event=started | line_items=%d",
            len(line_totals),
        )
        results = check_arithmetic(
            src.get("net_amount"),
            src.get("tax_amount"),
            src.get("total_amount"),
            line_totals,
            discount=src.get("discount_amount"),
            freight=src.get("shipping_amount"),
        )
        logger.info(
            "SCANNER | stage=ARITHMETIC_CHECK | event=completed | duration_ms=%d | results=%s",
            _ms_since(arithmetic_started),
            [(r.name, str(r.status)) for r in results],
        )
        results += self._sap_checks(src, bank, tax_ids)
        logger.info(
            "SCANNER | stage=BUSINESS_CHECKS | event=results_assembled | result_count=%d | results=%s",
            len(results),
            [(r.name, str(r.status)) for r in results],
        )
        return results

    def _sap_checks(
        self,
        src: dict[str, Any],
        bank: Mapping[str, Any],
        tax_ids: Mapping[str, Any],
    ) -> list[CheckResult]:
        reader = self._sap
        if reader is None:
            reason = "SAP reader not configured"
            logger.warning(
                "SCANNER | stage=SAP_CHECKS | event=skipped | reason=reader_not_configured"
            )
            return [
                CheckResult("vendor", NOT_CHECKED, reason),
                CheckResult("bank", NOT_CHECKED, reason),
                CheckResult("duplicate", NOT_CHECKED, reason),
                CheckResult("zatca", NOT_CHECKED, reason),
            ]

        resolution, err = self._sap_call(
            "resolve_supplier",
            lambda: _resolve_supplier(reader, src, bank, tax_ids),
        )
        if err or not resolution.supplier_id:
            verdict = NOT_CHECKED if err else resolution.verdict
            reason = err or resolution.message
            logger.info(
                "SCANNER | stage=SUPPLIER_ID | verdict=%s | reason=%s", verdict, reason
            )
            skipped = say(
                "SCANNER_SUPPLIER_UNIDENTIFIED",
                "Not checked: the supplier was not identified in SAP.",
            )
            return [
                CheckResult(
                    "vendor",
                    verdict,
                    reason,
                    {"needs_decision": True} if verdict == NOT_CHECKED else {},
                ),
                CheckResult("bank", NOT_CHECKED, skipped),
                CheckResult("duplicate", NOT_CHECKED, skipped),
                check_zatca(""),
            ]

        vendor_id = resolution.supplier_id
        identified_by = resolution.method
        src["supplier_id"] = vendor_id  # the SAP supplier, used by the PO steps
        logger.info(
            "SCANNER | stage=SUPPLIER_ID | method=%s | vendor_id=%s | verdict=%s",
            identified_by,
            vendor_id,
            resolution.verdict,
        )

        invoice_number = str(src.get("invoice_number") or "").strip()
        results: list[CheckResult] = []
        logger.info(
            "SCANNER | stage=SAP_CHECKS | event=started | vendor_id=%s | invoice_number_present=%s",
            vendor_id,
            bool(invoice_number),
        )

        vendor, vendor_err = self._sap_call(
            "vendor", lambda: reader.get_vendor(vendor_id)
        )
        if vendor_err:
            results.append(CheckResult("vendor", NOT_CHECKED, vendor_err))
        else:
            checked = check_vendor(vendor_id, vendor)
            if checked.status == PASS and resolution.verdict == "WARNING":
                checked = CheckResult("vendor", "WARNING", resolution.message)
            results.append(checked)

        if vendor_err or not vendor:
            # Bank and duplicate are keyed on the vendor: with no vendor in SAP they would report
            # "no bank account" (a false FAIL) and "no matching invoice" (a false PASS). Skip them.
            reason = say(
                "SCANNER_VENDOR_UNRESOLVED",
                "Not checked: vendor {vendor_id} was not found in SAP.",
                vendor_id=vendor_id,
            )
            logger.info(
                "SCANNER | stage=SAP_CHECKS | event=vendor_unresolved | vendor_id=%s | skipped=bank,duplicate",
                vendor_id,
            )
            results += [
                CheckResult("bank", NOT_CHECKED, reason),
                CheckResult("duplicate", NOT_CHECKED, reason),
                check_zatca(""),
            ]
            logger.info(
                "SCANNER | stage=SAP_CHECKS | event=completed | results=%s",
                [(r.name, str(r.status)) for r in results],
            )
            return results

        accounts, err = self._sap_call(
            "bank", lambda: reader.get_vendor_bank_accounts(vendor_id)
        )
        if identified_by == "IBAN":
            # The account selected the supplier, so comparing it again proves nothing.
            results.append(
                CheckResult(
                    "bank",
                    NOT_CHECKED,
                    say(
                        "SCANNER_BANK_USED_FOR_ID",
                        "Not checked: the supplier was identified from this bank account.",
                    ),
                )
            )
        elif err:
            results.append(CheckResult("bank", NOT_CHECKED, err))
        else:
            results.append(check_bank(bank.get("iban"), accounts))

        existing, err = self._sap_call(
            "duplicate",
            lambda: (
                reader.find_supplier_invoices(vendor_id, invoice_number)
                if invoice_number
                else None
            ),
        )
        if err:
            results.append(CheckResult("duplicate", NOT_CHECKED, err))
        elif existing is None:
            results.append(
                CheckResult(
                    "duplicate", NOT_CHECKED, "No invoice number on the invoice"
                )
            )
        else:
            results.append(check_duplicate(existing))

        country = "" if vendor_err or not vendor else vendor.get("country", "")
        zatca_started = time.perf_counter()
        logger.info(
            "SCANNER | stage=ZATCA_CHECK | event=started | supplier_country_present=%s",
            bool(country),
        )
        results.append(check_zatca(country))
        logger.info(
            "SCANNER | stage=ZATCA_CHECK | event=completed | duration_ms=%d | verdict=%s",
            _ms_since(zatca_started),
            str(results[-1].status),
        )
        logger.info(
            "SCANNER | stage=SAP_CHECKS | event=completed | results=%s",
            [(r.name, str(r.status)) for r in results],
        )
        return results

    def _sap_facts(
        self, src: Mapping[str, Any], vendor_check: CheckResult | None
    ) -> dict[str, Any]:
        """Read-only SAP records behind the step data. A failed or missing lookup stays unchecked;
        it never changes a verdict."""
        facts: dict[str, Any] = {
            "vendor": None,
            "vendor_checked": False,
            "vendor_failed": str(getattr(vendor_check, "status", "")) == FAIL,
            "accounts": None,
            "invoices": None,
            "po": None,
            "po_checked": False,
        }
        reader = self._sap
        if reader is None:
            return facts

        def read(label: str, method: str, *args: Any) -> tuple[Any, bool]:
            call = getattr(reader, method, None)
            if not callable(call):
                return None, False
            value, error = self._sap_call(label, lambda: call(*args))
            return value, not error

        vendor_id = _text(src.get("vendor_number") or src.get("supplier_id"))
        if vendor_id:
            vendor, facts["vendor_checked"] = read("vendor_data", "get_vendor", vendor_id)
            if vendor:
                master, _ = read("vendor_master", "get_vendor_master", vendor_id)
                facts["vendor"] = {**(master or {}), **vendor}
                accounts, ok = read("bank_data", "get_vendor_bank_accounts", vendor_id)
                facts["accounts"] = accounts if ok else None
                number = _text(src.get("invoice_number"))
                if number:
                    found, ok = read(
                        "invoice_data", "find_supplier_invoices", vendor_id, number
                    )
                    facts["invoices"] = found if ok else None

        po_number = _bare_po(src.get("po_number"))
        if po_number:
            facts["po"], facts["po_checked"] = read(
                "po_data", "get_purchase_order_context", po_number
            )
        return facts

    def _sap_call(self, label: str, call: Callable[[], Any]) -> tuple[Any, str | None]:
        """Returns (value, None) on success, or (None, reason) when the SAP lookup failed."""
        call_started = time.perf_counter()
        logger.info("SCANNER | stage=SAP_LOOKUP | event=started | lookup=%s", label)
        try:
            value = call()
            logger.info(
                "SCANNER | stage=SAP_LOOKUP | event=completed | lookup=%s | duration_ms=%d | result_type=%s | result_count=%s",
                label,
                _ms_since(call_started),
                type(value).__name__,
                len(value) if isinstance(value, (list, tuple, dict, set)) else "n/a",
            )
            return value, None
        except Exception as exc:
            kind = getattr(exc, "kind", type(exc).__name__)
            logger.exception(
                "SCANNER | stage=SAP_LOOKUP | event=failed | lookup=%s | error_kind=%s | duration_ms=%d",
                label,
                kind,
                _ms_since(call_started),
            )
            return None, f"SAP {label} lookup failed ({kind})"

    # ---- helpers --------------------------------------------------------------------------
    @staticmethod
    def _as_job(job: Any) -> Mapping[str, Any]:
        if not isinstance(job, Mapping):
            raise TypeError("Extraction engine returned a non-mapping job.")
        return job

    @staticmethod
    def _input_problem(path: Path) -> str | None:
        if not path.is_file():
            logger.warning(
                "SCANNER | stage=INPUT_VALIDATION | event=file_missing | file=%s",
                path.name,
            )
            return say("SCANNER_FILE_NOT_FOUND", "Document file was not found.")
        if path.suffix.lower() not in ALLOWED_SUFFIXES:
            logger.warning(
                "SCANNER | stage=INPUT_VALIDATION | event=unsupported_extension | file=%s | suffix=%s",
                path.name,
                path.suffix,
            )
            return say(
                "SCANNER_UNSUPPORTED_FILE",
                "Unsupported file type {suffix}.",
                suffix=path.suffix or "(none)",
            )
        size = path.stat().st_size
        if size == 0:
            logger.warning(
                "SCANNER | stage=INPUT_VALIDATION | event=empty_file | file=%s",
                path.name,
            )
            return say("SCANNER_FILE_EMPTY", "Document file is empty.")
        if size > MAX_FILE_BYTES:
            logger.warning(
                "SCANNER | stage=INPUT_VALIDATION | event=file_too_large | file=%s | size_bytes=%d | max_bytes=%d",
                path.name,
                size,
                MAX_FILE_BYTES,
            )
            return say(
                "SCANNER_FILE_TOO_LARGE", "Document file exceeds the size limit."
            )
        logger.debug(
            "SCANNER | stage=INPUT_VALIDATION | event=file_accepted | file=%s | size_bytes=%d",
            path.name,
            size,
        )
        return None


def _reason_for(status: Status, steps: tuple[Step, ...], engine: str) -> str:
    if status is Status.SUCCESS:
        return say(
            "SCANNER_DONE",
            "Extraction completed with {engine}; all business checks passed.",
            engine=engine,
        )
    if status is Status.WAITING:
        waiting = [s for s in steps if s.status is Status.WAITING]
        return say(
            "SCANNER_WAITING", "Waiting for a decision: {items}.", items=_join(waiting)
        )
    if status is Status.FAILED:
        failed = [s for s in steps if s.status is Status.FAILED and s.mandatory]
        return say(
            "SCANNER_CHECKS_BLOCKED",
            "Needs review: {problems}.",
            problems=_join(failed)[:MAX_REASON_CHARS],
        )
    return say("SCANNER_SKIPPED", "No extraction ran.")
