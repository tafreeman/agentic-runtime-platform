"""Shape of the output a step returns when no model could serve its LLM call.

``agent_resolver._build_placeholder_output`` emits this payload when every
model in a tier's chain failed. It keeps the declared output keys so a
workflow's handoff contracts still resolve, but it is not a result. The CLI
uses :func:`is_llm_unavailable_placeholder` to report a run that produced any
such step as ``degraded`` (exit code 1) instead of ``success``, unless
``AGENTIC_NO_LLM=1`` asks for an offline flow test.

:func:`mark_degraded` gives every other caller the same signal: it stamps
``metadata["degraded"]`` and ``metadata["degraded_steps"]`` (step name, reason,
detail) on a finished run.  ``reason`` separates a sanitizer block, which is a
security-policy event, from a provider failure.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

LLM_UNAVAILABLE_STATUS = "llm_unavailable"

# Why the step's LLM call produced no result (placeholder ``reason`` key).
REASON_SANITIZATION_BLOCKED = "sanitization_blocked"
REASON_PROVIDER_ERROR = "provider_error"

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


def is_unavailable_value(value: Any) -> bool:
    """Return True for the marker that stands in for one missing output value."""
    return (
        isinstance(value, dict)
        and value.get("placeholder") is True
        and value.get("reason") == LLM_UNAVAILABLE_STATUS
    )


def classify_failure(error: BaseException) -> str:
    """Return the placeholder ``reason`` for an exception from an LLM call."""
    from ..models.sanitization_dispatch import PromptBlockedError

    if isinstance(error, PromptBlockedError):
        return REASON_SANITIZATION_BLOCKED
    return REASON_PROVIDER_ERROR


def degraded_steps(steps: Iterable[Any]) -> list[dict[str, str]]:
    """Describe every step whose output is the no-model placeholder.

    Returns ``[]`` under ``AGENTIC_NO_LLM=1``, where placeholder output is the
    point of the run.  Each entry has the step name, the ``reason`` (see
    :func:`classify_failure`) and the placeholder ``detail`` text.
    """
    from ..settings import is_agentic_no_llm_enabled

    if is_agentic_no_llm_enabled():
        return []
    found: list[dict[str, str]] = []
    for step in steps:
        output = getattr(step, "output_data", None)
        if not isinstance(output, dict) or not is_llm_unavailable_placeholder(output):
            continue
        reason = output.get("reason")
        found.append(
            {
                "step": str(getattr(step, "step_name", "")),
                "reason": reason if isinstance(reason, str) else REASON_PROVIDER_ERROR,
                "detail": output["note"],
            }
        )
    return found


def mark_degraded(result: Any) -> list[dict[str, str]]:
    """Stamp ``result.metadata`` when any step returned the placeholder.

    Leaves ``overall_status`` alone (see the CLI for the ``degraded`` label);
    callers read ``metadata["degraded"]`` and ``metadata["degraded_steps"]``.
    Returns the degraded-step entries.
    """
    found = degraded_steps(getattr(result, "steps", None) or [])
    metadata = getattr(result, "metadata", None)
    if found and isinstance(metadata, dict):
        metadata["degraded"] = True
        metadata["degraded_steps"] = found
    return found
