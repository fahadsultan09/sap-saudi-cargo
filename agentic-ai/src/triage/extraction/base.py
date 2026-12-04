"""The adapter contract.

ExtractionEngine  = the Target interface the pipeline already uses (same two methods as
                    DocAIClient), so ScannerExtractionAgent(client=<any engine>) just works.
CanonicalEngine   = template for new engines: implement extract() -> InvoiceExtraction and
                    everything else (confidence scoring, output conversion, contract check)
                    is shared, so all engines return the identical shape.
"""

from __future__ import annotations

import logging
import uuid
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from shared.statuses import COMPLETED

from .converter import SOURCE_KEYS, to_pipeline_format
from .documents import LoadedDocument, load_document
from .schema import InvoiceExtraction
from .verification import score_confidence

logger = logging.getLogger("triage_extraction")

CONVERTED_KEYS = (
    "classification_extraction",
    "detailed_extraction",
    "invoice_source",
    "field_locations",
    "line_items",
)
LINE_ITEM_KEYS = (
    "description",
    "quantity",
    "unit_price",
    "total_amount",
    "item_number",
    "gl_account",
    "cost_center",
    "tax_code",
    "confidence",
)


class ExtractionError(RuntimeError):
    """An engine could not produce an extraction."""


class ContractError(ValueError):
    """An engine returned something that does not match the pipeline format."""


def validate_contract(converted: dict[str, Any], strict: bool = True) -> list[str]:
    """Check the converted dict against the pipeline format. Returns the problems found;
    raises ContractError if strict and there are any."""
    problems: list[str] = []
    for k in CONVERTED_KEYS:
        if k not in converted:
            problems.append(f"missing key '{k}'")
    if not problems:
        for e in converted["classification_extraction"]:
            if not isinstance(e.get("name"), str) or e.get("type") not in (
                "string",
                "number",
            ):
                problems.append(f"bad entity {e!r}")
            elif not 0.0 <= float(e.get("confidence", -1)) <= 1.0:
                problems.append(f"entity {e['name']} confidence out of range")
        src = converted["invoice_source"]
        for k in ("file_name", *SOURCE_KEYS):
            if k not in src:
                problems.append(f"invoice_source missing '{k}'")
        for li in converted["line_items"]:
            for k in LINE_ITEM_KEYS:
                if k not in li:
                    problems.append(f"line item missing '{k}'")
                    break
    if problems and strict:
        raise ContractError("; ".join(problems[:5]))
    for p in problems:
        logger.warning("extraction contract: %s", p)
    return problems


class ExtractionEngine(ABC):
    """Target interface. Input: a file path. Output: (raw job dict, pipeline-format dict)."""

    name: str = "base"

    @abstractmethod
    def upload_and_process(
        self, file_path: str | Path, **kwargs: Any
    ) -> dict[str, Any]:
        """Process the file. Must return a dict containing at least 'id' and 'status'."""

    @abstractmethod
    def convert_results(self, raw_job: dict[str, Any]) -> dict[str, Any]:
        """Turn the dict returned by upload_and_process into the pipeline format."""


class CanonicalEngine(ExtractionEngine):
    """Template: subclasses only implement extract()."""

    native_confidence: bool = (
        False  # True if the engine returns real per-field confidence
    )

    @abstractmethod
    def extract(self, doc: LoadedDocument) -> InvoiceExtraction: ...

    def upload_and_process(
        self, file_path: str | Path, **_kwargs: Any
    ) -> dict[str, Any]:
        doc = load_document(file_path)
        logger.info("[%s] extracting %s", self.name, doc.name)
        extraction = self.extract(doc)
        report: dict[str, Any] = {}
        if not self.native_confidence:
            extraction, report = score_confidence(doc, extraction)
        return {
            "id": f"{self.name}-{uuid.uuid4().hex[:12]}",
            "status": COMPLETED,
            "engine": self.name,
            "fileName": doc.name,
            "verification": report,
            "canonical": extraction.model_dump(mode="json"),
        }

    def convert_results(self, raw_job: dict[str, Any]) -> dict[str, Any]:
        ex = InvoiceExtraction.model_validate(raw_job["canonical"])
        out = to_pipeline_format(ex, raw_job.get("fileName", ""))
        validate_contract(out, strict=True)
        return out
