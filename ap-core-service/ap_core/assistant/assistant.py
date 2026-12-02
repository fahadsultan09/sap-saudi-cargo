"""Answer loop for the AP assistant. The model is passed in; it is not called from here directly.

model(question, catalog, transcript) must return one of:
    {"tool": "<name>", "args": {...}}                 -> run that tool
    {"answer": "<text>", "cites": ["<invoice id>"]}   -> final answer

Rules enforced here, not by the model:
  - At least one tool must return data before any answer is accepted.
  - Every cited ID must have appeared in a tool result.
  - A tool that says NOT_AVAILABLE ends the loop with that reason. The model never phrases it.
  - A tool a role can't use is refused, and the model gets no data for it.
"""
from __future__ import annotations

from typing import Any, Callable

from .tools import TOOLS, User, Tool

MAX_STEPS = 4
REFUSAL = "I can't answer that from the data available to me."
Model = Callable[[str, list[dict[str, Any]], list[dict[str, Any]]], dict[str, Any]]


def _catalog(allowed: dict[str, Tool]) -> list[dict[str, Any]]:
    return [{"name": t.name, "description": t.description, "params": t.params}
            for t in allowed.values()]


def _ids_in(result: dict[str, Any]) -> set[str]:
    # Every tool that returns invoices lists them in invoice_ids.
    return set(result.get("invoice_ids", []))


def run_assistant(question: str, user: User, backend, model: Model) -> dict[str, Any]:
    allowed = {name: t for name, t in TOOLS.items() if t.roles & user.roles}
    if not allowed:
        return {"answer": "Your role does not have access to the assistant.", "cites": []}

    catalog = _catalog(allowed)
    transcript: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    got_data = False

    for _ in range(MAX_STEPS):
        step = model(question, catalog, transcript)

        if "tool" in step:
            tool = allowed.get(step["tool"])
            if tool is None:
                transcript.append({"tool": step["tool"], "result": {"status": "DENIED"}})
                continue
            result = tool.run(user, backend, **step.get("args", {}))
            if result.get("status") == "NOT_AVAILABLE":
                return {"answer": result["reason"], "cites": []}
            transcript.append({"tool": tool.name, "result": result})
            if result.get("status") == "OK":
                got_data = True
                seen_ids.update(_ids_in(result))
            continue

        if "answer" in step:
            cites = step.get("cites", [])
            if not got_data:
                return {"answer": REFUSAL, "cites": []}
            if not set(cites) <= seen_ids:
                return {"answer": REFUSAL, "cites": []}
            return {"answer": step["answer"], "cites": cites}

    return {"answer": REFUSAL, "cites": []}
