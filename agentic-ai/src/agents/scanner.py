"""SCANNER: extracts invoice fields through the configured extraction engine.

Engine-agnostic: the engine comes from triage.extraction.get_engine(), and every
result is checked against the pipeline contract. The step status is COMPLETED,
SKIPPED, or FAILED from shared.statuses. Any failure returns FAILED so the
invoice is blocked for review instead of aborting the run.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from typing import Any

from messages import say
from shared.statuses import COMPLETED, FAILED, SKIPPED
from triage.extraction import (
    ContractError,
    ExtractionError,
    get_engine,
    validate_contract,
)

logger = logging.getLogger("sacc_agents")

EXTRACTABLE = frozenset({"invoice", "credit_note"})
ALLOWED_SUFFIXES = frozenset(
    {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}
)  # confirm
MAX_FILE_BYTES = 20 * 1024 * 1024  # confirm
DEFAULT_TIMEOUT_S = 120.0
MAX_REASON_CHARS = 2000

# Engine calls run on worker threads so a hung engine can be abandoned after the timeout.
_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="scanner")


def _empty_converted() -> dict[str, Any]:
    return {
        "invoice_source": {},
        "field_locations": {},
        "line_items": [],
        "classification_extraction": [],
        "detailed_extraction": [],
    }


class ScannerExtractionAgent:
    name = "SCANNER"

    def __init__(
        self, client: Any | None = None, *, timeout_s: float = DEFAULT_TIMEOUT_S
    ):
        self._client = client
        self._timeout_s = timeout_s

    def _engine(self) -> Any:
        if self._client is None:
            self._client = get_engine()
        return self._client

    def run(
        self, file_path: str | Path, classification: Mapping[str, Any]
    ) -> dict[str, Any]:
        kind = str(classification.get("document_type") or "other").strip().lower()
        if kind not in EXTRACTABLE:
            return self._result(
                SKIPPED,
                say(
                    "SCANNER_SKIPPED_NOT_INVOICE",
                    "CLASSIFIER classified document as {kind}; SCANNER only processes invoices and credit notes.",
                    kind=kind,
                ),
            )

        path = Path(file_path)
        problem = self._input_problem(path)
        if problem:
            return self._result(FAILED, problem)

        try:
            engine = self._engine()
            future = _EXECUTOR.submit(engine.upload_and_process, file_path=str(path))
            job = self._as_job(future.result(timeout=self._timeout_s))
        except FutureTimeout:
            return self._result(
                FAILED,
                say(
                    "SCANNER_TIMEOUT",
                    "Document AI did not finish within {seconds} seconds.",
                    seconds=f"{self._timeout_s:g}",
                ),
            )
        except ExtractionError:
            logger.warning("SCANNER engine could not process %s", path.name)
            return self._result(
                FAILED,
                say(
                    "SCANNER_ENGINE_FAILED",
                    "Extraction engine could not process the document.",
                ),
            )
        except Exception:
            logger.exception("SCANNER engine call failed for %s", path.name)
            return self._result(
                FAILED, say("SCANNER_ENGINE_ERROR", "Extraction engine error.")
            )

        raw_job = {
            "id": job.get("id"),
            "status": job.get("status"),
            "engine": job.get("engine") or engine.name,
        }
        if job.get("status") != COMPLETED:
            return self._result(
                FAILED,
                say(
                    "SCANNER_JOB_STATUS",
                    "Document AI job ended with status {status}.",
                    status=job.get("status"),
                ),
                raw_job,
            )

        try:
            converted = engine.convert_results(job)
            validate_contract(converted, strict=True)
        except ContractError:
            logger.warning(
                "SCANNER result for %s failed the pipeline contract", path.name
            )
            return self._result(
                FAILED,
                say(
                    "SCANNER_BAD_FORMAT",
                    "Extraction result did not match the pipeline format.",
                ),
                raw_job,
            )
        except Exception:
            logger.exception("SCANNER result conversion failed for %s", path.name)
            return self._result(
                FAILED,
                say("SCANNER_CONVERSION_ERROR", "Result conversion error."),
                raw_job,
            )

        return self._result(
            COMPLETED,
            say(
                "SCANNER_DONE",
                "Extraction completed with {engine}.",
                engine=raw_job["engine"],
            ),
            raw_job,
            converted,
        )

    @staticmethod
    def _as_job(job: Any) -> Mapping[str, Any]:
        if not isinstance(job, Mapping):
            raise TypeError("Extraction engine returned a non-mapping job.")
        return job

    @staticmethod
    def _input_problem(path: Path) -> str | None:
        if not path.is_file():
            return say("SCANNER_FILE_NOT_FOUND", "Document file was not found.")
        if path.suffix.lower() not in ALLOWED_SUFFIXES:
            return say(
                "SCANNER_UNSUPPORTED_FILE",
                "Unsupported file type {suffix}.",
                suffix=path.suffix or "(none)",
            )
        size = path.stat().st_size
        if size == 0:
            return say("SCANNER_FILE_EMPTY", "Document file is empty.")
        if size > MAX_FILE_BYTES:
            return say(
                "SCANNER_FILE_TOO_LARGE", "Document file exceeds the size limit."
            )
        return None

    @staticmethod
    def _result(
        status: str,
        reason: str,
        raw_job: dict[str, Any] | None = None,
        converted: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "status": status,
            "reason": reason[:MAX_REASON_CHARS],
            "raw_job": raw_job or {},
            "converted": converted or _empty_converted(),
        }
