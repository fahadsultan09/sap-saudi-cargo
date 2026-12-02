"""LLM chat with tool calling for the AP assistant.

ASSISTANT_LLM_PROVIDERS sets the provider(s) that answer users, in order (default "groq"). If one fails,
the next is tried.
ASSISTANT_COMPARE_PROVIDERS lists providers that answer the same questions in the background, for
comparison only. Their answers are logged and never shown to users.
Every provider uses an OpenAI-compatible endpoint, so one client class serves all of them."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

from .service import ChatReply, ToolCall

log = logging.getLogger("assistant.llm")


@dataclass(frozen=True)
class ProviderSpec:
    base_url: str
    key_env: str
    model_env: str
    default_model: str | None = None


PROVIDERS: dict[str, ProviderSpec] = {
    "groq": ProviderSpec("https://api.groq.com/openai/v1", "GROQ_API_KEY", "GROQ_MODEL", "openai/gpt-oss-120b"),
    "gemini": ProviderSpec("https://generativelanguage.googleapis.com/v1beta/openai/", "GEMINI_API_KEY", "GEMINI_MODEL"),
    "nvidia": ProviderSpec("https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY", "NVIDIA_MODEL"),
}


_STANDARD_CALL_FIELDS = {"id", "type", "function", "index"}


def _provider_fields(call: Any) -> dict[str, Any]:
    """Fields a provider added to a tool call beyond the OpenAI format (Gemini's thought_signature).
    Read from the whole call, so they are found whether the SDK keeps them as extras or not."""
    if hasattr(call, "model_dump"):
        raw = call.model_dump(exclude_none=True)
    elif isinstance(call, dict):
        raw = call
    else:
        raw = {}
    return {k: v for k, v in raw.items() if k not in _STANDARD_CALL_FIELDS}


class ProviderChat:
    def __init__(self, name: str, client: Any = None, model: str | None = None) -> None:
        spec = PROVIDERS[name]
        self.name = name
        self.model = model or os.getenv(spec.model_env) or spec.default_model
        if not self.model:
            raise ValueError(f"Set {spec.model_env} for the {name} assistant provider")
        if client is None:
            from openai import OpenAI

            client = OpenAI(
                api_key=os.environ[spec.key_env],
                base_url=spec.base_url,
                max_retries=0,
                timeout=float(os.getenv("ASSISTANT_LLM_TIMEOUT_SEC", "30")),
            )
        self._client = client

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ChatReply:
        from triage.extraction.llm_common import with_retry

        resp = with_retry(lambda: self._client.chat.completions.create(
            model=self.model,
            temperature=0,
            messages=messages,
            tools=tools or None,
        ))
        msg = resp.choices[0].message
        calls = [
            ToolCall(
                id=c.id,
                name=c.function.name,
                arguments=c.function.arguments or "{}",
                extra=_provider_fields(c),
            )
            for c in (msg.tool_calls or [])
        ]
        if self.name == "gemini" and any(not call.extra for call in calls):
            log.warning("gemini tool call has no provider fields; thought_signature may be missing")
        return ChatReply(content=msg.content or "", tool_calls=calls)


class FallbackChat:
    """Tries each provider in order. Raises the last error only when every provider fails."""

    def __init__(self, chats: list[Any]) -> None:
        if not chats:
            raise ValueError("No assistant LLM provider is configured. Set ASSISTANT_LLM_PROVIDERS and its API key.")
        self._chats = chats

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ChatReply:
        last: Exception | None = None
        for chat in self._chats:
            try:
                return chat.complete(messages, tools)
            except Exception as exc:  # noqa: BLE001 - any provider failure moves on to the next one
                log.warning("Assistant provider %s failed: %s", getattr(chat, "name", "?"), exc)
                last = exc
        assert last is not None
        raise last


def _names(var: str, default: str) -> list[str]:
    return [n.strip().lower() for n in os.getenv(var, default).split(",") if n.strip()]


def build_chats(names: list[str]) -> list[ProviderChat]:
    """One ProviderChat per configured name. Names without a key or model are skipped with a warning."""
    chats = []
    for name in names:
        if name not in PROVIDERS:
            raise ValueError(f"Unknown assistant provider '{name}'. Choose from: {', '.join(PROVIDERS)}")
        if not os.getenv(PROVIDERS[name].key_env):
            log.warning("Skipping assistant provider %s: %s is not set", name, PROVIDERS[name].key_env)
            continue
        try:
            chats.append(ProviderChat(name))
        except ValueError as exc:
            log.warning("Skipping assistant provider %s: %s", name, exc)
    return chats


def chat_from_env() -> FallbackChat:
    """The provider(s) that answer users."""
    return FallbackChat(build_chats(_names("ASSISTANT_LLM_PROVIDERS", "groq")))


def compare_chats_from_env() -> list[ProviderChat]:
    """Providers that run in the background for comparison. Providers already answering users are left out."""
    answering = set(_names("ASSISTANT_LLM_PROVIDERS", "groq"))
    names = [n for n in _names("ASSISTANT_COMPARE_PROVIDERS", "gemini,nvidia") if n not in answering]
    return build_chats(names)