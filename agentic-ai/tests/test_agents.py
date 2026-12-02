from __future__ import annotations

from agents.contracts import ClassificationDecision
from agents.scanner import ScannerExtractionAgent
from agents.orchestrator import APAgentOrchestrator
from agents.classifier import ClassifierTriageAgent
from triage.extraction.converter import to_pipeline_format
from triage.extraction.schema import InvoiceExtraction


class FakeAICore:
    def upload_and_process(self, file_path, email_metadata=None):
        return {
            "document_type": "invoice",
            "confidence": 0.94,
            "reason": "Invoice layout and amount due detected.",
        }


class FakeDocAI:
    def upload_and_process(self, file_path):
        return {"id": "job-123", "status": "completed", "engine": "fake-docai", "extraction": {}}

    @staticmethod
    def convert_results(raw):
        return to_pipeline_format(InvoiceExtraction(), file_name="invoice.pdf")


class FakeRules:
    def run(self, *, file_name, classification, converted):
        return {
            "document_type": "INVOICE",
            "review_required": True,
            "review_reason": "Required fields need review",
            "missing_fields": ["invoice_number"],
            "extracted_header_fields": {},
            "line_items": [],
            "confidence": 0.5,
        }


def test_classifier_validates_classification_output():
    result = ClassifierTriageAgent(client=FakeAICore()).run("invoice.pdf", "invoice.pdf")
    parsed = ClassificationDecision.model_validate(result)
    assert parsed.document_type == "invoice"
    assert parsed.confidence == 0.94


def test_scanner_skips_non_invoice_documents():
    scanner = ScannerExtractionAgent(client=FakeDocAI())
    result = scanner.run("statement.pdf", {"document_type": "statement_of_account"})
    assert result["status"] == "skipped"
    assert result["raw_job"] == {}


def test_orchestrator_runs_classifier_scanner_and_deterministic_rules(tmp_path):
    pdf_path = tmp_path / "invoice.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 sample invoice")
    flow = APAgentOrchestrator(
        classifier=ClassifierTriageAgent(client=FakeAICore()),
        scanner=ScannerExtractionAgent(client=FakeDocAI()),
        rules=FakeRules(),
    )
    result = flow.run(pdf_path, "invoice.pdf")
    assert [x.agent for x in result.agent_trace] == ["CLASSIFIER", "SCANNER", "FINANCE_RULES"]
    assert result.classification["document_type"] == "invoice"
    assert result.validation["blocking"] == ["TRIAGE_REVIEW_REQUIRED"]
    assert result.validation["document_ai_job_id"] == "job-123"


def test_orchestrator_emits_incremental_data_after_each_agent(tmp_path):
    pdf_path = tmp_path / "invoice.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 sample invoice")
    events = []
    flow = APAgentOrchestrator(
        classifier=ClassifierTriageAgent(client=FakeAICore()),
        scanner=ScannerExtractionAgent(client=FakeDocAI()),
        rules=FakeRules(),
    )
    flow.run(pdf_path, "invoice.pdf", on_progress=events.append)
    snapshots = [event for event in events if event["type"] == "data"]
    assert len(snapshots) == 3
    assert snapshots[0]["document"]["document_type"] == "invoice"
    assert "fields" not in snapshots[0]
    assert snapshots[1]["extraction_status"] == "completed"
    assert "fields" in snapshots[1]
    assert snapshots[2]["review_required"] is True
    assert snapshots[2]["missing_fields"] == ["invoice_number"]


def test_mock_agents_do_not_fabricate_invoice_values():
    from agents.mock_agents import MockClassifierAgent, MockScannerAgent

    classifier = MockClassifierAgent().run("/tmp/invoice.pdf", "invoice.pdf")
    scanner = MockScannerAgent().run("/tmp/invoice.pdf", classifier)
    assert classifier["mode"] == "mock"
    assert scanner["status"] == "completed"
    assert scanner["converted"]["detailed_extraction"] == []
