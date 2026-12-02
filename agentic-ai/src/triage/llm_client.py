
from __future__ import annotations

import logging
import os
import random
import time
from typing import Any, Optional

import requests

from .ai_core import (
    AICoreClient,
    _MAX_COMPLETION_TOKENS,
    _POLL_TIMEOUT_SEC,
)
from .models import classification_json_schema

logger = logging.getLogger("triage_llm")

RETRYABLE_STATUS = {0, 408, 429, 500, 502, 503, 504}


class ProviderError(RuntimeError):
    def __init__(self, status: int, text: str) -> None:
        super().__init__(f"LLM request failed: {status} {text[:500]}")
        self.status = status


class LLMClient(AICoreClient):
    """OpenAI-compatible LLM client with retries and fallback providers."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout: int = _POLL_TIMEOUT_SEC,
        use_schema: bool = True,
        retries: int = 3,
        fallbacks: Optional[list[LLMClient]] = None,
    ) -> None:
        # Deliberately skip AICoreClient.__init__.
        self.api_key = api_key or os.environ["LLM_API_KEY"]

        self.base_url = (
            base_url
            or os.environ.get(
                "LLM_BASE_URL",
                "https://api.openai.com/v1",
            )
        ).rstrip("/")

        self.model = model or os.environ.get("LLM_MODEL", "gpt-4o")
        self.timeout = timeout
        self._use_schema = use_schema
        self.retries = max(1, retries)
        self.fallbacks = list(fallbacks or [])

    def _post_once(self, messages: list[dict[str, Any]]) -> str:
        def send(use_schema: bool) -> requests.Response:
            payload: dict[str, Any] = {
                "model": self.model,
                "messages": messages,
                "max_completion_tokens": _MAX_COMPLETION_TOKENS,
            }

            if use_schema:
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": "document_classification",
                        "strict": True,
                        "schema": classification_json_schema(),
                    },
                }

            try:
                return requests.post(
                    f"{self.base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise ProviderError(0, str(exc)) from exc

        resp = send(self._use_schema)

        # Retry without JSON schema only when the provider rejects it.
        if resp.status_code == 400 and self._use_schema:
            error_text = resp.text.lower()

            schema_related = any(
                term in error_text
                for term in (
                    "response_format",
                    "json_schema",
                    "json schema",
                    "structured output",
                    "unsupported parameter",
                )
            )

            if schema_related:
                logger.warning(
                    "%s does not support the requested JSON schema; "
                    "retrying without response_format",
                    self.model,
                )
                resp = send(False)

        if not resp.ok:
            raise ProviderError(resp.status_code, resp.text)

        try:
            data = resp.json()
            content = data["choices"][0]["message"].get("content")
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError(
                resp.status_code,
                f"Invalid provider response: {resp.text[:500]}",
            ) from exc

        if not isinstance(content, str) or not content.strip():
            raise ProviderError(
                resp.status_code,
                "Provider returned empty message content",
            )

        logger.info(
            "%s usage=%s",
            self.model,
            data.get("usage", {}),
        )

        return content.strip()

    def _chat(self, messages: list[dict[str, Any]]) -> str:
        last_error: Optional[Exception] = None

        # 1. Try the primary provider.
        for attempt in range(self.retries):
            try:
                result = self._post_once(messages)

                logger.info(
                    "LLM request successful: provider=%s fallback_used=False",
                    self.model,
                )

                return result

            except ProviderError as exc:
                last_error = exc

                if exc.status not in RETRYABLE_STATUS:
                    break

                if attempt < self.retries - 1:
                    wait = (2 ** attempt) + random.uniform(0, 0.5)

                    logger.warning(
                        "%s returned %s; retrying in %.2fs",
                        self.model,
                        exc.status,
                        wait,
                    )

                    time.sleep(wait)

        # 2. Try fallback providers in order.
        for fb in self.fallbacks:
            try:
                logger.warning(
                    "Falling back from %s to %s",
                    self.model,
                    fb.model,
                )

                result = fb._chat(messages)

                logger.info(
                    "LLM fallback successful: primary=%s fallback=%s",
                    self.model,
                    fb.model,
                )

                return result

            except RuntimeError as exc:
                last_error = exc
                logger.exception(
                    "Fallback provider %s failed",
                    fb.model,
                )

        raise RuntimeError(
            f"All LLM providers failed. Last error: {last_error}"
        )
