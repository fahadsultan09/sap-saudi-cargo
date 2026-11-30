"""Exceptions that must never be presented as ready for approval."""
from typing import Any

from .messages import say

PROBLEMS = {"FAIL", "FAILED", "ERROR", "WARNING", "WARN", "CHECK", "MISMATCH", "NOT_IN_SAP", "SUSPECTED_DUPLICATE"}


def review_exceptions(validation: dict[str, Any]) -> list[str]:
    reasons = []
    reasons.extend(say(f"BLOCK_{code}", str(code).replace("_", " ").lower()) for code in validation.get("blocking", []))
    if validation.get("missing_fields"):
        reasons.append(say("CORE_EXC_MISSING_FIELDS", "Missing required fields: {fields}",
                           fields=", ".join(validation["missing_fields"])))
    verdict = validation.get("source_verdict") or {}
    if verdict.get("status") in {"MISMATCH", "NOT_FOUND", "INCOMPLETE", "ERROR"}:
        reasons.append(verdict.get("summary") or say("CORE_EXC_SOURCE_CHECK", "SAP source checks require review"))
    matching = validation.get("verifier_matching") or {}
    if matching and matching.get("match_status") not in {"PASS", "MATCH", "MATCHED"}:
        reasons.append(say("CORE_EXC_PO_MATCH", "Purchase order matching requires review"))
    investigation = validation.get("investigation") or {}
    if investigation and investigation.get("status") != "CLEAR":
        reasons.append(say("CORE_EXC_INVESTIGATION", "Investigation requires manual review"))
    for key, value in (validation.get("checks") or {}).items():
        if str(value).upper() in PROBLEMS:
            reasons.append(say("CORE_EXC_CHECK_PROBLEM", "{check}: {value}", check=key.replace("_", " "), value=value))
    for row in (validation.get("source_verdict") or {}).get("comparisons", []):
        if str(row.get("result", "")).upper() in PROBLEMS:
            reasons.append(say("CORE_EXC_COMPARISON_PROBLEM", "{label}: {result}",
                               label=str(row.get("label") or row.get("check")), result=str(row.get("result"))))
    confidence = validation.get("confidence")
    if isinstance(confidence, (int, float)) and 0 <= confidence < 0.75:
        reasons.append(say("CORE_EXC_LOW_CONFIDENCE", "Critical fields below reading confidence threshold"))
    if validation.get("processor_exception"):
        reasons.append(str(validation["processor_exception"]))
    for trace in validation.get("agent_trace", []):
        if str(trace.get("status", "")).upper() in PROBLEMS:
            reasons.append(str(trace.get("summary") or trace.get("agent")
                               or say("CORE_EXC_AGENT_FAILED", "Automated check failed")))
    return list(dict.fromkeys(reasons))
