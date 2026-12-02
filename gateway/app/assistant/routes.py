"""POST /api/v1/assistant/query: the gateway checks the signed-in user and forwards the question to the
agent service. The gateway does no LLM work and does not read AP Core's data itself."""

from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..auth.dependencies import current_session
from ..auth.sessions import Session

AGENT_URL = os.getenv("AGENT_URL", "http://127.0.0.1:8001").rstrip("/")

router = APIRouter(prefix="/api/v1/assistant", tags=["assistant"])


class QueryIn(BaseModel):
    question: str = Field(min_length=1, max_length=500)


@router.post("/query")
async def query(body: QueryIn, request: Request, session: Session = Depends(current_session)) -> Any:
    role = request.app.state.profile.primary_role(session.principal.roles)
    if not role:
        raise HTTPException(status_code=403, detail="Your account has no AP role")
    try:
        upstream = await request.app.state.http.post(
            f"{AGENT_URL}/api/v1/assistant/query",
            json={"question": body.question},
            headers={"X-User-Id": session.principal.user_id, "X-User-Role": role},
            timeout=60.0,
        )
    except Exception:
        raise HTTPException(status_code=502, detail="The assistant could not be reached. Try again.")
    if upstream.status_code >= 500:
        raise HTTPException(status_code=502, detail="The assistant could not answer. Try again.")
    return JSONResponse(status_code=upstream.status_code, content=upstream.json())