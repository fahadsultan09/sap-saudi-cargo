
from __future__ import annotations

import os

from .llm_client import LLMClient


GEMINI_OPENAI_BASE = (
    "https://generativelanguage.googleapis.com/v1beta/openai"
)

NVIDIA_BASE = "https://integrate.api.nvidia.com/v1"

GROQ_BASE = "https://api.groq.com/openai/v1"


def _build(name: str) -> LLMClient:

    if name == "gemini":
        return LLMClient(
            api_key=os.environ["GEMINI_API_KEY"],
            base_url=GEMINI_OPENAI_BASE,
            model=os.environ["GEMINI_MODEL"],
        )

    if name == "nvidia":
        return LLMClient(
            api_key=os.environ["NVIDIA_API_KEY"],
            base_url=NVIDIA_BASE,
            model=os.environ["NVIDIA_VISION_MODEL"],
        )

    if name == "groq":
        return LLMClient(
            api_key=os.environ["GROQ_API_KEY"],
            base_url=GROQ_BASE,
            model=os.environ["GROQ_MODEL"],
        )

    raise ValueError(f"Unknown classifier provider: {name!r}")


def make_classifier_client() -> LLMClient:
    """
    Create a vision-capable classifier client.

    First provider is primary.
    Remaining providers are fallbacks in configured order.
    """

    names = [
        provider.strip().lower()
        for provider in os.environ.get(
            "CLASSIFIER_PROVIDERS",
            "gemini,nvidia,groq",
        ).split(",")
        if provider.strip()
    ]

    if not names:
        raise ValueError(
            "No classifier providers configured. "
            "Set CLASSIFIER_PROVIDERS in your environment."
        )

    # Avoid duplicate providers.
    names = list(dict.fromkeys(names))

    clients = [_build(name) for name in names]

    primary = clients[0]
    primary.fallbacks = clients[1:]

    return primary
