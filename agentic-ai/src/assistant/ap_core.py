"""HTTP client for AP Core's assistant tools. The service key stays on the server."""

from __future__ import annotations

from typing import Any

import httpx

from .service import AssistantUser


class ApCoreToolClient:
    def __init__(self, http: httpx.Client, base_url: str, service_key: str) -> None:
        self._http = http
        self._base = base_url.rstrip("/")
        self._key = service_key

    def _headers(self, user: AssistantUser) -> dict[str, str]:
        return {"x-ap-core-key": self._key, "x-user-id": user.user_id, "x-user-role": user.role}

    def catalog(self, user: AssistantUser) -> list[dict[str, Any]]:
        r = self._http.get(f"{self._base}/internal/v1/assistant/tools", headers=self._headers(user))
        r.raise_for_status()
        return r.json()

    def run(self, user: AssistantUser, name: str, args: dict[str, Any]) -> dict[str, Any]:
        r = self._http.post(
            f"{self._base}/internal/v1/assistant/tools/{name}",
            headers=self._headers(user),
            json=args,
        )
        if r.status_code == 422:
            return {"status": "INVALID_ARGUMENTS"}
        r.raise_for_status()
        return r.json()
