"""OpenAI and Groq (Groq exposes an OpenAI-compatible API, so one class serves both)."""

from __future__ import annotations

import os

from ..documents import LoadedDocument
from ..llm_common import LLMEngine, PROMPT, SYSTEM, with_retry


class OpenAIEngine(LLMEngine):
    name = "openai"
    key_env = "OPENAI_API_KEY"
    base_url: str | None = None

    def models(self, use_text: bool) -> str:
        return os.getenv("OPENAI_MODEL", "gpt-4o-mini")

    def complete(self, doc: LoadedDocument) -> str:
        from openai import OpenAI

        client = OpenAI(
            api_key=os.environ[self.key_env],
            base_url=self.base_url,
            max_retries=0,
            timeout=float(os.getenv("EXTRACTION_LLM_TIMEOUT_SEC", "60")),
        )
        as_text = self.use_text(doc)
        user = (
            self.text_prompt(doc)
            if as_text
            else [{"type": "text", "text": PROMPT}]
            + [
                {"type": "image_url", "image_url": {"url": f"data:{mt};base64,{b64}"}}
                for mt, b64 in doc.images[:5]
            ]
        )
        resp = with_retry(
            lambda: client.chat.completions.create(
                model=self.models(as_text),
                temperature=0,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": SYSTEM},
                    {"role": "user", "content": user},
                ],
            )
        )
        return resp.choices[0].message.content or ""


class GroqEngine(OpenAIEngine):
    name = "groq"
    key_env = "GROQ_API_KEY"
    base_url = "https://api.groq.com/openai/v1"

    def models(self, use_text: bool) -> str:
        return (
            os.getenv("GROQ_TEXT_MODEL", "llama-3.3-70b-versatile")
            if use_text
            else os.getenv(
                "GROQ_VISION_MODEL", "meta-llama/llama-4-scout-17b-16e-instruct"
            )
        )
