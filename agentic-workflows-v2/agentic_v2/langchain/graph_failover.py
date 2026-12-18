"""Multi-model failover invocation for LangChain graph nodes.

Split out of ``graph_wiring`` (re-exported there); behaviour unchanged.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

try:
    from langchain_core.messages import HumanMessage
except ImportError as _lg_err:  # pragma: no cover
    raise ImportError(
        "langchain-core and langgraph are required for the LangChain adapter. "
        "Install them with: pip install langchain-core langgraph"
    ) from _lg_err

from .config import StepConfig
from .graph_io import extract_agent_metadata, extract_agent_response_text
from .models import is_retryable_model_error
from .response_sanitization import sanitize_agent_response_text

# Logger name kept identical to the pre-split module so existing log
# filters and ``caplog`` targets keep matching.
logger = logging.getLogger("agentic_v2.langchain.graph_wiring")


def _invoke_with_failover(
    step: StepConfig,
    task_description: str,
    model_candidates: list[str],
    get_agent_for_model: Any,
    response_ok: Callable[[str], bool] | None = None,
    *,
    reject_last_invalid: bool = False,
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
    """
    attempt_errors: list[dict[str, Any]] = []
    attempted_models: list[str] = []
    lane_crossings: list[dict[str, Any]] = []

    from ..models.model_registry import cost_lane_for, cost_lane_rank

    last_index = len(model_candidates) - 1
    previous_model_id: str | None = None
    for index, model_id in enumerate(model_candidates):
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
                    {"messages": [HumanMessage(content=task_description)]},
                    config=invoke_config,
                )
            else:
                agent_result = agent.invoke(
                    {"messages": [HumanMessage(content=task_description)]}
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
            if invalid_response and (index < last_index or reject_last_invalid):
                attempt_errors.append(
                    {
                        "model": model_id,
                        "error": (
                            "response failed the step's declared output requirements"
                        ),
                        "retryable": index < last_index,
                        "semantic_invalid": True,
                    }
                )
                logger.warning(
                    "Step %s response from %s failed declared output "
                    "requirements; failing over "
                    "(%d/%d candidates tried)",
                    step.name,
                    model_id,
                    index + 1,
                    len(model_candidates),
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
