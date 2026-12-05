#!/usr/bin/env python3
"""Live end-to-end automation for first-approval assignment + notifications.

Hits the running AP Core on :8002 (no Keycloak). Exit 0 on success.
"""

from __future__ import annotations

import hashlib
import json
import sys
import uuid
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8002"
KEY = "local-dev-key-de2c9a51d1000cc5736354bb"
SERVICE = {"x-ap-core-key": KEY}
PROCESSOR = {**SERVICE, "X-User-Id": "e2e.processor", "X-User-Role": "AP_PROCESSOR"}
ASSIGNEE = {**SERVICE, "X-User-Id": "faizan.saleem", "X-User-Role": "FINANCE_MANAGER"}
OTHER = {**SERVICE, "X-User-Id": "other.approver", "X-User-Role": "AP_APPROVER"}


def fail(msg: str) -> None:
    print(f"FAIL: {msg}")
    sys.exit(1)


def ok(msg: str) -> None:
    print(f"OK   {msg}")


def main() -> None:
    client = httpx.Client(base_url=BASE, timeout=30.0)
    health = client.get("/health")
    if health.status_code != 200:
        fail(f"AP Core health {health.status_code}")
    ok("AP Core healthy")

    probe = client.get("/api/v1/notifications/unread-count", headers=ASSIGNEE)
    if probe.status_code == 404:
        fail("notifications API missing — restart ap-core with latest code")
    if probe.status_code != 200:
        fail(f"unread-count {probe.status_code}: {probe.text}")
    before = probe.json().get("unread", 0)
    ok(f"notifications API up (unread before={before})")

    pdf = b"%PDF-1.4 e2e-first-approval-" + uuid.uuid4().bytes
    sha = hashlib.sha256(pdf).hexdigest()
    upload = client.post(
        "/api/v1/cases/upload",
        headers=PROCESSOR,
        files={"file": ("e2e-fa.pdf", pdf, "application/pdf")},
        data={"source": "frontend"},
    )
    if upload.status_code != 200:
        fail(f"upload {upload.status_code}: {upload.text}")
    case_id = upload.json()["case_id"]
    ok(f"uploaded case {case_id}")

    # Pause after SCANNER the same way the orchestrator does.
    extract = client.post(
        f"/internal/v1/cases/{case_id}/extraction-result",
        headers=SERVICE,
        json={
            "fields": {
                "invoice_number": f"E2E-{case_id[:8]}",
                "supplier_name": "E2E SUPPLIER LLC",
                "supplier_id": "E2E-1",
                "company_code": "1000",
                "currency": "SAR",
                "total_amount": "1500.00",
                "invoice_date": "2026-12-01",
                "po_number": "4500000999",
            },
            "validation": {
                "awaiting_first_approval": True,
                "resume_state": {"stage": "after_scanner", "run_id": str(uuid.uuid4())},
                "confidence": 0.91,
            },
            "idempotency_key": f"e2e-extract-{case_id}",
        },
    )
    if extract.status_code != 200:
        fail(f"extraction-result {extract.status_code}: {extract.text}")
    if extract.json().get("status") != "PENDING_APPROVAL":
        fail(f"expected PENDING_APPROVAL, got {extract.json()}")
    ok("case paused at first approval")

    case = client.get(f"/api/v1/cases/{case_id}", headers=SERVICE).json()
    first = (case.get("validation") or {}).get("first_approval") or {}
    if first.get("status") != "PENDING" or first.get("assigned_to") != "faizan.saleem":
        fail(f"bad first_approval payload: {first}")
    ok(f"assigned_to={first['assigned_to']}")

    inbox = client.get("/api/v1/notifications?unread_only=true", headers=ASSIGNEE).json()
    match = [n for n in inbox.get("items", []) if n.get("case_id") == case_id]
    if not match:
        fail(f"no notification for case; inbox={json.dumps(inbox)[:400]}")
    note = match[0]
    if note.get("kind") != "FIRST_APPROVAL_ASSIGNED":
        fail(f"unexpected kind {note.get('kind')}")
    ok(f"assignee inbox has notification {note['id']}")

    other_inbox = client.get("/api/v1/notifications", headers=OTHER).json()
    if any(n.get("case_id") == case_id for n in other_inbox.get("items", [])):
        fail("other approver incorrectly received the notification")
    ok("notification is personal to assignee")

    filtered = client.get(
        f"/api/v1/cases?status=PENDING_APPROVAL&assigned_to=faizan.saleem",
        headers=SERVICE,
    ).json()
    if not any(item.get("id") == case_id for item in filtered.get("items", [])):
        fail("assigned_to filter did not return the case")
    ok("assigned_to filter works")

    blocked = client.post(f"/api/v1/cases/{case_id}/approve", headers=OTHER, json={})
    if blocked.status_code != 403:
        fail(f"expected 403 for other approver, got {blocked.status_code}: {blocked.text}")
    ok("non-assignee blocked from first approval")

    approved = client.post(f"/api/v1/cases/{case_id}/approve", headers=ASSIGNEE, json={})
    if approved.status_code != 200:
        fail(f"assignee approve failed {approved.status_code}: {approved.text}")
    body = approved.json()
    if body.get("status") != "RECEIVED" or body.get("stage") != "FIRST_APPROVAL":
        fail(f"unexpected approve response: {body}")
    ok("assignee first-approved; matching queued")

    after = client.get("/api/v1/notifications/unread-count", headers=ASSIGNEE).json()
    # Other unread may exist; this case's note must be cleared.
    still = client.get("/api/v1/notifications?unread_only=true", headers=ASSIGNEE).json()
    if any(n.get("case_id") == case_id for n in still.get("items", [])):
        fail("notification still unread after approval")
    ok(f"notification resolved (unread now={after.get('unread')})")

    # Mark-read / read-all smoke on a fresh note path already covered; exercise read-all endpoint.
    cleared = client.post("/api/v1/notifications/read-all", headers=ASSIGNEE)
    if cleared.status_code != 200:
        fail(f"read-all failed {cleared.status_code}")
    ok("read-all endpoint ok")

    print("\nE2E PASS: first-approval + notifications")
    print(f"case_id={case_id} sha={sha[:12]}…")


if __name__ == "__main__":
    main()
