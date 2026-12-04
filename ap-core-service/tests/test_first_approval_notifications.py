"""First-approval assignment, assignee authz, and in-app notifications."""

import hashlib
from fastapi.testclient import TestClient
import ap_core.db as db
import ap_core.main as main
from ap_core.main import app


PROCESSOR = {"X-User-Id": "faizan", "X-User-Role": "AP_PROCESSOR"}
ASSIGNEE = {"X-User-Id": "faizan.saleem", "X-User-Role": "FINANCE_MANAGER"}
OTHER_APPROVER = {"X-User-Id": "other.approver", "X-User-Role": "AP_APPROVER"}
FIELDS = {
    "invoice_number": "INV-FA-1",
    "supplier_name": "Supplier B",
    "supplier_id": "SUP-9",
    "company_code": "1000",
    "currency": "SAR",
    "total_amount": "980.50",
}


def setup_client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ap_core_test.sqlite3")
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "ap_core_test.sqlite3")
    monkeypatch.setattr(main, "FIRST_APPROVER", "faizan.saleem")
    return TestClient(app)


def register(client, content=b"pdf-first-approval"):
    return client.post(
        "/internal/v1/cases/register-upload",
        json={
            "source": "test",
            "file_name": "invoice.pdf",
            "sha256": hashlib.sha256(content).hexdigest(),
            "document_ref": "test://doc/fa-1",
            "created_by": "faizan",
        },
    )


def pause_for_first_approval(client, case_id):
    # Documents row is required for _approve_first to resume matching.
    with db.transaction() as c:
        c.execute(
            "INSERT INTO documents(id,case_id,storage_key,file_name,content_type,size_bytes,sha256,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (
                "doc-fa-1",
                case_id,
                f"store/{case_id}.pdf",
                "invoice.pdf",
                "application/pdf",
                12,
                hashlib.sha256(b"pdf-first-approval").hexdigest(),
                db.now(),
            ),
        )
    return client.post(
        f"/internal/v1/cases/{case_id}/extraction-result",
        json={
            "fields": FIELDS,
            "validation": {
                "awaiting_first_approval": True,
                "resume_state": {"stage": "after_scanner"},
            },
            "idempotency_key": f"extract-fa-{case_id}",
        },
    )


def test_first_approval_creates_notification_and_enforces_assignee(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case = register(client).json()["case_id"]
        paused = pause_for_first_approval(client, case)
        assert paused.status_code == 200
        assert paused.json()["status"] == "PENDING_APPROVAL"

        saved = client.get(f"/api/v1/cases/{case}").json()
        assert saved["validation"]["first_approval"]["status"] == "PENDING"
        assert saved["validation"]["first_approval"]["assigned_to"] == "faizan.saleem"

        inbox = client.get("/api/v1/notifications", headers=ASSIGNEE).json()
        assert inbox["unread"] == 1
        assert inbox["items"][0]["kind"] == "FIRST_APPROVAL_ASSIGNED"
        assert inbox["items"][0]["case_id"] == case

        mine = client.get(
            f"/api/v1/cases?status=PENDING_APPROVAL&assigned_to=faizan.saleem"
        ).json()
        assert mine["total"] == 1 and mine["items"][0]["id"] == case

        blocked = client.post(
            f"/api/v1/cases/{case}/approve", headers=OTHER_APPROVER, json={}
        )
        assert blocked.status_code == 403

        approved = client.post(
            f"/api/v1/cases/{case}/approve", headers=ASSIGNEE, json={}
        )
        assert approved.status_code == 200
        body = approved.json()
        assert body["status"] == "RECEIVED"
        assert body["stage"] == "FIRST_APPROVAL"

        after = client.get("/api/v1/notifications/unread-count", headers=ASSIGNEE).json()
        assert after["unread"] == 0


def test_mark_notification_read(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case = register(client, b"pdf-note-read").json()["case_id"]
        pause_for_first_approval(client, case)
        inbox = client.get("/api/v1/notifications", headers=ASSIGNEE).json()
        note_id = inbox["items"][0]["id"]
        marked = client.post(
            f"/api/v1/notifications/{note_id}/read", headers=ASSIGNEE
        ).json()
        assert marked["ok"] is True and marked["unread"] == 0
        # Other users cannot see or clear this inbox
        other = client.get("/api/v1/notifications", headers=OTHER_APPROVER).json()
        assert other["total"] == 0
