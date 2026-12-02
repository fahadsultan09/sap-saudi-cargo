"""Business-friendly wording for the messages the agents return.

The catalog (clients/<client>/messages.json, written from the reviewed Excel catalog by
clients/import_messages.py) is read ONCE when the service starts. Agents build a message with
`say(code, default, **values)`: one dictionary lookup plus filling in the placeholders, no second pass over
the response. If a code is not in the catalog, `default` (the technical wording kept in the code) is used.

Another client = another messages.json, chosen with the MESSAGES_FILE setting; "" switches the catalog off.
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path

logger = logging.getLogger("messages")

_PLACEHOLDER = re.compile(r"\{([a-z_][a-z0-9_]*)\}")
_DEFAULT_FILE = Path(__file__).resolve().parents[3] / "clients" / "national-foods" / "messages.json"

_catalog: dict[str, str] = {}


def load(path: str | os.PathLike[str] | None) -> int:
    """Read the catalog (code -> business wording). A missing path means 'no catalog'; a broken file is an error."""
    global _catalog
    _catalog = {}
    if not path or not Path(path).is_file():
        logger.info("No message catalog (%s): agents use their built-in wording", path or "disabled")
        return 0
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
        items = document["messages"]
        loaded = {str(item["code"]): str(item["message"]) for item in items if str(item.get("message", "")).strip()}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError(f"Message catalog {path} is not valid: {exc}") from exc
    _catalog = loaded
    logger.info("Loaded %d business messages from %s", len(loaded), path)
    return len(loaded)


def fill(text: str, values: dict[str, object]) -> str:
    """Replace {placeholders}; a value that was not given becomes empty rather than showing braces."""
    return _PLACEHOLDER.sub(lambda m: str(values.get(m.group(1), "")), text)


def _words(value: object) -> object:
    return str(value).replace("_", " ") if isinstance(value, str) else value


def say(code: str, default: str, **values: object) -> str:
    """The business wording for `code` with the values filled in; `default` when the code has no wording.

    In business wording, field names read as words ("invoice_date" -> "invoice date")."""
    wording = _catalog.get(code)
    if wording is None:
        return fill(default, values)
    return fill(wording, {k: (_words(v) if k in ("field", "fields") else v) for k, v in values.items()})


def has(code: str) -> bool:
    return code in _catalog


load(os.environ["MESSAGES_FILE"] if "MESSAGES_FILE" in os.environ else _DEFAULT_FILE)
