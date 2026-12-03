from __future__ import annotations

import logging
import time
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from messages import say

from .contracts import ClassificationDecision
from .result import AgentResult, Step, build_result, make_step
from shared.status import Status

logger = logging.getLogger("sacc_agents")

AGENT = "CLASSIFIER"


class ClassifierOutcome(StrEnum):
    CLASSIFIED = "CLASSIFIED"  # a known document type
    UNRECOGNISED = "UNRECOGNISED"  # classifier answered "other"; a valid answer
    ENGINE_ERROR = "ENGINE_ERROR"  # the provider call failed
    INVALID_RESPONSE = "INVALID_RESPONSE"  # response did not match the contract


OUTCOME_STATUS: dict[ClassifierOutcome, Status] = {
    ClassifierOutcome.CLASSIFIED: Status.SUCCESS,
    ClassifierOutcome.UNRECOGNISED: Status.SUCCESS,
    ClassifierOutcome.ENGINE_ERROR: Status.FAILED,
    ClassifierOutcome.INVALID_RESPONSE: Status.FAILED,
}


class ClassifierTriageAgent:
    """CLASSIFIER: classifies an attachment and recommends the next processing path.

    The LLM provider chain does the model inference. This wrapper validates the result and
    never changes case status or makes an approval/posting decision.

    run() never raises. Every outcome, including a provider failure, comes back as an
    AgentResult, so the orchestrator decides what to do from result.status.
    """

    name = AGENT

    def __init__(self, client: Any | None = None):
        self._client = client

    def _get_client(self) -> Any:
        if self._client is None:
            from triage.providers import make_classifier_client

            self._client = make_classifier_client()
        return self._client

    def run(self, file_path: str | Path, file_name: str) -> AgentResult:
        started = time.perf_counter()

        try:
            raw = self._get_client().upload_and_process(
                str(file_path), email_metadata={"attachment_name": file_name}
            )
        except Exception as exc:
            logger.exception("CLASSIFIER provider call failed for %s", file_name)
            return self._failed(
                ClassifierOutcome.ENGINE_ERROR,
                say(
                    "CLASSIFY_ENGINE_ERROR",
                    "Classification failed: {error_type}.",
                    error_type=type(exc).__name__,
                ),
                started,
            )

        try:
            decision = ClassificationDecision.model_validate(raw).model_dump()
        except ValidationError:
            logger.exception("CLASSIFIER response invalid for %s", file_name)
            return self._failed(
                ClassifierOutcome.INVALID_RESPONSE,
                say(
                    "CLASSIFY_INVALID_RESPONSE",
                    "Classifier response did not match the expected format.",
                ),
                started,
            )

        document_type = decision.get("document_type", "other")
        if document_type == "other":
            outcome = ClassifierOutcome.UNRECOGNISED
            reason = say(
                "CLASSIFY_UNRECOGNISED",
                "Document type not recognised; no extraction will run.",
            )
        else:
            outcome = ClassifierOutcome.CLASSIFIED
            reason = say(
                "CLASSIFY_DONE",
                "Classified as {document_type}.",
                document_type=document_type,
            )

        step = make_step(
            code="CLASSIFY",
            label="Classification",
            outcome=outcome,
            outcome_status=OUTCOME_STATUS,
            mandatory=True,
            reason=reason,
            detail_ref="classification",
            detail={
                "document_type": document_type,
                "confidence": decision.get("confidence"),
            },
        )
        return build_result(
            agent=AGENT,
            steps=(step,),
            reason=reason,
            data=decision,
            duration_ms=_ms_since(started),
        )

    def _failed(
        self, outcome: ClassifierOutcome, reason: str, started: float
    ) -> AgentResult:
        step = make_step(
            code="CLASSIFY",
            label="Classification",
            outcome=outcome,
            outcome_status=OUTCOME_STATUS,
            mandatory=True,
            reason=reason,
        )
        return build_result(
            agent=AGENT,
            steps=(step,),
            reason=reason,
            duration_ms=_ms_since(started),
        )


def _ms_since(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)
