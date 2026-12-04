"""Admin branding updates write client.json + logo files (no DB)."""

from __future__ import annotations

import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import dependencies
from app.auth.provider import Principal, TokenSet
from app.auth.sessions import MemorySessionStore
from app.client_profile import routes as profile_routes
from app.client_profile.profile import load_profile
from app.core.errors import register_handlers

ROOT = Path(__file__).resolve().parents[2]
SAMPLE_PROFILE = ROOT / "clients" / "national-foods"


class BrandingAdminTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        shutil.copytree(SAMPLE_PROFILE, self.tmp / "profile", dirs_exist_ok=True)
        # Avoid mutating the real national-foods client during tests.
        profile_dir = self.tmp / "profile"
        for name in ("custom-logo.png", "custom-logo.svg", "custom-logo.jpg"):
            path = profile_dir / name
            if path.exists():
                path.unlink()

        self.settings = SimpleNamespace(
            client_profile=profile_dir,
            session_cookie="ap_session",
            session_cookie_secure=False,
        )
        self.addCleanup(patch.stopall)
        patch.object(profile_routes, "get_settings", return_value=self.settings).start()
        patch.object(dependencies, "get_settings", return_value=self.settings).start()

        self.sessions = MemorySessionStore()
        app = FastAPI()
        register_handlers(app)
        app.state.sessions = self.sessions
        app.state.profile = load_profile(profile_dir)
        app.include_router(profile_routes.router)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def _login(self, roles=("ADMIN",), user_id="admin"):
        tokens = TokenSet("access", time.time() + 3600)
        principal = Principal(user_id, "Admin User", "admin@nfoods.com", roles)
        session = self.sessions.create(tokens, principal)
        self.client.cookies.set("ap_session", session.id)
        return session

    def test_public_config_readable_without_login(self):
        response = self.client.get("/config/client")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["branding"]["appTitle"], "National Foods")
        self.assertTrue(body["branding"]["logo"].startswith("/client-assets/"))

    def test_non_admin_cannot_update_branding(self):
        self._login(roles=("AP_PROCESSOR",), user_id="faizan")
        response = self.client.put(
            "/config/client/branding",
            json={"appTitle": "Hacked Foods"},
        )
        self.assertEqual(response.status_code, 403)

    def test_admin_updates_branding_file(self):
        self._login()
        response = self.client.put(
            "/config/client/branding",
            json={
                "name": "NF Demo Co",
                "appTitle": "NF Demo",
                "appSubtitle": "TEST SUBTITLE",
                "markText": "ND",
                "brand": "#112233",
                "brandDark": "#010203",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["name"], "NF Demo Co")
        self.assertEqual(body["branding"]["appTitle"], "NF Demo")
        self.assertEqual(body["branding"]["colors"]["brand"], "#112233")

        saved = json.loads((self.settings.client_profile / "client.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["name"], "NF Demo Co")
        self.assertEqual(saved["branding"]["appTitle"], "NF Demo")
        self.assertIn("identity", saved)  # identity preserved
        # Live profile on the app was reloaded
        public = self.client.get("/config/client").json()
        self.assertEqual(public["branding"]["appTitle"], "NF Demo")

    def test_admin_uploads_logo(self):
        self._login()
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10" fill="red"/></svg>'
        response = self.client.post(
            "/config/client/logo",
            files={"file": ("logo.svg", svg, "image/svg+xml")},
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["branding"]["logo"].endswith("custom-logo.svg"))
        logo_path = self.settings.client_profile / "custom-logo.svg"
        self.assertTrue(logo_path.is_file())
        self.assertEqual(logo_path.read_bytes(), svg)
        asset = self.client.get("/client-assets/custom-logo.svg")
        self.assertEqual(asset.status_code, 200)
        self.assertEqual(asset.content, svg)


if __name__ == "__main__":
    unittest.main()
