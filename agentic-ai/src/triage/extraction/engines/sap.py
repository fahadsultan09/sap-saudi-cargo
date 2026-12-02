"""SAP Document AI engine: adapter around the existing DocAIClient (doc_ai.py is unchanged)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from shared.statuses import COMPLETED, FAILED

from ..base import ExtractionEngine, ExtractionError

logger = logging.getLogger("triage_extraction")

# SAP job statuses that mean extraction finished. Confirm against doc_ai.py.
SAP_DONE_STATUSES = frozenset({"DONE", "COMPLETED", "SUCCEEDED"})


class SapDocAIEngine(ExtractionEngine):
    name = "sap"
    native_confidence = True

    def __init__(self, client: Any | None = None, cred_file: str | None = None) -> None:
        self._client = client
        self._cred_file = cred_file

    @property
    def client(self) -> Any:
        if self._client is None:
            from triage.doc_ai import (
                DocAIClient,
            )  # lazy: only needed for the SAP engine

            self._client = DocAIClient(cred_file=self._cred_file)
        return self._client

    def upload_and_process(
        self, file_path: str | Path, **_kwargs: Any
    ) -> dict[str, Any]:
        try:
            raw = self.client.upload_and_process(file_path=str(file_path))
        except ExtractionError:
            raise
        except Exception as exc:
            logger.exception(
                "SAP Document AI request failed for %s", Path(file_path).name
            )
            raise ExtractionError(
                f"SAP Document AI request failed: {type(exc).__name__}"
            ) from exc

        sap_status = str(raw.get("status") or "").strip().upper()
        return {
            "id": raw.get("id"),
            "status": COMPLETED if sap_status in SAP_DONE_STATUSES else FAILED,
            "engine": self.name,
            "sap_status": raw.get("status"),
            "raw": raw,  # original SAP job, passed back unchanged to convert_results
        }

    def convert_results(self, job: dict[str, Any]) -> dict[str, Any]:
        raw = job.get("raw")
        if raw is None:
            raise ExtractionError("SAP job has no original payload to convert")
        # No contract check here: the scanner validates every engine's output strictly.
        return self.client.convert_results(raw)
