import asyncio
import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse

from agents.orchestrator import bare_po_number
from agents.result import AgentResult, Issue, Step
from shared.status import Severity, Status

from ..config import AGENT_MODE
from ..workflow import build_agent_run

router = APIRouter(prefix="/internal/v1", tags=["Internal Processing"])
logger = logging.getLogger("sacc_agents")


@router.post("/process-document")
async def process_document(
    file: UploadFile = File(...),
    file_name: str = Form(...),
    stream: bool = Form(False),
    stage: str = Form("full"),
    resume: UploadFile | None = File(None),
):
    """Run the agents on one PDF for AP Core's worker.

    stream=true answers with one JSON line per finished step ({"type": "step"}) and SAP data
    check ({"type": "check"}) as they happen, then {"type": "result", ...} with the same content
    as the normal response, or {"type": "error", "detail": ...}.

    stage="intake" stops after the SCANNER for first approval and returns validation.resume_state;
    stage="matching" with that state as the resume file continues from the VERIFIER.
    """
    if AGENT_MODE == "disabled":
        raise HTTPException(503, "Agent processing is disabled")
    if not file_name.lower().endswith(".pdf"):
        raise HTTPException(415, "Only PDF invoices are supported")

    temp_dir = TemporaryDirectory(prefix="ap-process-")
    try:
        pdf_path = await _save_pdf(file, Path(temp_dir.name))
    except HTTPException:
        temp_dir.cleanup()
        raise
    finally:
        await file.close()

    # Built per request, with the context that also runs VERIFIER (PO match), SOURCE_CHECK and
    # RECONCILER.
    orchestrator, extended_context = build_agent_run()
    if stage == "matching":
        if resume is None:
            temp_dir.cleanup()
            raise HTTPException(422, "stage=matching needs the resume file")
        resumed = json.loads(await resume.read())
        _replay(orchestrator, resumed)
        if extended_context is not None:
            extended_context = {
                **extended_context,
                "prior_invoices": resumed.get("prior_invoices") or [],
            }
        logger.warning("ORCH RESUME stage=VERIFIER file=%s", file_name)
    elif stage == "intake" and extended_context is not None:
        extended_context = {**extended_context, "stop_after_scanner": True}
        orchestrator.classifier = _Recorder(orchestrator.classifier)
        orchestrator.scanner = _Recorder(orchestrator.scanner)
    if stream:
        return StreamingResponse(
            _progress_stream(
                orchestrator, extended_context, pdf_path, file_name, temp_dir
            ),
            media_type="application/x-ndjson",
        )
    try:
        result = await run_in_threadpool(
            orchestrator.run, pdf_path, file_name, extended_context=extended_context
        )
        return _response(_with_resume_state(orchestrator, result))
    except Exception as exc:
        logger.exception("Document processing failed for %s", file_name)
        raise HTTPException(
            status_code=502,
            detail=f"Document processing failed: {type(exc).__name__}",
        ) from exc
    finally:
        temp_dir.cleanup()


# ---- first approval: keep the intake results and play them back after approval ----------------
class _Recorder:
    """An agent that remembers its result."""

    def __init__(self, agent: Any):
        self.agent, self.result = agent, None

    def run(self, *args: Any, **kwargs: Any) -> Any:
        self.result = self.agent.run(*args, **kwargs)
        return self.result


class _Replay:
    """An agent that returns an earlier result, so the PDF is not read a second time."""

    def __init__(self, result: AgentResult):
        self.result = result

    def run(self, *args: Any, **kwargs: Any) -> AgentResult:
        return self.result


def _with_resume_state(orchestrator: Any, result: Any) -> Any:
    if result.validation.get("awaiting_first_approval"):
        state = {
            name: jsonable_encoder(agent.result.to_dict()) if agent.result else None
            for name, agent in (
                ("classifier", orchestrator.classifier),
                ("scanner", orchestrator.scanner),
            )
        }
        result.validation["resume_state"] = state
    return result


def _agent_result(data: dict[str, Any]) -> AgentResult:
    steps = tuple(
        Step(
            **{
                **step,
                "status": Status(step["status"]),
                "issues": tuple(
                    Issue(i["code"], Severity(i["severity"]), i.get("message", ""))
                    for i in step.get("issues") or []
                ),
            }
        )
        for step in data.get("steps") or []
    )
    return AgentResult(**{**data, "status": Status(data["status"]), "steps": steps})


def _replay(orchestrator: Any, resume: dict[str, Any]) -> None:
    state = resume["state"]
    classifier = state.get("classifier") or {
        "agent": "CLASSIFIER",
        "status": Status.FAILED.value,
        "reason": "Classification failed at intake.",
    }
    scanner = state["scanner"]
    # Values a person corrected in AP Core while the case was waiting replace the extracted ones.
    source = scanner["data"]["converted"]["invoice_source"]
    corrected = {k: v for k, v in (resume.get("fields") or {}).items() if v}
    typed_po = bare_po_number(corrected.get("po_number"))
    if typed_po and typed_po != bare_po_number(source.get("po_number")):
        source["po_source"] = "USER"
    source.update(corrected)
    orchestrator.classifier = _Replay(_agent_result(classifier))
    orchestrator.scanner = _Replay(_agent_result(scanner))


async def _save_pdf(file: UploadFile, folder: Path) -> Path:
    pdf_path = folder / "invoice.pdf"
    size = 0
    with pdf_path.open("wb") as output:
        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > 25 * 1024 * 1024:
                raise HTTPException(413, "PDF exceeds 25 MiB")
            output.write(chunk)
    with pdf_path.open("rb") as source:
        if source.read(5) != b"%PDF-":
            raise HTTPException(415, "Invalid PDF signature")
    return pdf_path


async def _progress_stream(
    orchestrator: Any,
    extended_context: dict[str, Any] | None,
    pdf_path: Path,
    file_name: str,
    temp_dir: TemporaryDirectory,
) -> AsyncIterator[str]:
    """Runs the agents in a thread and yields their progress events as JSON lines."""
    events: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def emit(event: dict[str, Any]) -> None:
        loop.call_soon_threadsafe(events.put_nowait, event)

    def work() -> None:
        try:
            result = orchestrator.run(
                pdf_path, file_name, extended_context=extended_context, on_progress=emit
            )
            emit(
                {
                    "type": "result",
                    **_response(_with_resume_state(orchestrator, result)),
                }
            )
        except Exception as exc:
            logger.exception("Document processing failed for %s", file_name)
            emit(
                {
                    "type": "error",
                    "detail": f"Document processing failed: {type(exc).__name__}",
                }
            )

    task = loop.run_in_executor(None, work)
    try:
        while True:
            event = await events.get()
            yield json.dumps(jsonable_encoder(event)) + "\n"
            if event["type"] in {"result", "error"}:
                break
    finally:
        await task
        temp_dir.cleanup()


def _response(result: Any) -> dict[str, Any]:
    # result.extraction is the SCANNER result: the extracted document is under "data".
    converted = (result.extraction.get("data") or {}).get("converted") or {}
    invoice = converted.get("invoice_source", {})

    # Invoices rarely print the company code; as in SAP, it then comes from the matched PO.
    verdict = result.validation.get("source_verdict") or {}
    po_company_code = next(
        (
            row["sap"]
            for row in verdict.get("comparisons", [])
            if row["check"] == "company_code" and row["result"] == "NOT_ON_INVOICE"
        ),
        None,
    )

    # The PO printed on the invoice, else the one found in SAP; po_source says which.
    invoice_po = bare_po_number(invoice.get("po_number")) or None
    suggested_po = (result.validation.get("po_suggestion") or {}).get("po_number")
    po_source = (
        (invoice.get("po_source") or "INVOICE")
        if invoice_po
        else "SAP"
        if suggested_po
        else None
    )

    # AP Core's schema is deliberately explicit.
    fields = {
        "invoice_number": invoice.get("invoice_number") or None,
        "invoice_date": invoice.get("invoice_date") or None,
        "supplier_name": invoice.get("supplier_name") or None,
        "supplier_id": invoice.get("supplier_id") or invoice.get("vendor_number") or None,
        "company_code": invoice.get("company_code") or po_company_code or None,
        "currency": invoice.get("currency") or None,
        "total_amount": invoice.get("total_amount") or None,
        "po_number": invoice_po or suggested_po,
        "po_source": po_source,
        "company_name": invoice.get("company_name") or None,
        "net_amount": invoice.get("net_amount") or None,
        "tax_amount": invoice.get("tax_amount") or None,
        "line_items": converted.get("line_items", []),
        "field_locations": converted.get("field_locations", {}),
        "document_type": result.classification.get("document_type"),
    }

    return {
        "classification": result.classification,
        "extraction": result.extraction,
        "extraction_status": result.extraction.get("status"),
        "fields": fields,
        "validation": result.validation,
        "triage": result.triage,
        # Agent results exposed to the UI
        "matching": result.matching,
        "investigation": result.investigation,
        "reconciliation": result.reconciliation,
        "agent_trace": [entry.model_dump() for entry in result.agent_trace],
    }
