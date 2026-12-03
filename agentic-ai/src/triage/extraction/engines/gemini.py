"""Google Gemini. Timeout, retry on transient errors, fallback models, empty-output handling."""

from __future__ import annotations

import base64
import logging
import os
import threading
import time

from ..documents import LoadedDocument
from ..llm_common import LLMEngine, SYSTEM, PROMPT, is_transient, parse_llm_json

logger = logging.getLogger("triage_extraction")
_last_call: dict[str, float] = {}
_call_lock = threading.Lock()


class GeminiEngine(LLMEngine):
    name = "gemini"

    def complete(self, doc: LoadedDocument) -> str:
        from google import genai
        from google.genai import types

        client = genai.Client(
            api_key=os.environ["GEMINI_API_KEY"],
            http_options=types.HttpOptions(
                timeout=int(float(os.getenv("GEMINI_TIMEOUT_S", "60")) * 1000),
                retryOptions=types.HttpRetryOptions(attempts=1),
            ),
        )
        if self.use_text(doc):
            contents = self.text_prompt(doc)
        else:
            contents = [
                types.Part.from_bytes(data=base64.b64decode(b64), mime_type=mt)
                for mt, b64 in doc.images[:5]
            ] + [PROMPT]

        primary = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
        fallbacks = [
            m.strip()
            for m in os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.8-flash").split(",")
            if m.strip()
        ]
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM,
            temperature=0,
            response_mime_type="application/json",
            max_output_tokens=int(os.getenv("GEMINI_MAX_OUTPUT_TOKENS", "8192")),
        )
        gap = float(os.getenv("GEMINI_MIN_INTERVAL_SEC", "0"))

        errors: list[str] = []
        for model in dict.fromkeys([primary, *fallbacks]):
            for attempt in range(3):
                try:
                    with (
                        _call_lock
                    ):  # the scanner runs several threads; keep the rate limit shared
                        wait = _last_call.get(model, 0) + gap - time.time()
                        if wait > 0:
                            time.sleep(wait)
                        _last_call[model] = time.time()
                    resp = client.models.generate_content(
                        model=model, contents=contents, config=config
                    )
                    if not resp.text:
                        cand = resp.candidates[0] if resp.candidates else None
                        raise ValueError(
                            f"empty text, finish_reason={getattr(cand, 'finish_reason', None)}"
                        )

                    parse_llm_json(
                        resp.text
                    )  # truncated or invalid JSON -> try the next model
                    return resp.text
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{model}: {type(e).__name__} {str(e)[:120]}")
                    logger.warning("[gemini] %s", errors[-1])
                    if is_transient(e) and attempt < 2:
                        time.sleep(2 * 2**attempt)
                        continue
                    break
        raise RuntimeError("Gemini failed on all models: " + " | ".join(errors))
