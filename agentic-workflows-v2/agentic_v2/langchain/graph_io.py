"""Step result recording and output parsing for the LangChain graph.

Covers loop bookkeeping, response-text extraction and structured-output
parsing.

Split out of ``graph_wiring`` (re-exported there); behaviour unchanged.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any

try:
    from langchain_core.messages import AIMessage
except ImportError as _lg_err:  # pragma: no cover
    raise ImportError(
        "langchain-core and langgraph are required for the LangChain adapter. "
        "Install them with: pip install langchain-core langgraph"
    ) from _lg_err

from ..artifact_contracts import (
    CODE_ARTIFACT,
    json_key_instructions,
    output_key_instructions,
)
from ..engine.llm_output_parsing import (
    parse_json_step_output,
    parse_llm_json_output,
    parse_sentinel_output,
    select_json_dict,
)
from ..engine.prompt_assembly import ARTIFACT_NAME_RULE, SENTINEL_OUTPUT_INSTRUCTIONS
from .config import StepConfig
from .expressions import resolve_expression
from .state import WorkflowState

# Logger name kept identical to the pre-split module so existing log
# filters and ``caplog`` targets keep matching.
logger = logging.getLogger("agentic_v2.langchain.graph_wiring")


def next_iteration(state: WorkflowState, step_name: str) -> int:
    """Compute next loop iteration number for a step."""
    existing = state.get("steps", {}).get(step_name, {})
    return int(existing.get("loop_iteration", 0)) + 1


def resolve_loop_max(step: StepConfig, state: WorkflowState) -> int:
    """Resolve a loop bound from runtime state, falling back to parsed default."""
    loop_max_expr = getattr(step, "loop_max_expr", None)
    if loop_max_expr:
        try:
            return max(1, int(resolve_expression(loop_max_expr, state)))
        except (TypeError, ValueError):
            logger.warning(
                "Step %s loop_max expression %r did not resolve to an integer; "
                "using parsed fallback %s.",
                step.name,
                loop_max_expr,
                step.loop_max,
            )
    return max(1, int(step.loop_max or 3))


def record_step_result(
    state: WorkflowState,
    step_name: str,
    status: str,
    outputs: dict[str, Any],
    *,
    error: str | None = None,
    inputs: dict[str, Any] | None = None,
    metadata: dict[str, Any] | None = None,
    start_time: datetime | None = None,
    end_time: datetime | None = None,
) -> dict[str, dict]:
    """Return updated steps dict for a completed/failed step."""
    steps = dict(state.get("steps", {}))
    payload: dict[str, Any] = {
        "status": status,
        "outputs": outputs,
        "loop_iteration": next_iteration(state, step_name),
    }
    if inputs is not None:
        payload["inputs"] = inputs
    if error:
        payload["error"] = error
    if metadata:
        payload["metadata"] = metadata
    if start_time:
        payload["start_time"] = start_time.isoformat()
    if end_time:
        payload["end_time"] = end_time.isoformat()
        if start_time:
            payload["duration_ms"] = (end_time - start_time).total_seconds() * 1000
    steps[step_name] = payload
    return steps


def map_step_outputs_to_context(
    step: StepConfig,
    step_outputs: dict[str, Any],
    ctx: dict[str, Any],
) -> dict[str, Any]:
    """Map declared step outputs into context keys."""
    final_ctx = dict(ctx)
    for out_key, ctx_key in step.outputs.items():
        if out_key in step_outputs:
            final_ctx[ctx_key] = step_outputs[out_key]
    return final_ctx


_DATA_URL_PATTERN = re.compile(r"^data:(?P<mime>[\w.+-]+/[\w.+-]+)?(;base64)?,")

# ``additional_kwargs`` keys that carry a reasoning model's chain-of-thought,
# in preference order, for when ``content`` comes back empty.
# ``reasoning_content`` is the OpenAI-compatible extension NVIDIA NIM and
# DeepSeek emit (surfaced by the NIM builder's ChatOpenAI subclass, which is
# what preserves it); ``thinking`` is Ollama's channel name.
_REASONING_FALLBACK_KEYS: tuple[str, ...] = ("reasoning_content", "thinking")


def summarize_media_value(value: Any) -> Any:
    """Replace data-URL media payloads with a compact textual placeholder.

    Image/audio inputs arrive from the UI as ``data:`` URLs; embedding the
    raw base64 in a text prompt wastes the context window without conveying
    the content, so it is summarized to ``<media ...>`` instead. Applied
    recursively to mapping/list inputs.
    """
    if isinstance(value, str):
        match = _DATA_URL_PATTERN.match(value)
        if match and len(value) > 256:
            mime = match.group("mime") or "application/octet-stream"
            approx_kb = max(1, len(value) * 3 // 4 // 1024)
            return f"<media {mime} ~{approx_kb} KB attached>"
        return value
    if isinstance(value, dict):
        return {key: summarize_media_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [summarize_media_value(item) for item in value]
    return value


def build_task_description(step: StepConfig, resolved_inputs: dict[str, Any]) -> str:
    """Create an LLM task prompt payload for a workflow step."""
    prompt_inputs = summarize_media_value(resolved_inputs)
    task_description = (
        f"Step: {step.name}\n"
        f"Description: {step.description}\n"
        f"Inputs:\n{json.dumps(prompt_inputs, indent=2, default=str)}\n\n"
        f"Please complete this task and return your result. Produce the "
        f"deliverable directly in this response; if none of your tools "
        f"apply, answer without tools rather than declining for lack of a "
        f"suitable tool."
    )
    if any(c.kind == CODE_ARTIFACT for c in step.output_contracts.values()):
        # Source code goes in artifact blocks, with the native engine's own
        # wording. Inside JSON strings, models mis-escape quotes and newlines
        # and the generated file no longer parses. The format is spelled out
        # because only the coder persona describes it.
        task_description += "\n\n".join(
            [
                "",
                output_key_instructions(step.outputs, step.output_contracts),
                ARTIFACT_NAME_RULE,
                SENTINEL_OUTPUT_INSTRUCTIONS,
            ]
        )
    elif step.outputs:
        task_description += "\n\n" + json_key_instructions(
            step.outputs, step.output_contracts
        )
    return task_description


# Claude content blocks that carry reasoning or its signature, never an answer.
_THINKING_BLOCK_TYPES = frozenset({"thinking", "redacted_thinking"})


def _reasoning_fallback_text(message: AIMessage) -> str:
    """Recover a blank-content message's chain-of-thought, if it carried one."""
    extras = getattr(message, "additional_kwargs", None) or {}
    for key in _REASONING_FALLBACK_KEYS:
        candidate = coerce_message_content_to_text(extras.get(key))
        if candidate.strip():
            logger.warning(
                "Model returned empty content; falling back to its '%s' channel "
                "(the token budget was spent reasoning before any answer)",
                key,
            )
            return candidate
    return ""


def extract_agent_response_text(agent_result: dict[str, Any]) -> str:
    """Extract the final AIMessage text from an agent response payload.

    A reasoning model can spend its whole token budget on an internal
    chain-of-thought phase and return empty ``content``. Handing the step ""
    there makes "the model never got to answer" indistinguishable from "the
    model failed", so fall back to whatever reasoning channel the provider
    exposed — the same degradation ``OllamaBackend`` applies via
    ``response.thinking``.
    """
    ai_messages = [
        m for m in agent_result.get("messages", []) if isinstance(m, AIMessage)
    ]
    if not ai_messages:
        return ""
    message = ai_messages[-1]
    text = coerce_message_content_to_text(message.content)
    if text.strip():
        return text
    return _reasoning_fallback_text(message) or text


def _coerce_dict_content_to_text(content: dict[str, Any]) -> str:
    """Normalize a dict message block (LangChain/OpenAI/Gemini shapes) to text."""
    for key in ("text", "output_text", "content", "message"):
        if key in content:
            text = coerce_message_content_to_text(content.get(key))
            if text:
                return text
    try:
        return json.dumps(content, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        # ValueError covers circular references / out-of-range floats.
        return str(content)


def coerce_message_content_to_text(content: Any) -> str:
    """Normalize provider-specific message content into plain text."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, (int, float, bool)):
        return str(content)
    if isinstance(content, list):
        parts = [coerce_message_content_to_text(item) for item in content]
        return "\n".join(part for part in parts if part and part.strip())
    if isinstance(content, dict):
        if content.get("type") in _THINKING_BLOCK_TYPES:
            return ""
        return _coerce_dict_content_to_text(content)
    return str(content)


def parse_json_dict_from_text(
    text: str, expected_output_keys: list[str] | None = None
) -> dict[str, Any] | None:
    """Best-effort JSON object extraction from model text output.

    Delegates to the native engine's
    :func:`agentic_v2.engine.llm_output_parsing.select_json_dict`, so both
    engines pick the same object from the same reply.
    """
    raw = text.strip()
    if not raw:
        return None
    return select_json_dict(raw, expected_output_keys)


def parse_step_outputs(
    response_text: Any,
    expected_output_keys: list[str] | None = None,
    *,
    warn_on_missing: bool = True,
) -> dict[str, Any]:
    """Parse structured output from model response text when possible.

    Mirrors the native engine's parse order (sentinel artifacts first, then
    JSON with fallbacks — see ``agent_resolver``): ``<<<ARTIFACT key>>>``
    blocks produced by the coder/reviewer persona prompts, then JSON
    extraction, then per-key salvage from malformed/truncated JSON via
    :func:`parse_llm_json_output`. ``raw_response`` always carries the
    normalized model text regardless of parse outcome.

    ``warn_on_missing=False`` suppresses the missing-declared-outputs warning
    for speculative parses (the failover check parses each candidate's
    response before the step's final parse logs the real outcome).
    """
    normalized = coerce_message_content_to_text(response_text)
    step_outputs: dict[str, Any] = {"raw_response": normalized}

    parsed = parse_sentinel_output(normalized, expected_output_keys)
    if parsed is None:
        parsed = parse_json_step_output(normalized, expected_output_keys)
    if parsed is None:
        # Full parse failed; parse_llm_json_output falls back to salvaging
        # declared keys out of malformed/truncated JSON-ish text.
        parsed = parse_llm_json_output(normalized, expected_output_keys)
        parsed.pop("raw_response", None)

    if parsed:
        step_outputs.update(parsed)

    if expected_output_keys and warn_on_missing:
        warn_missing_outputs(step_outputs, expected_output_keys)

    return step_outputs


def warn_missing_outputs(step_outputs: dict[str, Any], declared: list[str]) -> None:
    """Warn about declared outputs that an answer gave no value for."""
    missing = [
        key for key in declared if key != "raw_response" and key not in step_outputs
    ]
    if missing:
        logger.warning(
            "Step output parsing found no value for declared outputs %s; "
            "downstream ${steps.*.outputs.*} references to them will "
            "resolve to null (raw_response length=%d)",
            missing,
            len(step_outputs.get("raw_response") or ""),
        )


def _find_last_ai_message(messages: list[Any]) -> AIMessage | None:
    """Return the last ``AIMessage`` in a message list, or None if absent."""
    if not messages:
        return None
    last_msg = messages[-1]
    if isinstance(last_msg, AIMessage):
        return last_msg
    for msg in reversed(messages):
        if isinstance(msg, AIMessage):
            return msg
    return None


def _extract_usage_from_response_metadata(
    rm: dict[str, Any], metadata: dict[str, Any]
) -> None:
    """Populate token usage and model name from provider response_metadata."""
    # OpenAI/Azure often put it in 'token_usage'
    if "token_usage" in rm:
        usage = rm["token_usage"]
        metadata["input_tokens"] = usage.get("prompt_tokens")
        metadata["output_tokens"] = usage.get("completion_tokens")
        metadata["total_tokens"] = usage.get("total_tokens")
    # Anthropic often puts it in 'usage'
    elif "usage" in rm:
        usage = rm["usage"]
        metadata["input_tokens"] = usage.get("input_tokens")
        metadata["output_tokens"] = usage.get("output_tokens")

    # Model name
    if "model_name" in rm:
        metadata["model"] = rm["model_name"]
    elif "model" in rm:
        metadata["model"] = rm["model"]


def extract_agent_metadata(agent_result: dict[str, Any]) -> dict[str, Any]:
    """Extract token usage and model info from agent response."""
    metadata: dict[str, Any] = {}

    last_msg = _find_last_ai_message(agent_result.get("messages", []))
    if last_msg is None:
        return metadata

    # 1. Token usage from usage_metadata (standard LangChain)
    if hasattr(last_msg, "usage_metadata") and last_msg.usage_metadata:
        usage = last_msg.usage_metadata
        metadata["input_tokens"] = usage.get("input_tokens")
        metadata["output_tokens"] = usage.get("output_tokens")
        metadata["total_tokens"] = usage.get("total_tokens")

    # 2. Token usage from response_metadata (provider specific)
    elif hasattr(last_msg, "response_metadata"):
        _extract_usage_from_response_metadata(last_msg.response_metadata, metadata)

    return metadata
