"""Turns AP Core case records into the shape the assistant tools expect.

Pure functions plus one small class. No HTTP here: the router passes in a `get_json` function.
AP Core's existing read endpoints are used as they are:
  GET /api/v1/cases/search?invoice_number=...   (find a case by invoice number)
  GET /api/v1/cases/{case_id}                   (full case, including validation)
  GET /api/v1/cases?limit=&offset=              (paged list)
"""
from __future__ import annotations

from typing import Any, Callable

from ..db import loads

GetJson = Callable[[str, dict[str, Any] | None], Any]

# Statuses that mean a person has to act before the invoice can move on.
BLOCKED_STATUSES = {"NEEDS_REVIEW", "PROCESSING_ERROR", "RETURNED"}
APPROVAL_STATUSES = {"READY_FOR_APPROVAL", "PENDING_APPROVAL"}
DONE_APPROVAL_STATUSES = {"APPROVED", "POSTED"}


def _derived_stage_status(case: dict[str, Any]) -> dict[str, Any]:
    """Used until the pipeline saves a real stage_status. Built only from the case status."""
    status = case.get("status")
    if status in DONE_APPROVAL_STATUSES:
        approve = "PASS"
    elif status in APPROVAL_STATUSES:
        approve = "REVIEW"
    else:
        approve = "NOT_RUN"
    blocked = status in BLOCKED_STATUSES
    return {
        "current_stage": None,
        "stages": {
            "approve": {"completed": approve == "PASS", "outcome": approve, "detail": None},
        },
        "summary": {
            "has_failure": status == "PROCESSING_ERROR",
            "review_required": status == "NEEDS_REVIEW",
            "blocked": blocked,
            "can_post": False,
            "posted": status == "POSTED",
        },
    }


def _blockers(validation: dict[str, Any]) -> list[str]:
    items = [str(code) for code in validation.get("blocking", [])]
    items += [f"{name} missing" for name in validation.get("missing_fields", [])]
    return list(dict.fromkeys(items))


def display_id(case: dict[str, Any]) -> str:
    """The invoice number, or a short label for a case that has none yet (never a bare UUID)."""
    number = str(case.get("invoice_number") or "").strip()
    return number if number else f"unnumbered case {case['id'][:8]}"


def to_tool_case(case: dict[str, Any]) -> dict[str, Any]:
    validation = case.get("validation") or {}
    stage = validation.get("stage_status") or _derived_stage_status(case)
    blocked = stage["summary"]["blocked"]
    return {
        "invoice_id": display_id(case),
        "case_id": case["id"],
        "supplier_id": case.get("supplier_id") or "",
        "supplier_name": case.get("supplier_name") or "",
        "currency": case.get("currency"),
        "amount": case.get("total_amount"),
        "stage_status": stage,
        "blockers": _blockers(validation),
        "next_action": (
            {"text": case.get("review_reason") or "Review the invoice", "owner": "AP processor"}
            if blocked
            else None
        ),
    }



class DbCaseSource:
    """Reads cases straight from the AP Core database. Same methods as backend.FakeBackend."""

    def __init__(self, conn):
        self._conn = conn

    def _load(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        rows = []
        for row in self._conn.execute(sql, args).fetchall():
            case = dict(row)
            case["validation"] = loads(case.pop("validation_json", "{}"), {})
            rows.append(to_tool_case(case))
        return rows

    def get_case(self, invoice_id: str) -> dict[str, Any] | None:
        prefix = "unnumbered case "
        if invoice_id.startswith(prefix):
            rows = self._load(
                "SELECT * FROM cases WHERE lower(id) LIKE ? || '%' "
                "AND trim(coalesce(invoice_number,'')) = '' ORDER BY created_at DESC LIMIT 1",
                (invoice_id[len(prefix):].strip().lower(),),
            )
            return rows[0] if rows else None
        rows = self._load(
            "SELECT * FROM cases WHERE lower(trim(coalesce(invoice_number,''))) = ? "
            "ORDER BY created_at DESC LIMIT 1",
            (invoice_id.strip().casefold(),),
        )
        return rows[0] if rows else None

    def list_cases(self) -> list[dict[str, Any]]:
        return self._load("SELECT * FROM cases ORDER BY created_at DESC")
