#!/usr/bin/env python3
"""End-to-end automation for admin branding (file-based client profile).

Runs against an isolated temp copy of clients/national-foods so the live profile
is not permanently rewritten. Exit 0 on success.
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "gateway"))

from app.auth import dependencies  # noqa: E402
from app.auth.provider import Principal, TokenSet  # noqa: E402
from app.auth.sessions import MemorySessionStore  # noqa: E402
from app.client_profile import routes as profile_routes  # noqa: E402
from app.client_profile.profile import load_profile  # noqa: E402
from app.core.errors import register_handlers  # noqa: E402


def ok(msg: str) -> None:
    print(f"OK   {msg}")


def fail(msg: str) -> None:
    print(f"FAIL: {msg}")
    sys.exit(1)


def main() -> None:
    sample = ROOT / "clients" / "national-foods"
    if not sample.is_dir():
        fail(f"missing sample profile {sample}")

    with tempfile.TemporaryDirectory() as tmp:
        profile_dir = Path(tmp) / "profile"
        shutil.copytree(sample, profile_dir)
        settings = SimpleNamespace(
            client_profile=profile_dir,
            session_cookie="ap_session",
            session_cookie_secure=False,
        )

        with patch.object(profile_routes, "get_settings", return_value=settings), patch.object(
            dependencies, "get_settings", return_value=settings
        ):
            sessions = MemorySessionStore()
            app = FastAPI()
            register_handlers(app)
            app.state.sessions = sessions
            app.state.profile = load_profile(profile_dir)
            app.include_router(profile_routes.router)
            client = TestClient(app)

            # Seed ADMIN session
            session = sessions.create(
                TokenSet("access", time.time() + 3600),
                Principal("admin", "Portal Admin", "admin@nfoods.com", ("ADMIN",)),
            )
            client.cookies.set("ap_session", session.id)

            before = client.get("/config/client").json()
            ok(f"config loaded title={before['branding']['appTitle']}")

            updated = client.put(
                "/config/client/branding",
                json={
                    "name": "E2E Foods Ltd",
                    "appTitle": "E2E Foods",
                    "appSubtitle": "E2E SUBTITLE",
                    "markText": "E2",
                    "brand": "#ABCDEF",
                    "brandDark": "#123456",
                },
            )
            if updated.status_code != 200:
                fail(f"branding update {updated.status_code}: {updated.text}")
            body = updated.json()
            if body["branding"]["appTitle"] != "E2E Foods":
                fail(f"title not updated: {body}")
            ok("branding PUT updated public config")

            saved = json.loads((profile_dir / "client.json").read_text(encoding="utf-8"))
            if saved["identity"]["clientId"] != before.get("roles") and "identity" not in saved:
                fail("identity missing after save")
            if saved["branding"]["appTitle"] != "E2E Foods":
                fail("client.json not written")
            if "identity" not in saved:
                fail("identity stripped from client.json")
            ok("client.json persisted with identity intact")

            svg = b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="5"/></svg>'
            logo = client.post(
                "/config/client/logo",
                files={"file": ("mark.svg", svg, "image/svg+xml")},
            )
            if logo.status_code != 200:
                fail(f"logo upload {logo.status_code}: {logo.text}")
            logo_body = logo.json()
            if "custom-logo.svg" not in logo_body["branding"]["logo"]:
                fail(f"unexpected logo path {logo_body['branding']['logo']}")
            if not (profile_dir / "custom-logo.svg").is_file():
                fail("custom-logo.svg missing on disk")
            ok("logo uploaded to profile folder")

            asset = client.get("/client-assets/custom-logo.svg")
            if asset.status_code != 200 or asset.content != svg:
                fail("logo asset not served")
            ok("logo served via /client-assets")

            # Processor cannot change branding
            proc = sessions.create(
                TokenSet("access", time.time() + 3600),
                Principal("faizan", "Faizan", None, ("AP_PROCESSOR",)),
            )
            client.cookies.set("ap_session", proc.id)
            denied = client.put("/config/client/branding", json={"appTitle": "Nope"})
            if denied.status_code != 403:
                fail(f"expected 403 for processor, got {denied.status_code}")
            ok("non-admin blocked")

    print("\nE2E PASS: admin branding")


if __name__ == "__main__":
    main()
