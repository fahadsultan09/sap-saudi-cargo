"""POST /api/v1/assistant/query on the agent service. The user gets the primary provider's answer.
Comparison providers run the same question in the background, and every result is appended to
ASSISTANT_COMPARE_LOG (JSON lines) for side-by-side review. Users never see comparison answers."""

from __future__ import annotations

import functools
import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from assistant.ap_core import ApCoreToolClient
from assistant.llm import chat_from_env, compare_chats_from_env
from assistant.service import AssistantUser, ask

log = logging.getLogger("assistant.router")

router = APIRouter(prefix="/api/v1/assistant", tags=["assistant"])

COMPARE_LOG = Path(os.getenv("ASSISTANT_COMPARE_LOG", "logs/assistant_compare.jsonl"))
_compare_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="assistant-compare")
_log_lock = threading.Lock()


class QueryIn(BaseModel):
    question: str = Field(min_length=1, max_length=500)


@functools.lru_cache(maxsize=1)
def _ap_core() -> ApCoreToolClient:
    return ApCoreToolClient(
        http=httpx.Client(timeout=float(os.getenv("AP_CORE_TIMEOUT_SEC", "15"))),
        base_url=os.environ["AP_CORE_URL"],
        service_key=os.environ["AP_CORE_SERVICE_API_KEY"],
    )


@functools.lru_cache(maxsize=1)
def _primary():
    return chat_from_env()


@functools.lru_cache(maxsize=1)
def _comparators():
    return compare_chats_from_env()


def _write(row: dict[str, Any]) -> None:
    COMPARE_LOG.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(row, ensure_ascii=False)
    with _log_lock:
        with COMPARE_LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def _error_text(exc: Exception) -> str:
    """The provider's own error message, so the log shows why a comparison failed."""
    detail = getattr(exc, "body", None) or getattr(exc, "message", None) or ""
    return f"{type(exc).__name__}: {exc} | {detail}"[:500]


def _compare(question: str, user: AssistantUser, ap_core: ApCoreToolClient, chat: Any, primary: dict[str, Any]) -> None:
    started = time.monotonic()
    row: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "question": question,
        "user": user.user_id,
        "role": user.role,
        "provider": chat.name,
        "model": chat.model,
        "primary_answer": primary.get("answer"),
        "primary_cites": primary.get("cites"),
        "primary_trace": primary.get("trace"),
    }
    try:
        out = ask(question, user, ap_core, chat)
        row.update(answer=out["answer"], cites=out["cites"], trace=out.get("trace", []))
    except Exception as exc:  # noqa: BLE001 - a failing comparison provider must not affect anything else
        row["error"] = _error_text(exc)
    row["seconds"] = round(time.monotonic() - started, 2)
    try:
        _write(row)
    except OSError:
        log.exception("Could not write the assistant comparison log")


@router.post("/query")
def query(
    body: QueryIn,
    x_user_id: str | None = Header(default=None),
    x_user_role: str | None = Header(default=None),
) -> dict:
    if not x_user_id or not x_user_role:
        raise HTTPException(status_code=401, detail="Signed-in user is missing")
    user = AssistantUser(user_id=x_user_id, role=x_user_role)
    ap_core = _ap_core()
    try:
        primary = _primary()
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    result = ask(body.question, user, ap_core, primary)
    for chat in _comparators():
        _compare_pool.submit(_compare, body.question, user, ap_core, chat, result)
    return {"answer": result["answer"], "cites": result["cites"]}