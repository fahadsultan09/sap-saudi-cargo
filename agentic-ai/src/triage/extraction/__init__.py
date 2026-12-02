"""Pluggable invoice-extraction engines (adapter pattern).

from triage.extraction import get_engine
engine = get_engine()                      # EXTRACTION_ENGINE=sap|azure|gemini|anthropic|openai|groq
job = engine.upload_and_process(file_path="invoice.pdf")
converted = engine.convert_results(job)    # identical shape for every engine
"""

from .base import (
    CanonicalEngine,
    ContractError,
    ExtractionEngine,
    ExtractionError,
    validate_contract,
)
from .factory import available_engines, get_engine, register_engine

__all__ = [
    "ExtractionEngine",
    "CanonicalEngine",
    "ExtractionError",
    "ContractError",
    "validate_contract",
    "get_engine",
    "register_engine",
    "available_engines",
]
