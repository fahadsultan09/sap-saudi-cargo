"""Anthropic Claude."""

from __future__ import annotations

import os

from ..documents import LoadedDocument
from ..llm_common import LLMEngine, PROMPT, SYSTEM, with_retry


class AnthropicEngine(LLMEngine):
    name = "anthropic"

    def complete(self, doc: LoadedDocument) -> str:
        import anthropic

        client = anthropic.Anthropic(
            api_key=os.environ["ANTHROPIC_API_KEY"],
            max_retries=0,
            timeout=float(os.getenv("ANTHROPIC_TIMEOUT_SEC", "60")),
        )
        if self.use_text(doc):
            content = [{"type": "text", "text": self.text_prompt(doc)}]
        else:
            content = [
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": mt, "data": b64},
                }
                for mt, b64 in doc.images[:5]
            ] + [{"type": "text", "text": PROMPT}]
        resp = with_retry(
            lambda: client.messages.create(
                model=os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5"),
                max_tokens=4096,
                temperature=0,
                system=SYSTEM,
                messages=[{"role": "user", "content": content}],
            )
        )
        return "".join(b.text for b in resp.content if b.type == "text")
