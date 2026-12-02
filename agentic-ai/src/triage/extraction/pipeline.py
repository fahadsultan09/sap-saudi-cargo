"""Engine-agnostic equivalent of doc_ai.run_triage_with_doc_ai()."""

from __future__ import annotations

import os
from typing import Any, Optional

from .factory import get_engine


def run_triage_with_engine(
    file_path: str, *, engine: Optional[str] = None, **engine_kwargs: Any
) -> dict[str, Any]:
    from ..runner import run_triage  # existing triage pipeline

    eng = get_engine(engine, **engine_kwargs)
    job = eng.upload_and_process(file_path=file_path)
    converted = eng.convert_results(job)
    result = run_triage(
        classification_extraction=converted["classification_extraction"],
        detailed_extraction=converted["detailed_extraction"],
        line_items=converted["line_items"] or None,
        file_name=converted["invoice_source"].get("file_name")
        or os.path.basename(file_path),
    )
    result["extraction_engine"] = {
        "engine": eng.name,
        "job_id": job.get("id", ""),
        "status": job.get("status", ""),
    }
    return result
