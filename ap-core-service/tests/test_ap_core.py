import hashlib
from fastapi.testclient import TestClient
import ap_core.db as db
import ap_core.main as main
from ap_core.main import app


def setup_client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "ap_core_test.sqlite3")
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "ap_core_test.sqlite3")
    return TestClient(app)


def register(client, content=b"pdf-bytes", name="invoice.pdf"):
    return client.post("/internal/v1/cases/register-upload", json={
        "source":"test", "file_name":name, "sha256":hashlib.sha256(content).hexdigest(),
        "document_ref":"test://doc/1", "created_by":"pytest"
    })


def test_exact_duplicate_returns_existing_case_and_no_second_work(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        first=register(client)
        second=register(client, name="renamed-invoice.pdf")
        assert first.status_code==200 and second.status_code==200
        assert first.json()["case_id"]==second.json()["case_id"]
        assert first.json()["duplicate"] is False
        assert second.json()["duplicate"] is True
        with db.connect() as c:
            assert c.execute("SELECT COUNT(*) FROM cases").fetchone()[0]==1
            assert c.execute("SELECT COUNT(*) FROM work_items").fetchone()[0]==1
            assert c.execute("SELECT COUNT(*) FROM audit_events WHERE event_type='DUPLICATE_UPLOAD_DETECTED'").fetchone()[0]==1


def test_agent_judgement_does_not_change_business_state(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case=register(client).json()["case_id"]
        r=client.post(f"/internal/v1/cases/{case}/agent-judgements", json={
            "agent_name":"CLASSIFIER","judgement_type":"CLASSIFICATION","payload":{"document_type":"invoice"},
            "idempotency_key":"classifier-classification-v1"
        })
        assert r.status_code==200
        assert r.json()["state_changed"] is False
        assert client.get(f"/api/v1/cases/{case}").json()["status"]=="RECEIVED"


def test_extraction_routes_to_review_on_business_duplicate(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        first=register(client, b"invoice-one").json()["case_id"]
        fields={"invoice_number":"INV-42","supplier_id":"SUP-1","supplier_name":"Supplier A","company_code":"1000","currency":"SAR","total_amount":"12500.00"}
        result=client.post(f"/internal/v1/cases/{first}/extraction-result",json={"fields":fields,"idempotency_key":"extract-case-one-v1"})
        assert result.status_code==200 and result.json()["status"]=="READY_FOR_APPROVAL"
        second=register(client, b"invoice-two").json()["case_id"]
        result2=client.post(f"/internal/v1/cases/{second}/extraction-result",json={"fields":fields,"idempotency_key":"extract-case-two-v1"})
        assert result2.status_code==200
        assert result2.json()["status"]=="NEEDS_REVIEW"
        assert result2.json()["business_duplicate"]["matched_case_id"]==first


def test_work_item_lease_and_completion(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case=register(client).json()["case_id"]
        lease=client.post("/internal/v1/work-items/lease",json={"worker_id":"worker-1"})
        assert lease.status_code==200
        work=lease.json()["work_item"]
        assert work["case_id"]==case
        done=client.post(f"/internal/v1/work-items/{work['id']}/complete",json={"worker_id":"worker-1","outcome":"SUCCEEDED","idempotency_key":"complete-work-item-v1"})
        assert done.status_code==200 and done.json()["status"]=="SUCCEEDED"


def test_transition_rejects_skipping_approval(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case=register(client).json()["case_id"]
        r=client.post(f"/internal/v1/cases/{case}/transition",json={"target_status":"POSTED","actor":"worker","reason":"skip","idempotency_key":"illegal-transition-v1"})
        assert r.status_code==409


PROCESSOR={"X-User-Id":"faizan","X-User-Role":"AP_PROCESSOR"}
APPROVER={"X-User-Id":"faizan.saleem","X-User-Role":"FINANCE_MANAGER"}
FIELDS={"invoice_number":"INV-77","supplier_name":"Supplier B","company_code":"1000","currency":"sar","total_amount":"980.50"}


def upload(client, content=b"%PDF-1.4 test invoice"):
    return client.post("/api/v1/cases/upload", headers=PROCESSOR, files={"file":("invoice.pdf",content,"application/pdf")})


def test_upload_records_the_signed_in_user_and_serves_the_document(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case=upload(client).json()["case_id"]
        assert client.get(f"/api/v1/cases/{case}").json()["created_by"]=="faizan"
        doc=client.get(f"/api/v1/cases/{case}/document")
        assert doc.status_code==200 and doc.content.startswith(b"%PDF-")
        assert upload(client, b"%PDF-1.4 other").status_code==200
        assert client.post("/api/v1/cases/upload", headers=APPROVER, files={"file":("x.pdf",b"%PDF-x","application/pdf")}).status_code==403


def test_field_correction_reroutes_the_case(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case=register(client).json()["case_id"]
        client.post(f"/internal/v1/cases/{case}/extraction-result",json={"fields":{"invoice_number":"INV-77"},"idempotency_key":"extract-partial-v1"})
        assert client.get(f"/api/v1/cases/{case}").json()["status"]=="NEEDS_REVIEW"
        r=client.patch(f"/api/v1/cases/{case}/fields",headers=PROCESSOR,json={"fields":FIELDS,"comment":"Checked against PDF"})
        assert r.status_code==200 and r.json()["status"]=="READY_FOR_APPROVAL"
        saved=client.get(f"/api/v1/cases/{case}").json()
        assert saved["currency"]=="SAR" and saved["last_edited_by"]=="faizan"
        assert saved["validation"]["agents_completed"] is True
        bad=client.patch(f"/api/v1/cases/{case}/fields",headers=PROCESSOR,json={"fields":{"total_amount":"abc"},"comment":"typo"})
        assert bad.status_code==409


def test_approval_needs_an_independent_approver(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case=register(client).json()["case_id"]
        client.post(f"/internal/v1/cases/{case}/extraction-result",json={"fields":FIELDS,"idempotency_key":"extract-full-v1"})
        assert client.post(f"/api/v1/cases/{case}/approve",headers=PROCESSOR,json={"comment":"looks fine"}).status_code==403
        r=client.post(f"/api/v1/cases/{case}/approve",headers=APPROVER,json={})
        assert r.status_code==200 and r.json()["status"]=="APPROVED"
        events=[e["event_type"] for e in client.get(f"/api/v1/cases/{case}/history").json()["items"]]
        assert events[-2:]==["STATE_TRANSITION","APPROVAL_APPROVED"]
        assert client.post(f"/api/v1/cases/{case}/reject",headers=APPROVER,json={"comment":"too late"}).status_code==409


def test_failed_processing_keeps_technical_error_out_of_the_review_reason(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case=register(client).json()["case_id"]
        work=client.post("/internal/v1/work-items/lease",json={"worker_id":"worker-1"}).json()["work_item"]
        client.post(f"/internal/v1/work-items/{work['id']}/complete",json={"worker_id":"worker-1","outcome":"FAILED","error":"ConnectError: refused","idempotency_key":"fail-work-item-v1"})
        saved=client.get(f"/api/v1/cases/{case}").json()
        assert saved["status"]=="PROCESSING_ERROR" and "ConnectError" not in saved["review_reason"]
        completed=[e for e in client.get(f"/api/v1/cases/{case}/history").json()["items"] if e["event_type"]=="WORK_ITEM_COMPLETED"][0]
        assert completed["reason"]=="Automatic processing failed." and completed["payload"]["error"]=="ConnectError: refused"


def test_return_needs_a_comment(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case=register(client).json()["case_id"]
        client.post(f"/internal/v1/cases/{case}/extraction-result",json={"fields":FIELDS,"idempotency_key":"extract-return-v1"})
        assert client.post(f"/api/v1/cases/{case}/return",headers=APPROVER,json={"comment":" "}).status_code==422
        r=client.post(f"/api/v1/cases/{case}/return",headers=APPROVER,json={"comment":"Wrong PO"})
        assert r.status_code==200 and r.json()["status"]=="RETURNED"


def test_agent_checks_are_kept_when_ap_core_routes_the_case(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case=register(client).json()["case_id"]
        client.post(f"/internal/v1/cases/{case}/extraction-result",json={"fields":FIELDS,"validation":{"checks":{"po":"matched","duplicate":"clear"}},"idempotency_key":"extract-checks-v1"})
        checks=client.get(f"/api/v1/cases/{case}").json()["validation"]["checks"]
        assert checks=={"po":"matched","duplicate":"not_checked"}


def test_failed_po_match_needs_review_but_unknown_does_not_block(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        failed=register(client, b"po-fail").json()["case_id"]
        r=client.post(f"/internal/v1/cases/{failed}/extraction-result",json={"fields":FIELDS,"validation":{"checks":{"po":"FAIL"}},"idempotency_key":"extract-po-fail-v1"})
        assert r.json()["status"]=="NEEDS_REVIEW" and "PO_MATCH_FAILED" in r.json()["blocking"]
        unknown=register(client, b"po-unknown").json()["case_id"]
        fields={**FIELDS,"invoice_number":"INV-78"}
        r=client.post(f"/internal/v1/cases/{unknown}/extraction-result",json={"fields":fields,"validation":{"checks":{"po":"UNKNOWN"}},"idempotency_key":"extract-po-unknown-v1"})
        assert r.json()["status"]=="READY_FOR_APPROVAL"


def test_sap_data_check_verdict_decides_the_route(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        match={"status":"MATCH","summary":"All invoice fields match the SAP data; the approver can approve right away."}
        case=register(client, b"verdict-match").json()["case_id"]
        r=client.post(f"/internal/v1/cases/{case}/extraction-result",json={"fields":FIELDS,"validation":{"blocking":["TRIAGE_REVIEW_REQUIRED"],"source_verdict":match},"idempotency_key":"extract-verdict-match"})
        assert r.json()["status"]=="READY_FOR_APPROVAL"
        assert client.get(f"/api/v1/cases/{case}").json()["review_reason"]==match["summary"]

        mismatch={"status":"MISMATCH","summary":"1 difference with the SAP data; review before approval."}
        case=register(client, b"verdict-mismatch").json()["case_id"]
        r=client.post(f"/internal/v1/cases/{case}/extraction-result",json={"fields":{**FIELDS,"invoice_number":"INV-91"},"validation":{"source_verdict":mismatch},"idempotency_key":"extract-verdict-mismatch"})
        assert r.json()["status"]=="NEEDS_REVIEW" and "SOURCE_DATA_MISMATCH" in r.json()["blocking"]
        assert client.get(f"/api/v1/cases/{case}").json()["review_reason"]==mismatch["summary"]


def test_full_match_reason_is_not_shown_when_ap_core_blocks(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case=register(client, b"verdict-match-missing").json()["case_id"]
        fields={k:v for k,v in FIELDS.items() if k!="company_code"}
        client.post(f"/internal/v1/cases/{case}/extraction-result",json={"fields":fields,"validation":{"source_verdict":{"status":"MATCH","summary":"approve right away"}},"idempotency_key":"extract-verdict-blocked"})
        saved=client.get(f"/api/v1/cases/{case}").json()
        assert saved["status"]=="NEEDS_REVIEW" and "approve right away" not in saved["review_reason"]


def test_progress_is_saved_only_while_processing(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case=register(client, b"progress").json()["case_id"]
        progress={"agent_trace":[{"agent":"CLASSIFIER","status":"completed"}],"source_checks":[]}
        assert client.post(f"/internal/v1/cases/{case}/progress",json=progress).json()["accepted"] is False
        client.post("/internal/v1/work-items/lease",json={"worker_id":"worker-1"})
        assert client.post(f"/internal/v1/cases/{case}/progress",json=progress).json()["accepted"] is True
        saved=client.get(f"/api/v1/cases/{case}").json()
        trace=saved["validation"]["agent_trace"]
        assert saved["status"]=="PROCESSING" and trace[0]==progress["agent_trace"][0]
        # Every agent is listed from the start; those without a result are pending.
        assert [(a["agent"],a["status"]) for a in trace[1:]]==[(name,"pending") for name in ("SCANNER","VERIFIER","SOURCE_CHECK","RECONCILER")]


def test_processor_review_is_audited_and_cannot_approve(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case = register(client).json()["case_id"]
        client.post(f"/internal/v1/cases/{case}/extraction-result", json={"fields": FIELDS, "idempotency_key": "processor-review-extract"})
        url = f"/api/v1/cases/{case}/processor/review"
        assert client.post(url, headers=APPROVER, json={}).status_code == 403
        response = client.post(url, headers=PROCESSOR, json={})
        assert response.status_code == 200 and response.json()["status"] == "READY_FOR_APPROVAL"
        saved = client.get(f"/api/v1/cases/{case}").json()
        assert saved["validation"]["processor_review"]["user_id"] == "faizan"
        assert saved["last_edited_by"] == "faizan"
        assert client.post(f"/api/v1/cases/{case}/approve", headers=PROCESSOR, json={}).status_code == 403
        assert client.post(f"/api/v1/cases/{case}/approve", headers=APPROVER, json={}).json()["status"] == "APPROVED"


def test_any_warning_blocks_review_and_approval(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        for index, validation in enumerate([
            {"checks": {"tax": "WARNING"}},
            {"checks": {"bank": "FAIL"}},
            {"confidence": .61, "source_verdict": {"status": "MATCH"}},
            {"agent_trace": [{"agent": "SCANNER", "status": "failed"}]},
            {"source_verdict": {"status": "MATCH", "comparisons": [{"check": "bank", "result": "CHECK"}]}},
        ]):
            case = register(client, f"warning-{index}".encode()).json()["case_id"]
            fields = {**FIELDS, "invoice_number": f"WARN-{index}"}
            response = client.post(f"/internal/v1/cases/{case}/extraction-result", json={"fields": fields, "validation": validation, "idempotency_key": f"warning-extract-{index}"})
            assert response.json()["status"] == "NEEDS_REVIEW"
            assert client.post(f"/api/v1/cases/{case}/processor/review", headers=PROCESSOR, json={}).status_code == 409
            # Guard even a legacy ready-for-approval record whose status conflicts with evidence.
            with db.transaction() as conn:
                conn.execute("UPDATE cases SET status='READY_FOR_APPROVAL' WHERE id=?", (case,))
            assert client.post(f"/api/v1/cases/{case}/approve", headers=APPROVER, json={}).status_code == 409


def test_flag_issue_requires_notes_and_records_exception(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case = register(client).json()["case_id"]
        client.post(f"/internal/v1/cases/{case}/extraction-result", json={"fields": FIELDS, "idempotency_key": "flag-issue-extraction"})
        url = f"/api/v1/cases/{case}/processor/flag"
        assert client.post(url, headers=PROCESSOR, json={"comment": " "}).status_code == 422
        response = client.post(url, headers=PROCESSOR, json={"comment": "Bank account differs from invoice"})
        assert response.json()["status"] == "NEEDS_REVIEW"
        saved = client.get(f"/api/v1/cases/{case}").json()
        assert saved["validation"]["processor_exception"] == "Bank account differs from invoice"
        assert client.post(f"/api/v1/cases/{case}/processor/review", headers=PROCESSOR, json={}).status_code == 409
        assert client.get(f"/api/v1/cases/{case}/history").json()["items"][-1]["event_type"] == "PROCESSOR_EXCEPTION_REPORTED"


def test_rerun_creates_new_work_and_accepts_fresh_extraction(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case = upload(client).json()["case_id"]
        work = client.post("/internal/v1/work-items/lease", json={"worker_id": "worker"}).json()["work_item"]
        client.post(f"/internal/v1/cases/{case}/extraction-result", json={"fields": FIELDS, "idempotency_key": f"extract:{case}:{work['id']}"})
        client.post(f"/internal/v1/work-items/{work['id']}/complete", json={"worker_id": "worker", "outcome": "SUCCEEDED", "idempotency_key": "first-run-complete"})
        url = f"/api/v1/cases/{case}/processor/rerun"
        assert client.post(url, headers=APPROVER, json={}).status_code == 403
        assert client.post(url, headers=PROCESSOR, json={}).json()["status"] == "RECEIVED"
        assert client.post(url, headers=PROCESSOR, json={}).status_code == 409
        next_work = client.post("/internal/v1/work-items/lease", json={"worker_id": "worker"}).json()["work_item"]
        assert next_work["id"] != work["id"] and next_work["payload"]["document_ref"]
        response = client.post(f"/internal/v1/cases/{case}/extraction-result", json={"fields": {**FIELDS, "total_amount": "123.00"}, "idempotency_key": f"extract:{case}:{next_work['id']}"})
        assert response.status_code == 200
        assert client.get(f"/api/v1/cases/{case}").json()["total_amount"] == "123.00"


def test_review_rule_history_exposes_recorded_core_results(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case = register(client).json()["case_id"]
        snapshot = [{"rule_id": "OVERALL_CONFIDENCE", "parameter": "Minimum confidence: 0.75", "observed": "0.9", "outcome": "PASS"}]
        client.post(f"/internal/v1/cases/{case}/extraction-result", json={"fields": FIELDS, "validation": {"finance_rules": snapshot}, "idempotency_key": "rule-dialog-extraction"})
        assert client.get(f"/api/v1/cases/{case}").json()["validation"]["finance_rules"] == snapshot
        public = client.get(f"/api/v1/cases/{case}/rule-results")
        assert public.status_code == 200
        assert public.json() == client.get(f"/internal/v1/cases/{case}/rule-results").json()
        assert {row["rule_code"] for row in public.json()["items"]} == {"REQUIRED_FIELDS_PRESENT", "BUSINESS_DUPLICATE"}


def test_case_stats_returns_accurate_status_and_blocker_counts(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        empty = client.get("/api/v1/cases/stats")
        assert empty.status_code == 200 and empty.json()["total"] == 0 and empty.json()["blockers"]["missing_po"] == 0

        c1 = register(client, b"stats-1").json()["case_id"]
        c2 = register(client, b"stats-2").json()["case_id"]
        client.post(f"/internal/v1/cases/{c1}/extraction-result", json={"fields": {**FIELDS, "po_number": "4500000101"}, "validation": {"confidence": 0.91}, "idempotency_key": "stats-e1"})
        client.post(f"/internal/v1/cases/{c2}/extraction-result", json={"fields": {**FIELDS, "invoice_number": "INV-2", "currency": "", "po_number": ""}, "validation": {"confidence": 0.62}, "idempotency_key": "stats-e2"})
        stats = client.get("/api/v1/cases/stats")
        assert stats.status_code == 200
        body = stats.json()
        assert body["total"] == 2
        assert body["needs_attention"] == 2
        assert body["by_status"]["READY_FOR_APPROVAL"] == 1
        assert body["by_status"]["NEEDS_REVIEW"] == 1
        assert body["blockers"]["missing_po"] == 1
        assert body["blockers"]["low_confidence"] == 1
        assert body["blockers"]["missing_fields"] == 1


def test_progress_displays_partial_data_without_routing_or_mutating_canonical_fields(tmp_path, monkeypatch):
    with setup_client(tmp_path, monkeypatch) as client:
        case = register(client).json()["case_id"]
        client.post("/internal/v1/work-items/lease", json={"worker_id": "worker"})
        progress = {"agent_trace": [{"agent": "SCANNER", "status": "completed"}], "source_checks": [],
                    "fields": {"invoice_number": "LIVE-1", "supplier_name": "Live Supplier", "line_items": [{"amount": 100}]},
                    "validation": {"ai_core": {"document_type": "invoice"}, "processor_review": {"user_id": "forged"}}}
        assert client.post(f"/internal/v1/cases/{case}/progress", json=progress).json()["accepted"] is True
        saved = client.get(f"/api/v1/cases/{case}").json()
        assert saved["status"] == "PROCESSING"
        assert saved["invoice_number"] == "LIVE-1"
        assert saved["fields"]["line_items"] == [{"amount": 100}]
        assert "processor_review" not in saved["validation"]
        with db.connect() as conn:
            assert conn.execute("SELECT invoice_number FROM cases WHERE id=?", (case,)).fetchone()[0] is None
            assert conn.execute("SELECT COUNT(*) FROM rule_results WHERE case_id=?", (case,)).fetchone()[0] == 0
        # A fresh attempt must not keep data from a previous attempt's later stages.
        client.post(f"/internal/v1/cases/{case}/progress", json={**progress, "validation": {"confidence": .95, "source_verdict": {"status": "MATCH"}}})
        client.post(f"/internal/v1/cases/{case}/progress", json=progress)
        refreshed = client.get(f"/api/v1/cases/{case}").json()
        assert "source_verdict" not in refreshed["validation"]
        assert "confidence" not in refreshed["validation"]
        client.post(f"/internal/v1/cases/{case}/extraction-result", json={"fields": FIELDS, "validation": {}, "idempotency_key": "final-after-live-progress"})
        assert client.post(f"/internal/v1/cases/{case}/progress", json=progress).json()["accepted"] is False
        final = client.get(f"/api/v1/cases/{case}").json()
        assert final["invoice_number"] == FIELDS["invoice_number"]
        assert "live_fields" not in final["validation"]
