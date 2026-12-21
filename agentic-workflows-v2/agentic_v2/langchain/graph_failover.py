"""Multi-model failover invocation for LangChain graph nodes.

Split out of ``graph_wiring`` (re-exported there).  When no candidate meets the
step's output contract, the first model whose answer was rejected is asked
again with the reason (ADR-052, amendment).
"""

from __future__ import annotations

import logging
import time
from collections import deque
from typing import Any, Callable

try:
    from langchain_core.messages import HumanMessage
except ImportError as _lg_err:  # pragma: no cover
    raise ImportError(
        "langchain-core and langgraph are required for the LangChain adapter. "
        "Install them with: pip install langchain-core langgraph"
    ) from _lg_err

from .config import StepConfig
from .graph_io import (
    _find_last_ai_message,
    extract_agent_metadata,
    extract_agent_response_text,
)
from .models import is_retryable_model_error
from .response_sanitization import sanitize_agent_response_text

# Logger name kept identical to the pre-split module so existing log
# filters and ``caplog`` targets keep matching.
logger = logging.getLogger("agentic_v2.langchain.graph_wiring")


# How often a rejected answer is asked for again once no candidate has met the
# step's contract. The native engine allows 3 retries; each try can cost a full
# generation, so this stays below that.
CONTRACT_REASK_LIMIT = 2

# Wait before the one retry of a passing provider error (dropped connection,
# overload). Used only when no candidate answered at all.
PROVIDER_RETRY_DELAY_SECONDS = 5.0

# How much of a rejected answer the run log keeps: enough to see what the model
# wrote and how it ended, without storing every full answer of a failing step.
REJECTED_RESPONSE_LOG_CHARS = 4000

# How providers report an answer that hit its token limit (Ollama and OpenAI
# say "length", Anthropic and Gemini "max_tokens").
CUT_OFF_REASONS = frozenset({"length", "max_tokens"})


def _describe_rejection(diagnostics: list[dict[str, str]]) -> str:
    """Join contract diagnostics into one line (field and reason, no content)."""
    return "; ".join(f"{d['field']} {d['message']}" for d in diagnostics)


def _describe_ending(agent_result: dict[str, Any], response_text: str) -> str:
    """Say how an unusable answer ended: cut off, empty, or "" for neither."""
    message = _find_last_ai_message(agent_result.get("messages", []))
    ending = getattr(message, "response_metadata", None) or {}
    reason = ending.get("done_reason") or ending.get("finish_reason")
    if str(reason).lower() in CUT_OFF_REASONS:
        return "the answer was cut off at the token limit"
    if not response_text.strip():
        return "the answer was empty"
    return ""


def _shorten(text: str, limit: int = REJECTED_RESPONSE_LOG_CHARS) -> str:
    """Return *text*, or its start and end when it is longer than *limit*."""
    if len(text) <= limit:
        return text
    half = limit // 2
    left_out = len(text) - 2 * half
    return f"{text[:half]}\n[... {left_out} characters left out ...]\n{text[-half:]}"


def _reask_prompt(task_description: str, reason: str) -> str:
    """Return the task with the reason its previous answer was rejected."""
    return (
        f"{task_description}\n\n"
        f"Your previous answer to this task was rejected: {reason}. Return the "
        "complete answer again with that corrected. Leave an optional block out "
        "completely when you have no content for it."
    )


def _invoke_with_failover(
    step: StepConfig,
    task_description: str,
    model_candidates: list[str],
    get_agent_for_model: Any,
    response_ok: Callable[[str], bool] | None = None,
    *,
    reject_last_invalid: bool = False,
    rejection_diagnostics: list[dict[str, str]] | None = None,
    invoke_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Invoke the agent across candidate models, returning the attempt outcome.

    The returned dict always contains ``attempt_errors``, ``attempted_models``
    and ``lane_crossings`` (a list of ``{from_model, from_lane, to_model,
    to_lane}`` records -- one per failover step that moved into a strictly
    more expensive :func:`agentic_v2.models.model_registry.cost_lane_for`,
    also logged at WARNING; ARP-IMPROVEMENTS F1); on success it also contains
    ``agent_result``, ``response_text`` and ``metadata``.

    When *response_ok* is provided, a response that fails the check is
    treated like a failed attempt and the next candidate model is tried —
    this catches "successful" responses that are actually unusable, e.g. a
    weak model politely refusing a generation task because none of its
    bound tools apply. The LAST candidate's response is normally returned
    as-is, preserving the historical raw_response-plus-warning behavior.
    Typed contracts set *reject_last_invalid* so unusable content fails closed.
    Then, when no candidate met the contract but one did answer, that model is
    asked again up to :data:`CONTRACT_REASK_LIMIT` times and told what was
    wrong. When no candidate answered at all, the first one that failed with a
    retryable error is tried once more. *rejection_diagnostics* is the list *response_ok* fills with the
    reasons for its latest rejection; each attempt error keeps a copy.
    """
    attempt_errors: list[dict[str, Any]] = []
    attempted_models: list[str] = []
    lane_crossings: list[dict[str, Any]] = []

    from ..models.model_registry import cost_lane_for, cost_lane_rank

    pending = deque((model_id, task_description) for model_id in model_candidates)
    reasks_left = CONTRACT_REASK_LIMIT if reject_last_invalid else 0
    rejected: tuple[str, str] | None = None  # (first rejected model, its reason)
    unreachable: str | None = None  # first model with a retryable provider error
    provider_retried = False
    previous_model_id: str | None = None
    while (
        pending
        or (rejected is not None and reasks_left > 0)
        or (rejected is None and unreachable is not None and not provider_retried)
    ):
        if not pending and rejected is None and unreachable is not None:
            provider_retried = True
            logger.info("Step %s: trying %s once more", step.name, unreachable)
            time.sleep(PROVIDER_RETRY_DELAY_SECONDS)
            pending.append((unreachable, task_description))
        elif not pending and rejected is not None:
            reasks_left -= 1
            rejected_model, reason = rejected
            pending.append((rejected_model, _reask_prompt(task_description, reason)))
        model_id, prompt = pending.popleft()
        attempted_models.append(model_id)
        if previous_model_id is not None:
            from_lane = cost_lane_for(previous_model_id)
            to_lane = cost_lane_for(model_id)
            if cost_lane_rank(to_lane) > cost_lane_rank(from_lane):
                logger.warning(
                    "Step %s failover crossed into a more expensive cost lane: "
                    "%s (%s) -> %s (%s)",
                    step.name,
                    previous_model_id,
                    from_lane,
                    model_id,
                    to_lane,
                )
                lane_crossings.append(
                    {
                        "from_model": previous_model_id,
                        "from_lane": from_lane,
                        "to_model": model_id,
                        "to_lane": to_lane,
                    }
                )
        previous_model_id = model_id
        try:
            agent = get_agent_for_model(model_id)
            if invoke_config is not None:
                agent_result = agent.invoke(
                    {"messages": [HumanMessage(content=prompt)]},
                    config=invoke_config,
                )
            else:
                agent_result = agent.invoke(
                    {"messages": [HumanMessage(content=prompt)]}
                )
            # Masked before anything else reads it: the output check, the
            # parsed step outputs, context, traces and the recorded message
            # all derive from this one string (parity with the native client).
            response_text = sanitize_agent_response_text(
                extract_agent_response_text(agent_result)
            )
            invalid_response = response_ok is not None and not response_ok(
                response_text
            )
            if invalid_response and (pending or reject_last_invalid):
                diagnostics = [dict(item) for item in rejection_diagnostics or []]
                reason = _describe_rejection(diagnostics) or "no declared output found"
                ending = _describe_ending(agent_result, response_text)
                if ending:
                    reason = f"{ending}; {reason}"
                if rejected is None or rejected[0] == model_id:
                    rejected = (model_id, reason)
                attempt_errors.append(
                    {
                        "model": model_id,
                        "error": (
                            "response failed the step's declared output "
                            f"requirements: {reason}"
                        ),
                        "retryable": bool(pending) or reasks_left > 0,
                        "semantic_invalid": True,
                        "rejected_response": _shorten(response_text),
                        **(
                            {"contract_diagnostics": diagnostics} if diagnostics else {}
                        ),
                    }
                )
                logger.warning(
                    "Step %s response from %s failed declared output "
                    "requirements (attempt %d, %d candidate(s)): %s",
                    step.name,
                    model_id,
                    len(attempted_models),
                    len(model_candidates),
                    reason,
                )
                continue
            metadata = extract_agent_metadata(agent_result)
            metadata.setdefault("model", model_id)
            return {
                "agent_result": agent_result,
                "response_text": response_text,
                "metadata": metadata,
                "attempt_errors": attempt_errors,
                "attempted_models": attempted_models,
                "lane_crossings": lane_crossings,
            }
        except Exception as e:
            retryable = is_retryable_model_error(e)
            if retryable and unreachable is None:
                unreachable = model_id
            attempt_errors.append(
                {
                    "model": model_id,
                    "error": str(e),
                    "retryable": retryable,
                }
            )
            logger.warning(
                "Step %s model attempt failed (%s, retryable=%s): %s",
                step.name,
                model_id,
                retryable,
                e,
            )

    return {
        "agent_result": None,
        "response_text": "",
        "metadata": {},
        "attempt_errors": attempt_errors,
        "attempted_models": attempted_models,
        "lane_crossings": lane_crossings,
    }
