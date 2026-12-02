"""The AP assistant's tool loop. The LLM chooses read-only tools; AP Core runs them and decides what the
user may see; the answer is checked so every invoice it names came from a tool result."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

MAX_STEPS = 4
REFUSAL = "I can't answer that from the records available to you."
SYSTEM = (
    "You answer accounts-payable questions using only tool results. "
    "Call a tool whenever the question needs records. Never invent invoice numbers, amounts or dates. "
    "If a tool returns DENIED or no records, say so plainly. Keep the answer short."
)

SYSTEM += """

Answer in plain, friendly English for an accounts payable clerk.
- Write short sentences, in prose or a short numbered list.
- Do not use markdown: no asterisks, no bold, no headings, no backticks.
- Do not print internal codes such as REQUIRED_FIELDS_MISSING. Describe them in plain words instead, for example "the company code is missing".
- Say what is wrong, then what the person should do next, and who needs to act.
- Keep the answer under about five sentences unless the user asks for more detail.

- When listing multiple invoices, ALWAYS use a numbered list.
- Put each invoice ID on its own line.
- Never concatenate invoice IDs.
- Do not claim every invoice has the same issue unless tool results confirm it.
- Explain blockers individually when available.
- Do not invent missing fields or reasons.
- Include the total number of invoices returned by the tool.
- Never repeat invoice IDs outside the numbered list.
"""

# Any token that could name an invoice: letters and digits, with optional / or - separators.
TOKEN = re.compile(r"\b[A-Za-z0-9][A-Za-z0-9/\-]*[A-Za-z0-9]\b")
DATE_OR_MONTH = re.compile(r"\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}(-\d{2})?|\d{4}/\d{2}(/\d{2})?")


def _checked_token(token: str) -> bool:
    """True for tokens that must match a tool result: they hold a digit and a letter, or a slash.
    Plain numbers (amounts) and dates are not checked, so valid answers are not refused."""
    if DATE_OR_MONTH.fullmatch(token) or not any(ch.isdigit() for ch in token):
        return False
    return any(ch.isalpha() for ch in token) or "/" in token


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict
    extra: dict = field(default_factory=dict)


@dataclass
class ChatReply:
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)


@dataclass
class AssistantUser:
    user_id: str
    role: str


class Chat(Protocol):
    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ChatReply: ...


class ApCoreTools(Protocol):
    def catalog(self, user: AssistantUser) -> list[dict[str, Any]]: ...
    def run(self, user: AssistantUser, name: str, args: dict[str, Any]) -> dict[str, Any]: ...


def _openai_tools(catalog: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tool definitions in OpenAI format. A tool with no arguments omits "parameters": some providers
    (Gemini, for one) reject an object schema with no properties."""
    out = []
    for t in catalog:
        fn: dict[str, Any] = {"name": t["name"], "description": t["description"]}
        if t["params"]:
            fn["parameters"] = {
                "type": "object",
                "properties": {p: {"type": "string", "description": d} for p, d in t["params"].items()},
                "required": [],
            }
        out.append({"type": "function", "function": fn})
    return out


def _ids_in(result: dict[str, Any]) -> set[str]:
    ids = set(result.get("invoice_ids", []))
    if result.get("invoice_id"):
        ids.add(str(result["invoice_id"]))
    return ids


def _finish(text: str, known_ids: set[str]) -> dict[str, Any]:
    text = (text or "").strip()
    if not text:
        return {"answer": REFUSAL, "cites": []}
    # Any invoice-like token in the answer must come from a tool result (a label such as
    # "unnumbered case 12f63af1" matches by its prefix), or the answer is not trusted.
    for token in TOKEN.findall(text):
        if _checked_token(token) and not any(token in known for known in known_ids):
            return {"answer": REFUSAL, "cites": []}
    return {"answer": text, "cites": sorted(i for i in known_ids if i in text)}


def ask(question: str, user: AssistantUser, ap_core: ApCoreTools, chat: Chat, max_steps: int = MAX_STEPS) -> dict[str, Any]:
    """Returns {"answer", "cites", "trace"}. The trace lists each tool call made, for logging and comparison."""
    catalog = ap_core.catalog(user)
    
    allowed = {t["name"] for t in catalog}
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": question},
    ]
    tools = _openai_tools(catalog)
    known_ids: set[str] = set()
    trace: list[dict[str, Any]] = []

    for _ in range(max_steps):
        reply = chat.complete(messages, tools)
        if not reply.tool_calls:
            out = _finish(reply.content, known_ids)
            out["trace"] = trace
            return out

        messages.append({
            "role": "assistant",
            "content": reply.content or "",
            "tool_calls": [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
                for c in reply.tool_calls
            ],
        })
        for call in reply.tool_calls:
            result = _run_one(call, allowed, user, ap_core)
            trace.append({"tool": call.name, "arguments": call.arguments, "status": result.get("status", "OK")})
            if result.get("status") == "NOT_AVAILABLE":
                return {"answer": result.get("reason", REFUSAL), "cites": [], "trace": trace}
            known_ids |= _ids_in(result)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": json.dumps(result)})

    return {"answer": REFUSAL, "cites": [], "trace": trace}


def _run_one(call: ToolCall, allowed: set[str], user: AssistantUser, ap_core: ApCoreTools) -> dict[str, Any]:
    if call.name not in allowed:
        return {"status": "DENIED"}
    try:
        args = json.loads(call.arguments or "{}")
    except json.JSONDecodeError:
        args = None
    if not isinstance(args, dict):
        return {"status": "INVALID_ARGUMENTS"}
    return ap_core.run(user, call.name, args)