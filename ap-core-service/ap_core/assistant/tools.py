"""Read-only tools the assistant may call. Each tool checks the user's role and supplier scope itself.

A tool never returns data the user cannot see. A missing record and a hidden record get the same
answer, so the assistant cannot be used to find out whether an invoice exists.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

ROLE_PROCESSOR = "AP_PROCESSOR"  # AP Core role
ROLE_APPROVER = "AP_APPROVER"  # AP Core role
ROLE_EXCELLENCE = "FINANCE_MANAGER"  # AP Core role
ROLE_AUDITOR = "AUDITOR"  # not an AP Core role yet; add it in Keycloak before use


@dataclass(frozen=True)
class User:
    username: str
    roles: frozenset[str]
    supplier_ids: frozenset[str] | None = None  # None means all suppliers


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    roles: frozenset[str]
    params: dict[str, str]
    run: Callable[..., dict[str, Any]]


def _visible(user: User, case: dict[str, Any]) -> bool:
    return user.supplier_ids is None or case["supplier_id"] in user.supplier_ids


def _not_available(reason: str) -> dict[str, Any]:
    return {"status": "NOT_AVAILABLE", "reason": reason}


def get_invoice_status(user: User, backend, invoice_id: str) -> dict[str, Any]:
    case = backend.get_case(invoice_id)
    if case is None or not _visible(user, case):
        return {"status": "NOT_FOUND"}
    return {
        "status": "OK",
        "invoice_ids": [invoice_id],
        "stage_status": case["stage_status"],
        "blockers": case["blockers"],
        "next_action": case["next_action"],
    }


def list_needing_attention(user: User, backend) -> dict[str, Any]:
    rows = [
        c
        for c in backend.list_cases()
        if _visible(user, c) and c["stage_status"]["summary"]["blocked"]
    ]
    return {
        "status": "OK",
        "invoice_ids": [c["invoice_id"] for c in rows],
        "blockers": {c["invoice_id"]: c["blockers"] for c in rows},
    }


def list_awaiting_approval(user: User, backend) -> dict[str, Any]:
    rows = [
        c
        for c in backend.list_cases()
        if _visible(user, c)
        and c["stage_status"]["stages"]["approve"]["outcome"] == "REVIEW"
    ]
    return {"status": "OK", "invoice_ids": [c["invoice_id"] for c in rows]}


def get_overdue_invoices(user: User, backend) -> dict[str, Any]:
    return _not_available(
        "Overdue invoices need the SAP open-items data, which is not connected yet."
    )


def get_ap_liability(user: User, backend, period: str) -> dict[str, Any]:
    return _not_available(
        "AP liability needs the SAP open-items data, which is not connected yet."
    )


def get_duplicate_warnings(user: User, backend) -> dict[str, Any]:
    return _not_available("The duplicate check is not implemented yet.")


def get_rejection_reason(user: User, backend, invoice_id: str) -> dict[str, Any]:
    return _not_available("Rejection records are not captured yet.")


def _visible_cases(user: User, backend) -> list[dict[str, Any]]:
    return [case for case in backend.list_cases() if _visible(user, case)]


def list_invoices(
    user: User,
    backend,
    status: str = "",
    supplier_id: str = "",
    company_code: str = "",
    period: str = "",
) -> dict[str, Any]:
    rows = _visible_cases(user, backend)

    if status:
        rows = [c for c in rows if c.get("status", "").upper() == status.upper()]

    if supplier_id:
        rows = [c for c in rows if c.get("supplier_id") == supplier_id]

    if company_code or period:
        return {
            "status": "NOT_AVAILABLE",
            "reason": "Company code and invoice date filters are not available yet.",
        }

    return {
        "status": "OK",
        "count": len(rows),
        "invoice_ids": [c["invoice_id"] for c in rows],
        "invoices": [
            {
                "invoice_id": c["invoice_id"],
                "supplier_name": c["supplier_name"],
                "amount": c["amount"],
                "currency": c["currency"],
                "status": c.get("status"),
            }
            for c in rows
        ],
    }


def get_invoice_details(user: User, backend, invoice_id: str) -> dict[str, Any]:
    case = backend.get_case(invoice_id)

    if case is None or not _visible(user, case):
        return {"status": "NOT_FOUND"}

    return {
        "status": "OK",
        "invoice_id": case["invoice_id"],
        "supplier_name": case["supplier_name"],
        "supplier_id": case["supplier_id"],
        "amount": case["amount"],
        "currency": case["currency"],
        "processing_status": case.get("status"),
        "blockers": case["blockers"],
        "stage_status": case["stage_status"],
        "next_action": case["next_action"],
        "invoice_ids": [case["invoice_id"]],
    }


def get_invoice_summary(
    user: User,
    backend,
    status: str = "",
    period: str = "",
) -> dict[str, Any]:
    rows = _visible_cases(user, backend)

    if status:
        rows = [c for c in rows if c.get("status", "").upper() == status.upper()]

    if period:
        return {
            "status": "NOT_AVAILABLE",
            "reason": "Invoice date filtering is not available yet.",
        }

    total = sum(float(c["amount"] or 0) for c in rows if c.get("amount") is not None)

    currencies = {c.get("currency") for c in rows if c.get("currency")}

    return {
        "status": "OK",
        "count": len(rows),
        "total_amount": round(total, 2),
        "currencies": sorted(currencies),
        "invoice_ids": [c["invoice_id"] for c in rows],
    }


def find_invoices_missing_po(user: User, backend) -> dict[str, Any]:
    return {
        "status": "NOT_AVAILABLE",
        "reason": "Purchase order information is not exposed by the current case reader.",
    }


def find_invoices_missing_ses(user: User, backend) -> dict[str, Any]:
    return {
        "status": "NOT_AVAILABLE",
        "reason": "Service entry sheet information is not exposed by the current case reader.",
    }


def find_invoices_by_status(user: User, backend, status: str) -> dict[str, Any]:
    rows = [
        c
        for c in _visible_cases(user, backend)
        if str(c.get("status", "")).upper() == status.upper()
    ]

    return {
        "status": "OK",
        "count": len(rows),
        "invoice_ids": [c["invoice_id"] for c in rows],
    }


TOOLS: dict[str, Tool] = {
    t.name: t
    for t in [
        Tool(
            "get_invoice_status",
            "Why an invoice is blocked: stage results, blockers and the next action.",
            frozenset({ROLE_PROCESSOR, ROLE_APPROVER, ROLE_EXCELLENCE, ROLE_AUDITOR}),
            {"invoice_id": "The invoice ID, for example IHYDCN260825002"},
            get_invoice_status,
        ),
        Tool(
            "list_needing_attention",
            "Invoices that are blocked or need a person to review them.",
            frozenset({ROLE_PROCESSOR, ROLE_APPROVER, ROLE_EXCELLENCE}),
            {},
            list_needing_attention,
        ),
        Tool(
            "list_awaiting_approval",
            "Invoices waiting for approval.",
            frozenset({ROLE_PROCESSOR, ROLE_APPROVER, ROLE_EXCELLENCE}),
            {},
            list_awaiting_approval,
        ),
        Tool(
            "get_overdue_invoices",
            "Overdue invoices and their balances.",
            frozenset({ROLE_PROCESSOR, ROLE_APPROVER, ROLE_EXCELLENCE, ROLE_AUDITOR}),
            {},
            get_overdue_invoices,
        ),
        Tool(
            "get_ap_liability",
            "Total AP liability for a period.",
            frozenset({ROLE_PROCESSOR, ROLE_APPROVER, ROLE_EXCELLENCE, ROLE_AUDITOR}),
            {"period": "Month, for example 2026-11"},
            get_ap_liability,
        ),
        Tool(
            "get_duplicate_warnings",
            "Invoices with duplicate warnings.",
            frozenset({ROLE_PROCESSOR, ROLE_APPROVER, ROLE_AUDITOR}),
            {},
            get_duplicate_warnings,
        ),
        Tool(
            "get_rejection_reason",
            "Why an invoice was rejected.",
            frozenset({ROLE_PROCESSOR, ROLE_APPROVER, ROLE_EXCELLENCE, ROLE_AUDITOR}),
            {"invoice_id": "The invoice ID"},
            get_rejection_reason,
        ),
        Tool(
            "list_invoices",
            "Search invoices by supplier, status, company code, date or amount.",
            frozenset({ROLE_PROCESSOR, ROLE_APPROVER, ROLE_EXCELLENCE, ROLE_AUDITOR}),
            {
                "status": "Optional invoice status",
                "supplier_id": "Optional supplier ID",
                "company_code": "Optional company code",
                "period": "Optional month, for example 2026-11",
            },
            list_invoices,
        ),
        Tool(
            "get_invoice_details",
            "Retrieve complete details of a specific invoice.",
            frozenset({ROLE_PROCESSOR, ROLE_APPROVER, ROLE_EXCELLENCE, ROLE_AUDITOR}),
            {"invoice_id": "The invoice ID"},
            get_invoice_details,
        ),
        Tool(
            "get_invoice_summary",
            "Get invoice counts and total amounts filtered by status and period.",
            frozenset({ROLE_PROCESSOR, ROLE_APPROVER, ROLE_EXCELLENCE, ROLE_AUDITOR}),
            {
                "status": "Optional invoice status",
                "period": "Optional month, for example 2026-11",
            },
            get_invoice_summary,
        ),
        Tool(
            "find_invoices_missing_po",
            "Find invoices without a purchase order number.",
            frozenset({ROLE_PROCESSOR, ROLE_APPROVER, ROLE_EXCELLENCE}),
            {},
            find_invoices_missing_po,
        ),
        Tool(
            "find_invoices_missing_ses",
            "Find invoices without a service entry sheet.",
            frozenset({ROLE_PROCESSOR, ROLE_APPROVER, ROLE_EXCELLENCE}),
            {},
            find_invoices_missing_ses,
        ),
        Tool(
            "find_invoices_by_status",
            "Find invoices matching a specific processing status.",
            frozenset({ROLE_PROCESSOR, ROLE_APPROVER, ROLE_EXCELLENCE, ROLE_AUDITOR}),
            {"status": "Invoice processing status"},
            find_invoices_by_status,
        ),
    ]
}
