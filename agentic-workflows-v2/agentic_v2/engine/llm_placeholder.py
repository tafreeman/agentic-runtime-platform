"""Shape of the output a step returns when no model could serve its LLM call.

``agent_resolver._build_placeholder_output`` emits this payload when every
model in a tier's chain failed. It keeps the declared output keys so a
workflow's handoff contracts still resolve, but it is not a result. The CLI
uses :func:`is_llm_unavailable_placeholder` to report a run that produced any
such step as ``degraded`` (exit code 1) instead of ``success``, unless
``AGENTIC_NO_LLM=1`` asks for an offline flow test.
"""

from __future__ import annotations

from typing import Any

LLM_UNAVAILABLE_STATUS = "llm_unavailable"

# Keys ``_build_placeholder_output`` always writes as strings.
_PLACEHOLDER_STR_KEYS = ("agent", "description", "note")


def is_llm_unavailable_placeholder(output: Any) -> bool:
    """Return True when ``output`` is the resolver's no-model placeholder.

    ``status`` alone is not enough, because a model may legitimately emit a
    ``status`` field; the payload must also carry the resolver's ``agent``,
    ``description`` and ``note`` strings.
    """
    if not isinstance(output, dict):
        return False
    if output.get("status") != LLM_UNAVAILABLE_STATUS:
        return False
    return all(isinstance(output.get(key), str) for key in _PLACEHOLDER_STR_KEYS)
