"""Shared JSON extraction for LLM-judge responses."""

from __future__ import annotations

import json
import re
from typing import Any

# Guard against ReDoS on pathological untrusted input (LLM output).
_MAX_PARSE_LEN = 262144  # 256 KB — ample for any realistic LLM response
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)


def parse_judge_json(text: str) -> dict[str, Any] | None:
    """Extract and parse a JSON object from judge output.

    Handles markdown code fences, then falls back to the span between the
    first ``{`` and the last ``}``. Returns ``None`` when no JSON object
    parses: a list or a bare value is not a judge verdict, and callers
    read the result as a mapping.
    """
    if len(text) > _MAX_PARSE_LEN:
        text = text[:_MAX_PARSE_LEN]
    match = _FENCE_RE.search(text)
    if match:
        text = match.group(1)

    parsed = _loads_object(text)
    if parsed is not None:
        return parsed
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1:
        return _loads_object(text[start : end + 1])
    return None


def _loads_object(text: str) -> dict[str, Any] | None:
    """Return ``text`` parsed as a JSON object, or ``None``."""
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None
