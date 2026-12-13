"""Sanitization of tool output for the LangGraph engine.

The native engine checks tool output on its way back to the model, inside the
shared LLM client (see ``models.client._maybe_attach_agent_loop_sanitization``).
LangGraph agents talk to LangChain chat models directly, so
:func:`check_tool_output` runs the same detectors on what a tool returns.

The two kinds of tool are treated differently. Output fetched from the web is
where an instruction hidden in a page reaches the model, so it is withheld when
it fails the check. Local file and shell output passes unchanged with a logged
warning, because ordinary source code trips the injection patterns often enough
that blocking it would stop agents from reading a repository.
"""

from __future__ import annotations

import logging
from functools import lru_cache

from ..middleware.sanitization import SanitizationMiddleware
from ..settings import get_settings, is_agentic_no_llm_enabled
from ..utils.sync_bridge import run_sync

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _sanitizer() -> SanitizationMiddleware:
    """One shared sanitizer: its detectors hold only compiled patterns."""
    return SanitizationMiddleware.default()


def check_tool_output(tool_name: str, text: str, *, from_web: bool) -> str:
    """Return what the model may see of one tool result.

    Args:
        tool_name: Tool that produced the output, for messages and logs.
        text: The raw tool result.
        from_web: Whether the content was fetched from the web. Only then is a
            failing result withheld.

    Returns:
        *text* for local output and when the check is switched off; otherwise
        the normalized text, or an ``ERROR: ...`` string when it is withheld.
        ``AGENTIC_SANITIZE_AGENT_LOOP`` and ``AGENTIC_NO_LLM`` switch the check
        off, as they do on the native path.
    """
    visible, _ = _check(tool_name, text, from_web=from_web)
    return visible


def withheld_error(tool_name: str, text: str) -> str | None:
    """Return the ``ERROR: ...`` string if fetched *text* fails the check.

    For a tool that encodes its result (JSON, say): the detectors must
    see the text before the encoding turns newlines and non-ASCII into
    escapes.
    """
    visible, withheld = _check(tool_name, text, from_web=True)
    return visible if withheld else None


def _check(tool_name: str, text: str, *, from_web: bool) -> tuple[str, bool]:
    """Return the visible result and whether the original was withheld."""
    if not text or is_agentic_no_llm_enabled():
        return text, False
    if not get_settings().agentic_sanitize_agent_loop:
        return text, False

    try:
        result = run_sync(
            lambda: _sanitizer().process(
                text, {"source": "tool_output", "tool": tool_name}
            )
        )
    except Exception:
        logger.exception("Sanitization failed on output of tool %r", tool_name)
        if from_web:
            message = f"ERROR: Tool '{tool_name}' output withheld: sanitization failed."
            return message, True
        return text, False

    if result.is_safe:
        # An empty string is a real result: the page held only invisible text.
        if from_web and result.sanitized_text is not None:
            return result.sanitized_text, False
        return text, False

    categories = sorted({finding.category.value for finding in result.findings})
    logger.warning(
        "Output of tool %r classified %s (%s); %s",
        tool_name,
        result.classification.value,
        ", ".join(categories),
        "withheld" if from_web else "passed through",
    )
    if from_web:
        message = (
            f"ERROR: Tool '{tool_name}' output withheld by sanitization "
            f"({result.classification.value})."
        )
        return message, True
    return text, False
