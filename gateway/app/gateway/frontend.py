"""Serves the React SPA through the gateway, so users open one address (as with SAP's App Router).

Development: requests are forwarded to the Vite dev server (FRONTEND_URL).
Production: the built dist folder (FRONTEND_DIR) is served with SPA history fallback.
"""

from __future__ import annotations

from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse

from ..config import Settings
from ..core.errors import UpstreamUnavailable

RETURNED_HEADERS = {"content-type", "cache-control", "etag", "last-modified"}
RESERVED_PREFIXES = ("api/", "auth/", "config/", "client-assets/", "health")


def mount_frontend(app: FastAPI, settings: Settings) -> None:
    """Registered last: everything the other routes do not handle is the UI."""
    if settings.frontend_dir:
        root = settings.frontend_dir.resolve()
        index_html = root / "index.html"

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str) -> FileResponse:
            clean = path.lstrip("/")
            if any(clean == p.rstrip("/") or clean.startswith(p) for p in RESERVED_PREFIXES):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (root / clean).resolve() if clean else index_html
            if clean and candidate.is_relative_to(root) and candidate.is_file():
                return FileResponse(candidate)
            if clean.startswith("assets/"):
                raise HTTPException(status_code=404, detail="Asset not found")
            return FileResponse(index_html)

        return
    if not settings.frontend_url:
        return
    base_url = settings.frontend_url.rstrip("/")

    @app.get("/{path:path}", include_in_schema=False)
    async def frontend(path: str, request: Request) -> Response:
        url = f"{base_url}/{path}" + (f"?{request.url.query}" if request.url.query else "")
        try:
            upstream = await request.app.state.http.get(
                url,
                headers={
                    "x-forwarded-host": request.url.netloc,
                    "x-forwarded-proto": request.url.scheme,
                },
            )
        except httpx.HTTPError as exc:
            raise UpstreamUnavailable(
                "The application screens are not available right now. Please try again shortly."
            ) from exc
        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            headers={
                name: value
                for name, value in upstream.headers.items()
                if name.lower() in RETURNED_HEADERS
            },
        )
