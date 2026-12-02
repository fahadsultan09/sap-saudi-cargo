"""Rule-based stand-in for the AI model. Replace with the real model; the assistant code does not change."""
import re
from typing import Any

INVOICE_RE = re.compile(r"\b[A-Z]{2,}[A-Z0-9]{6,}\b")


def rule_model(question: str, catalog: list[dict[str, Any]], transcript: list[dict[str, Any]]) -> dict[str, Any]:
    q = question.lower()
    names = {t["name"] for t in catalog}

    # Second step: turn the last tool result into an answer.
    if transcript:
        last = transcript[-1]
        result = last["result"]
        if last["tool"] == "get_invoice_status" and result.get("status") == "OK":
            s = result["stage_status"]["summary"]
            blockers = "; ".join(result["blockers"]) or "none"
            inv = result["invoice_ids"][0]
            return {
                "answer": f"Invoice {inv} is {'blocked' if s['blocked'] else 'not blocked'}. "
                          f"Blockers: {blockers}. Next action: {result['next_action']['text']} "
                          f"({result['next_action']['owner']}).",
                "cites": [inv],
            }
        if result.get("status") == "OK" and result.get("invoice_ids"):
            ids = result["invoice_ids"]
            return {"answer": f"{len(ids)} invoice(s): {', '.join(ids)}.", "cites": ids}
        return {"answer": "No matching invoices.", "cites": []}

    # First step: choose a tool from the question.
    if "blocked" in q and "invoice" in q:
        m = INVOICE_RE.search(question.upper())
        return {"tool": "get_invoice_status", "args": {"invoice_id": m.group(0) if m else ""}}
    if "attention" in q and "list_needing_attention" in names:
        return {"tool": "list_needing_attention", "args": {}}
    if "approval" in q and "list_awaiting_approval" in names:
        return {"tool": "list_awaiting_approval", "args": {}}
    if "overdue" in q:
        return {"tool": "get_overdue_invoices", "args": {}}
    if "liability" in q:
        return {"tool": "get_ap_liability", "args": {"period": "2026-11"}}
    return {"answer": "", "cites": []}
