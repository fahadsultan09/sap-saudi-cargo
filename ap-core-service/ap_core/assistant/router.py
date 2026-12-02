"""AP assistant tools, served to the agent service. The agent does the LLM work; AP Core runs the reads
against its own database and enforces each tool's role rules. Both routes sit behind service_auth in main.py."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException

from ..db import connect
from .reader import DbCaseSource
from .tools import TOOLS, User

# AP Core roles that may use the assistant. Each tool still checks its own roles.
ASSISTANT_ROLES = frozenset({"AP_PROCESSOR", "AP_APPROVER", "FINANCE_MANAGER", "ADMIN", "AUDITOR"})

router = APIRouter()


def assistant_user(
    x_user_id: str | None = Header(default=None),
    x_user_role: str | None = Header(default=None),
) -> User:
    if not x_user_id:
        raise HTTPException(status_code=401, detail="Signed-in user is missing")
    if x_user_role not in ASSISTANT_ROLES:
        raise HTTPException(status_code=403, detail="Your role does not allow the assistant")
    return User(username=x_user_id, roles=frozenset({x_user_role}), supplier_ids=None)


@router.get("/internal/v1/assistant/tools")
def list_tools(user: User = Depends(assistant_user)) -> list[dict[str, Any]]:
    """Only the tools this user may run, so the model never sees the others."""
    return [
        {"name": t.name, "description": t.description, "params": t.params}
        for t in TOOLS.values()
        if t.roles & user.roles
    ]


@router.post("/internal/v1/assistant/tools/{name}")
def run_tool(
    name: str,
    args: dict[str, Any] | None = Body(default=None),
    user: User = Depends(assistant_user),
) -> dict[str, Any]:
    tool = TOOLS.get(name)
    if tool is None or not (tool.roles & user.roles):
        return {"status": "DENIED"}
    args = args or {}
    if set(args) != set(tool.params):
        expected = ", ".join(tool.params) or "no arguments"
        raise HTTPException(status_code=422, detail=f"Arguments for {name} must be: {expected}")
    with connect() as conn:
        return tool.run(user, DbCaseSource(conn), **{k: str(v) for k, v in args.items()})
