"""Graph topology/wiring — node factories and edge assembly for LangGraph.

This module owns everything required to turn a ``WorkflowConfig`` into a
populated (but not yet compiled) ``StateGraph``:

- Deterministic tier-0 step implementations
- LLM-backed node factory (``make_step_node``) with multi-model failover
- Conditional self-skip wrapper (``wrap_with_skip_check``)
- All ``add_*`` / ``wire_*`` / ``build_*`` helpers that populate nodes
  and edges (``wire_graph_edges`` applies them in order; see ADR-062 for
  the join and loop-exit semantics)
- The low-level ``compile_graph`` wrapper

The public entry point used by ``graph.py`` is ``build_graph``, which calls
the helpers in the right order and returns a fully wired (uncompiled)
``StateGraph``.  Compilation (adding a checkpointer, calling
``graph.compile()``) is left to the caller so that ``compile_workflow`` in
``graph.py`` remains the single orchestration point.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Generator
from datetime import UTC, datetime
from typing import Any

try:
    from langchain_core.messages import AIMessage
    from langgraph.graph import StateGraph
except ImportError as _lg_err:  # pragma: no cover
    raise ImportError(
        "langchain-core and langgraph are required for the LangChain adapter. "
        "Install them with: pip install langchain-core langgraph"
    ) from _lg_err

from ..artifact_contracts import (
    ArtifactContractError,
    enforced_contracts,
    expected_output_keys,
    validate_and_normalize_artifacts,
)
from ..integrations.base import TraceAdapter
from ..integrations.tracing import NullTraceAdapter
from ..settings import is_agentic_no_llm_enabled
from .agents import create_agent, parse_agent_tier
from .config import StepConfig, WorkflowConfig
from .expressions import evaluate_condition, resolve_expression
from .graph_failover import _invoke_with_failover
from .graph_io import (
    _DATA_URL_PATTERN,
    _REASONING_FALLBACK_KEYS,
    build_task_description,
    coerce_message_content_to_text,
    extract_agent_metadata,
    extract_agent_response_text,
    map_step_outputs_to_context,
    next_iteration,
    parse_json_dict_from_text,
    parse_step_outputs,
    record_step_result,
    resolve_loop_max,
    summarize_media_value,
    warn_missing_outputs,
)
from .graph_tier0 import _TIER0_REGISTRY
from .graph_topology import (
    LOOP_EXIT_NODE_PREFIX,
    add_loop_edge,
    add_loop_edges,
    add_loop_exit_nodes,
    add_start_edges,
    add_terminal_edges,
    build_loop_exit_map,
    compile_graph,
    is_loop_exit_node,
    loop_exit_node_name,
    validate_dependencies,
    wire_dependency_edges,
    wire_graph_edges,
)
from .models import get_model_candidates_for_tier
from .state import WorkflowState

logger = logging.getLogger(__name__)

# Names moved to the ``graph_*`` sibling modules are re-exported here so every
# existing ``graph_wiring`` import path (and test patch target) keeps working.
__all__ = [
    "LOOP_EXIT_NODE_PREFIX",
    "_DATA_URL_PATTERN",
    "_REASONING_FALLBACK_KEYS",
    "_TIER0_REGISTRY",
    "_invoke_with_failover",
    "add_loop_edge",
    "add_loop_edges",
    "add_loop_exit_nodes",
    "add_start_edges",
    "add_step_nodes",
    "add_terminal_edges",
    "build_graph",
    "build_loop_exit_map",
    "build_task_description",
    "coerce_message_content_to_text",
    "compile_graph",
    "extract_agent_metadata",
    "extract_agent_response_text",
    "is_loop_exit_node",
    "loop_exit_node_name",
    "make_step_node",
    "map_step_outputs_to_context",
    "next_iteration",
    "parse_json_dict_from_text",
    "parse_step_outputs",
    "record_step_result",
    "resolve_inputs_into_context",
    "resolve_loop_max",
    "summarize_media_value",
    "validate_dependencies",
    "wire_dependency_edges",
    "wire_graph_edges",
    "wrap_with_skip_check",
]


class _AwaitableStateUpdate(dict[str, Any]):
    """Dict update that also supports direct ``await node(state)`` tests."""

    def __await__(self) -> Generator[Any, None, _AwaitableStateUpdate]:
        async def _result() -> _AwaitableStateUpdate:
            return self

        return _result().__await__()


# ---------------------------------------------------------------------------
# Step execution helpers (consumed by the node factory closures)
# ---------------------------------------------------------------------------


def resolve_inputs_into_context(
    step: StepConfig,
    state: WorkflowState,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Resolve step input expressions into context and return both."""
    ctx = dict(state.get("context", {}))
    resolved_inputs: dict[str, Any] = {}
    null_inputs: dict[str, Any] = {}
    for key, expr in step.inputs.items():
        value = resolve_expression(expr, state)
        resolved_inputs[key] = value
        ctx[key] = value
        if value is None:
            null_inputs[key] = expr

    # Forked runs may supply explicit input overrides for the target step.
    all_step_overrides = ctx.get("__step_input_overrides__")
    if isinstance(all_step_overrides, dict):
        step_overrides = all_step_overrides.get(step.name)
        if isinstance(step_overrides, dict):
            for key, value in step_overrides.items():
                resolved_inputs[key] = value
                ctx[key] = value
                null_inputs.pop(key, None)

    resolved_inputs = validate_and_normalize_artifacts(
        resolved_inputs,
        enforced_contracts(step.input_contracts),
    )
    ctx.update(resolved_inputs)

    if null_inputs:
        logger.warning(
            "Step %s will run with null input(s) %s (source expressions: %s); "
            "the agent will receive missing data for these keys",
            step.name,
            list(null_inputs.keys()),
            null_inputs,
        )

    return ctx, resolved_inputs


# ---------------------------------------------------------------------------
# Node factory
# ---------------------------------------------------------------------------


def _build_tier0_node(step: StepConfig, trace: TraceAdapter) -> Any:
    """Build the deterministic tier-0 node closure for *step*."""
    deterministic_fn = _TIER0_REGISTRY.get(step.agent)

    def _tier0_node(state: WorkflowState) -> dict[str, Any]:
        run_id = state.get("context", {}).get("workflow_run_id", "")
        start_time = datetime.now(UTC)

        try:
            ctx, resolved_inputs = resolve_inputs_into_context(step, state)
        except ArtifactContractError as error:
            diagnostics = [item.as_dict() for item in error.diagnostics]
            trace.emit_step_start(step.name, run_id, {})
            return _build_failure_update(
                step,
                state,
                dict(state.get("context", {})),
                {},
                run_id,
                start_time,
                trace,
                [
                    {
                        "model": None,
                        "error": str(error),
                        "retryable": False,
                        "contract_diagnostics": diagnostics,
                    }
                ],
                [],
                failure_message=str(error),
                failure_metadata={"contract_diagnostics": diagnostics},
            )
        trace.emit_step_start(step.name, run_id, resolved_inputs)

        from ..governance.approval import approval_context

        updated = {**state, "context": ctx}
        with approval_context(run_id=run_id or None, step_name=step.name):
            if deterministic_fn:
                result = deterministic_fn(updated)
            else:
                # Unknown tier0 agent — noop
                result = {"context": ctx}

        # Move step outputs from __current__ into named step
        step_outputs = result.get("steps", {}).get("__current__", {}).get("outputs", {})
        try:
            step_outputs = validate_and_normalize_artifacts(
                step_outputs,
                enforced_contracts(step.output_contracts),
            )
        except ArtifactContractError as error:
            diagnostics = [item.as_dict() for item in error.diagnostics]
            return _build_failure_update(
                step,
                state,
                ctx,
                resolved_inputs,
                run_id,
                start_time,
                trace,
                [
                    {
                        "model": None,
                        "error": str(error),
                        "retryable": False,
                        "contract_diagnostics": diagnostics,
                    }
                ],
                [],
                failure_message=str(error),
                failure_metadata={"contract_diagnostics": diagnostics},
            )
        end_time = datetime.now(UTC)
        steps = record_step_result(
            state,
            step.name,
            "success",
            step_outputs,
            inputs=resolved_inputs,
            start_time=start_time,
            end_time=end_time,
        )

        # Map outputs to context
        final_ctx = map_step_outputs_to_context(
            step,
            step_outputs,
            dict(result.get("context", ctx)),
        )

        trace.emit_step_complete(step.name, run_id, "success", step_outputs)

        return {
            "context": final_ctx,
            "steps": steps,
            "current_step": step.name,
        }

    return _tier0_node


def _build_validation_node(step: StepConfig) -> Any:
    """Build a no-op validation node closure that records a 'validation' status."""

    def _validation_noop(state: WorkflowState) -> dict[str, Any]:
        return {
            "context": dict(state.get("context", {})),
            "steps": {
                **state.get("steps", {}),
                step.name: {
                    "status": "validation",
                    "outputs": {},
                    "loop_iteration": next_iteration(state, step.name),
                },
            },
            "current_step": step.name,
        }

    return _validation_noop


def _build_failure_update(
    step: StepConfig,
    state: WorkflowState,
    ctx: dict[str, Any],
    resolved_inputs: dict[str, Any],
    run_id: str,
    start_time: datetime,
    trace: TraceAdapter,
    attempt_errors: list[dict[str, Any]],
    attempted_models: list[str],
    *,
    failure_message: str | None = None,
    failure_metadata: dict[str, Any] | None = None,
    lane_crossings: list[dict[str, Any]] | None = None,
) -> _AwaitableStateUpdate:
    """Record a failed step (all model attempts exhausted) and emit traces."""
    err_text = failure_message or "All model attempts failed"
    if attempt_errors and failure_message is None:
        last = attempt_errors[-1]
        err_text = f"{err_text} (last model={last.get('model')}: {last.get('error')})"
    end_time = datetime.now(UTC)
    if lane_crossings:
        failure_metadata = {
            **(failure_metadata or {}),
            "lane_crossings": lane_crossings,
        }
    if attempted_models:
        # Every attempt, not only the last: a dead fallback model must not hide
        # why the working model's answer was rejected.
        failure_metadata = {
            **(failure_metadata or {}),
            "attempted_models": attempted_models,
            "attempt_errors": attempt_errors,
        }
    steps = record_step_result(
        state,
        step.name,
        "failed",
        {},
        error=err_text,
        inputs=resolved_inputs,
        metadata=failure_metadata,
        start_time=start_time,
        end_time=end_time,
    )
    trace.emit_step_complete(
        step.name,
        run_id,
        "failed",
        {
            "error": err_text,
            "attempted_models": attempted_models,
            "attempt_errors": attempt_errors,
            **({"lane_crossings": lane_crossings} if lane_crossings else {}),
        },
    )
    return _AwaitableStateUpdate(
        {
            "context": ctx,
            "steps": steps,
            "current_step": step.name,
            "errors": [f"Step {step.name} failed: {err_text}"],
        }
    )


def _build_success_update(
    step: StepConfig,
    state: WorkflowState,
    ctx: dict[str, Any],
    resolved_inputs: dict[str, Any],
    run_id: str,
    start_time: datetime,
    trace: TraceAdapter,
    response_text: str,
    metadata: dict[str, Any],
    attempt_errors: list[dict[str, Any]],
    attempted_models: list[str],
    lane_crossings: list[dict[str, Any]] | None = None,
) -> _AwaitableStateUpdate:
    """Record a successful step, mapping outputs to context and emitting traces."""
    if attempt_errors:
        metadata["attempted_models"] = attempted_models
        metadata["attempt_errors"] = attempt_errors
    if lane_crossings:
        metadata["lane_crossings"] = lane_crossings

    step_outputs = parse_step_outputs(
        response_text,
        expected_output_keys=expected_output_keys(
            step.outputs,
            step.output_contracts,
        )
        or None,
        # Checked below, once an alias has been moved to its declared name.
        warn_on_missing=False,
    )
    try:
        step_outputs = validate_and_normalize_artifacts(
            step_outputs,
            enforced_contracts(step.output_contracts),
        )
    except ArtifactContractError as error:
        # response_ok already validated this text for contracted steps, but
        # its parse pass uses a different expected-key list, so this
        # re-validation is not provably redundant. Fail with the same
        # structured diagnostics the other call sites emit instead of leaking
        # a raw exception into the stream handler.
        diagnostics = [item.as_dict() for item in error.diagnostics]
        return _build_failure_update(
            step,
            state,
            ctx,
            resolved_inputs,
            run_id,
            start_time,
            trace,
            [
                *attempt_errors,
                {
                    "model": None,
                    "error": str(error),
                    "retryable": False,
                    "contract_diagnostics": diagnostics,
                },
            ],
            attempted_models,
            failure_message=str(error),
            failure_metadata={"contract_diagnostics": diagnostics},
            lane_crossings=lane_crossings,
        )
    warn_missing_outputs(step_outputs, list(step.outputs))

    # Map outputs to context
    ctx = map_step_outputs_to_context(step, step_outputs, ctx)

    end_time = datetime.now(UTC)
    steps = record_step_result(
        state,
        step.name,
        "success",
        step_outputs,
        inputs=resolved_inputs,
        metadata=metadata,
        start_time=start_time,
        end_time=end_time,
    )

    trace.emit_step_complete(step.name, run_id, "success", step_outputs)

    return _AwaitableStateUpdate(
        {
            "context": ctx,
            "steps": steps,
            "current_step": step.name,
            "messages": [AIMessage(content=response_text)],
            "metadata": metadata,
        }
    )


def _build_llm_node(
    step: StepConfig,
    tier: int,
    trace: TraceAdapter,
    create_agent_fn: Any,
    get_candidates_fn: Any,
) -> Any:
    """Build the tier-1+ LLM-backed node closure with runtime failover."""
    model_candidates = get_candidates_fn(
        tier,
        step.model_override,
        include_unavailable=False,
    )
    agent_cache: dict[str, Any] = {}

    # New optional per-step config is passed only when set so that existing
    # create_agent stand-ins (tests monkeypatch keyword-only fakes) keep
    # working unchanged for steps that don't use it.
    extra_agent_kwargs: dict[str, Any] = {}
    if step.persona:
        extra_agent_kwargs["persona"] = step.persona
    if step.model_params is not None:
        extra_agent_kwargs["model_params"] = step.model_params

    def _get_agent_for_model(model_id: str) -> Any:
        cached = agent_cache.get(model_id)
        if cached is not None:
            return cached
        agent = create_agent_fn(
            step.agent,
            tool_names=step.tools,
            prompt_file=step.prompt_file,
            model_override=model_id,
            **extra_agent_kwargs,
        )
        agent_cache[model_id] = agent
        return agent

    def _llm_node(
        state: WorkflowState,
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        run_id = state.get("context", {}).get("workflow_run_id", "")
        start_time = datetime.now(UTC)
        try:
            ctx, resolved_inputs = resolve_inputs_into_context(step, state)
        except ArtifactContractError as error:
            diagnostics = [item.as_dict() for item in error.diagnostics]
            trace.emit_step_start(step.name, run_id, {})
            return _build_failure_update(
                step,
                state,
                dict(state.get("context", {})),
                {},
                run_id,
                start_time,
                trace,
                [
                    {
                        "model": None,
                        "error": str(error),
                        "retryable": False,
                        "contract_diagnostics": diagnostics,
                    }
                ],
                [],
                failure_message=str(error),
                failure_metadata={"contract_diagnostics": diagnostics},
            )
        trace.emit_step_start(step.name, run_id, resolved_inputs)

        task_description = build_task_description(step, resolved_inputs)

        # A response that yields none of the step's declared outputs (e.g. a
        # weak model refusing because no bound tool "generates migrations")
        # is as unusable as a provider error — let the failover loop try the
        # next candidate. Uncontracted no-LLM steps preserve placeholder-mode
        # behavior; contracted steps reject placeholder content honestly.
        declared_keys = [
            key
            for key in expected_output_keys(step.outputs, step.output_contracts)
            if key != "raw_response"
        ]
        contracts = enforced_contracts(step.output_contracts)
        contract_diagnostics: list[dict[str, str]] = []
        response_ok: Callable[[str], bool] | None = None
        if declared_keys and (contracts or not is_agentic_no_llm_enabled()):

            def response_ok(text: str) -> bool:
                parsed = parse_step_outputs(
                    text,
                    expected_output_keys=declared_keys,
                    warn_on_missing=False,
                )
                if contracts:
                    contract_diagnostics.clear()
                    try:
                        validate_and_normalize_artifacts(
                            parsed,
                            contracts,
                        )
                    except ArtifactContractError as error:
                        contract_diagnostics.extend(
                            item.as_dict() for item in error.diagnostics
                        )
                        return False
                    return True
                return any(key in parsed for key in declared_keys)

        from ..engine.tool_recording import recording_step
        from ..governance.approval import approval_context

        callbacks = config.get("callbacks") if isinstance(config, dict) else None
        invoke_config: dict[str, Any] | None = (
            {
                "callbacks": callbacks,
                "metadata": {"arp_step": step.name},
            }
            if callbacks
            else None
        )

        with (
            recording_step(step.name),
            approval_context(run_id=run_id or None, step_name=step.name),
        ):
            outcome = _invoke_with_failover(
                step,
                task_description,
                model_candidates,
                _get_agent_for_model,
                response_ok=response_ok,
                reject_last_invalid=bool(contracts),
                rejection_diagnostics=contract_diagnostics,
                invoke_config=invoke_config,
            )

        if outcome["agent_result"] is None:
            terminal_error = (
                outcome["attempt_errors"][-1] if outcome["attempt_errors"] else {}
            )
            terminal_semantic = terminal_error.get("semantic_invalid") is True
            return _build_failure_update(
                step,
                state,
                ctx,
                resolved_inputs,
                run_id,
                start_time,
                trace,
                outcome["attempt_errors"],
                outcome["attempted_models"],
                failure_metadata=(
                    {"contract_diagnostics": contract_diagnostics}
                    if contract_diagnostics and terminal_semantic
                    else None
                ),
                lane_crossings=outcome["lane_crossings"],
            )

        return _build_success_update(
            step,
            state,
            ctx,
            resolved_inputs,
            run_id,
            start_time,
            trace,
            outcome["response_text"],
            outcome["metadata"],
            outcome["attempt_errors"],
            outcome["attempted_models"],
            lane_crossings=outcome["lane_crossings"],
        )

    return _llm_node


def make_step_node(
    step: StepConfig,
    workflow: WorkflowConfig,
    trace_adapter: TraceAdapter | None = None,
    *,
    validate_only: bool = False,
    _create_agent_fn: Any = None,
    _get_candidates_fn: Any = None,
) -> Any:
    """Create a graph node function for a workflow step.

    Returns a callable ``(state) -> state_update`` suitable for
    ``graph.add_node()``.

    Parameters
    ----------
    _create_agent_fn:
        Override for ``create_agent``.  Supplied by ``graph.py`` so that
        ``monkeypatch.setattr(graph_module, "create_agent", ...)`` in tests
        propagates into node closures created by this factory.
    _get_candidates_fn:
        Override for ``get_model_candidates_for_tier``.  Same rationale.
    """
    _create_agent = _create_agent_fn if _create_agent_fn is not None else create_agent
    _get_candidates = (
        _get_candidates_fn
        if _get_candidates_fn is not None
        else get_model_candidates_for_tier
    )

    tier = parse_agent_tier(step.agent)
    _trace = trace_adapter or NullTraceAdapter()

    # Per-step observer gating: an explicit observers list that omits "trace"
    # silences engine trace emission for this step (None means all channels).
    if step.observers is not None and "trace" not in step.observers:
        _trace = NullTraceAdapter()

    # Tier 0: deterministic
    if tier == 0:
        return _build_tier0_node(step, _trace)

    # Validation mode: compile graph shape without requiring provider/model setup.
    if validate_only:
        return _build_validation_node(step)

    # Tier 1+: LLM-backed agent with runtime failover chain
    return _build_llm_node(step, tier, _trace, _create_agent, _get_candidates)


# ---------------------------------------------------------------------------
# Graph topology / wiring helpers
# ---------------------------------------------------------------------------


def wrap_with_skip_check(step: StepConfig, node_fn: Any) -> Any:
    """Wrap a node function with a self-skip check for conditional steps.

    When the step's ``when`` condition evaluates to False, the node
    returns immediately with ``status: "skipped"`` and empty outputs.
    This ensures the node still "completes" in LangGraph, firing its
    outgoing edges so downstream join-nodes are not orphaned.
    """
    when_expr = step.when

    def _self_skip_node(state: WorkflowState) -> dict[str, Any]:
        if not evaluate_condition(when_expr, dict(state)):
            logger.info("Step '%s' self-skipped (when condition not met)", step.name)
            return {
                "context": dict(state.get("context", {})),
                "steps": {
                    **state.get("steps", {}),
                    step.name: {
                        "status": "skipped",
                        "outputs": {},
                        "loop_iteration": 0,
                    },
                },
                "current_step": step.name,
            }
        update: dict[str, Any] = node_fn(state)
        return update

    return _self_skip_node


def add_step_nodes(
    graph: StateGraph,
    config: WorkflowConfig,
    trace_adapter: TraceAdapter | None = None,
    *,
    validate_only: bool = False,
    _create_agent_fn: Any = None,
    _get_candidates_fn: Any = None,
) -> None:
    """Add one graph node per configured workflow step."""
    for step in config.steps:
        node_fn = make_step_node(
            step,
            config,
            trace_adapter,
            validate_only=validate_only,
            _create_agent_fn=_create_agent_fn,
            _get_candidates_fn=_get_candidates_fn,
        )
        if step.when:
            node_fn = wrap_with_skip_check(step, node_fn)
        graph.add_node(step.name, node_fn)


def build_graph(
    config: WorkflowConfig,
    trace_adapter: TraceAdapter | None = None,
    *,
    validate_only: bool = False,
    _create_agent_fn: Any = None,
    _get_candidates_fn: Any = None,
) -> StateGraph:
    """Populate and return a fully wired (uncompiled) ``StateGraph``.

    Parameters
    ----------
    config:
        Parsed workflow config from YAML.
    trace_adapter:
        Optional trace adapter for step-level observability.
    validate_only:
        When True, wire graph topology without constructing live agents.
    _create_agent_fn:
        Override for ``create_agent`` (used by ``graph.py`` for monkeypatch support).
    _get_candidates_fn:
        Override for ``get_model_candidates_for_tier`` (same rationale).

    Returns
    -------
    A ``StateGraph`` with all nodes and edges added, ready for
    ``compile_graph()`` (or ``graph.compile()`` directly).
    """
    graph: StateGraph = StateGraph(WorkflowState)

    add_step_nodes(
        graph,
        config,
        trace_adapter,
        validate_only=validate_only,
        _create_agent_fn=_create_agent_fn,
        _get_candidates_fn=_get_candidates_fn,
    )
    wire_graph_edges(graph, config)

    return graph
