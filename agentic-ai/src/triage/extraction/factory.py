"""Engine registry. Choose the engine by name or via EXTRACTION_ENGINE; the pipeline never
imports a concrete engine, and SDKs for unused engines are never imported."""

from __future__ import annotations

import importlib
import os
from typing import Any, Callable

from .base import ExtractionEngine

try:  # loads config/.env and exposes the default engine
    from .. import config as _cfg  # type: ignore
except Exception:  # noqa: BLE001  (standalone use / tests)
    _cfg = None

_BUILTIN = {
    "sap": ("sap", "SapDocAIEngine"),
    "azure": ("azure", "AzureDocIntelligenceEngine"),
    "gemini": ("gemini", "GeminiEngine"),
    "anthropic": ("anthropic_engine", "AnthropicEngine"),
    "openai": ("openai_engine", "OpenAIEngine"),
    "groq": ("openai_engine", "GroqEngine"),
}
_CUSTOM: dict[str, Callable[..., ExtractionEngine]] = {}


def register_engine(name: str, factory: Callable[..., ExtractionEngine]) -> None:
    """Add your own engine (any class/callable returning an ExtractionEngine)."""
    _CUSTOM[name.lower()] = factory


def available_engines() -> list[str]:
    return sorted({*_BUILTIN, *_CUSTOM})


def get_engine(name: str | None = None, **kwargs: Any) -> ExtractionEngine:

    print("EXTRACTION_ENGINE:", os.getenv("EXTRACTION_ENGINE"))
    key = (
        (
            name
            or os.getenv("EXTRACTION_ENGINE")
            or getattr(_cfg, "EXTRACTION_ENGINE", "")
            or "sap"
        )
        .strip()
        .lower()
    )
    if key in _CUSTOM:
        return _CUSTOM[key](**kwargs)
    if key not in _BUILTIN:
        raise ValueError(
            f"Unknown extraction engine '{key}'. Available: {', '.join(available_engines())}"
        )
    module, cls = _BUILTIN[key]
    mod = importlib.import_module(f".engines.{module}", package=__package__)
    return getattr(mod, cls)(**kwargs)
