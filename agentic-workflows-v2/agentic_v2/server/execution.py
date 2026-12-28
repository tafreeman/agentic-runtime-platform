"""Workflow execution orchestration.

Contains the background-task lifecycle for running workflows, streaming
LangGraph events via WebSocket, and optionally scoring with an LLM judge.

Responsibilities housed here
-----------------------------
- LangChain runner singleton lifecycle (_get_lc_runner).
- Judge model resolution (_resolve_judge_model).
- Stream payload materialization and artifact offload
  (_materialize_stream_payload, _stream_dict, and helpers).
- Stream result assembly from aggregated state (_build_stream_result).
- LangGraph streaming orchestration (_stream_and_run, _run_native_stream).
- Native-adapter execution (_run_via_native_adapter).
- Full background task lifecycle (_run_and_evaluate).

Extracted to sibling modules
-----------------------------
- _stream_merge: pure state-merge helpers (_merge_stream_state etc.).
- _step_events: step-event builders and WebSocket broadcast per step.

Public API
----------
_get_lc_runner
    Lazily initialise the LangChain runner singleton.
invalidate_compiled_workflow
    Drop the runner's compiled-graph cache entries for one workflow.
_resolve_judge_model
    Resolve the LLM model identifier for the evaluation judge.
_merge_stream_state
    Merge a streamed LangGraph node update into aggregate state.
_run_via_native_adapter
    Execute a workflow through a non-LangChain adapter.
_stream_and_run
    Stream LangGraph events then build a WorkflowResult.
_run_and_evaluate
    Full background task: execute, evaluate, broadcast, log.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import yaml

from ..contracts import StepResult, StepStatus, WorkflowResult
from ..core.tenant import DEFAULT_TENANT_ID
from ..engine.llm_placeholder import mark_degraded
from ..governance.approval import approval_context
from ..install_hints import LANGCHAIN_MISSING_MESSAGE
from ..langchain.config import load_workflow_config
from ..langchain.dependencies import (
    is_missing_langchain_dependency_error,
    to_missing_langchain_dependency_error,
)

# LangChain imports — optional.
try:
    from ..langchain import WorkflowRunner as LangChainRunner

    _LANGCHAIN_AVAILABLE = True
    _LANGCHAIN_IMPORT_ERROR: ImportError | None = None
except ImportError as exc:
    if not is_missing_langchain_dependency_error(exc):
        raise
    _LANGCHAIN_AVAILABLE = False
    _LANGCHAIN_IMPORT_ERROR = to_missing_langchain_dependency_error(exc)

from ..integrations.otel import create_trace_adapter
from ..scoring.evaluation_scoring import JudgeRequiredError
from ..scoring.judge import LLMJudge
from ..scoring.step_scoring import build_step_scoring_listener
from ..ui_settings import ModelPack, model_pack_routing
from ..workflows.run_logger import RunLogger
from . import websocket
from ._step_events import (  # noqa: F401
    _broadcast_node_steps,
    _process_streamed_step,
    _step_duration_ms,
    _step_end_event,
    _step_start_event,
)

# Re-export pure helpers from extracted sibling modules so that tests and
# callers that do ``from agentic_v2.server import execution`` and then access
# ``execution._merge_stream_state`` (or any other helper) continue to work
# unchanged.  The ``noqa: F401`` suppresses the "imported but unused" warning
# for these intentional re-exports.
from ._stream_merge import (  # noqa: F401
    _cancelled_steps_update,
    _merge_step_updates,
    _merge_stream_payload,
    _merge_stream_state,
    _unfinished_steps_update,
)
from .evaluation import score_workflow_result
from .result_normalization import as_dict, coerce_step_status, normalize_workflow_result

logger = logging.getLogger(__name__)

# LangChain runner — lazily initialised so the server starts without langchain
_lc_runner = None
run_logger = RunLogger()


def _get_lc_runner() -> Any:
    """Lazily initialize the LangChain runner."""
    global _lc_runner
    if not _LANGCHAIN_AVAILABLE:
        from fastapi import HTTPException

        detail = (
            str(_LANGCHAIN_IMPORT_ERROR)
            if _LANGCHAIN_IMPORT_ERROR is not None
            else LANGCHAIN_MISSING_MESSAGE
        )
        raise HTTPException(
            status_code=501,
            detail=detail,
        )
    if _lc_runner is None:
        _lc_runner = LangChainRunner(trace_adapter=create_trace_adapter())
    return _lc_runner


def invalidate_compiled_workflow(workflow_name: str) -> int:
    """Drop the runner's compiled-graph cache entries for *workflow_name*.

    Called from the ``PUT /api/workflows/{name}`` save path (right after the
    YAML config cache is cleared) so an edited workflow definition takes
    effect on the next run without a process restart.  Safe no-op returning
    0 when the LangChain runner singleton has not been initialised yet —
    nothing can be cached before first use.
    """
    if _lc_runner is None:
        return 0
    removed: int = _lc_runner.invalidate_compiled_workflow(workflow_name)
    return removed


def _resolve_judge_model(model_pack: ModelPack | None = None) -> str | None:
    """Resolve the LLM model identifier for the evaluation judge.

    Precedence mirrors tier routing, where deployment/env configuration
    outranks the run's pack and the pack outranks generic fallbacks:

    1. ``AGENTIC_JUDGE_MODEL`` environment variable.
    2. ``judge_model`` from the run's resolved model pack, if any.
    3. ``AGENTIC_MODEL_TIER_2``, then ``AGENTIC_MODEL_TIER_1``.

    Args:
        model_pack: Model pack resolved for this run, or None when the run
            uses default routing.

    Returns:
        Model identifier string, or None if no judge model is configured.
    """
    env_value = os.getenv("AGENTIC_JUDGE_MODEL")  # env-pass: dynamic model tier config
    if env_value and env_value.strip():
        return env_value.strip()
    if model_pack is not None and model_pack.judge_model:
        pack_value = model_pack.judge_model.strip()
        if pack_value:
            return pack_value
    for key in ("AGENTIC_MODEL_TIER_2", "AGENTIC_MODEL_TIER_1"):
        value = os.getenv(key)  # env-pass: dynamic model tier config
        if value and value.strip():
            return value.strip()
    return None


def _safe_stream_artifact_segment(value: str) -> str:
    """Return a filesystem-safe path segment for stream artifacts."""
    cleaned = "".join(
        char if char.isalnum() or char in {"-", "_"} else "_" for char in value
    ).strip("_")
    return cleaned[:80] or "artifact"


def _looks_like_code_artifact(key_path: str, value: str) -> bool:
    """Heuristic for code-like payloads that should not ride the WebSocket."""
    key = key_path.lower()
    if any(part in key for part in ("code", "script", "source")):
        return "\n" in value or len(value) > 200
    return len(value) > 4_000


def _stream_artifact_extension(key_path: str, value: str) -> str:
    """Pick a useful extension for a materialized text artifact."""
    lowered = key_path.lower()
    stripped = value.lstrip()
    if (
        "python" in lowered
        or "api_code" in lowered
        or stripped.startswith(("def ", "class ", "from ", "import "))
    ):
        return ".py"
    if "typescript" in lowered or lowered.endswith("_ts") or "tsx" in lowered:
        return ".ts"
    if "javascript" in lowered or lowered.endswith("_js") or "jsx" in lowered:
        return ".js"
    if "sql" in lowered or "migration" in lowered:
        return ".sql"
    return ".txt"


def _materialize_stream_payload(
    value: Any,
    *,
    run_id: str,
    step_name: str,
    direction: str,
    tenant_id: str = DEFAULT_TENANT_ID,
    key_path: str = "value",
) -> Any:
    """Replace code-like stream strings with on-disk artifact references."""
    if isinstance(value, Mapping):
        return {
            str(key): _materialize_stream_payload(
                item,
                run_id=run_id,
                step_name=step_name,
                direction=direction,
                tenant_id=tenant_id,
                key_path=f"{key_path}.{key}",
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [
            _materialize_stream_payload(
                item,
                run_id=run_id,
                step_name=step_name,
                direction=direction,
                tenant_id=tenant_id,
                key_path=f"{key_path}.{index}",
            )
            for index, item in enumerate(value)
        ]
    if not isinstance(value, str) or not _looks_like_code_artifact(key_path, value):
        return value

    artifact_root = (
        run_logger.for_tenant(tenant_id).runs_dir
        / "_stream_artifacts"
        / _safe_stream_artifact_segment(run_id)
        / _safe_stream_artifact_segment(step_name)
        / _safe_stream_artifact_segment(direction)
    )
    artifact_root.mkdir(parents=True, exist_ok=True)
    filename = _safe_stream_artifact_segment(key_path) + _stream_artifact_extension(
        key_path, value
    )
    artifact_path = (artifact_root / filename).resolve()
    artifact_root_resolved = artifact_root.resolve()
    try:
        artifact_path.relative_to(artifact_root_resolved)
    except ValueError:
        raise ValueError(f"Unsafe stream artifact path: {artifact_path}") from None
    artifact_path.write_text(value, encoding="utf-8")
    return {
        "artifact_path": str(artifact_path),
        "bytes": len(value.encode("utf-8")),
        "content_type": "text/plain",
    }


def _stream_dict(
    value: Any,
    *,
    run_id: str,
    step_name: str,
    direction: str,
    tenant_id: str = DEFAULT_TENANT_ID,
) -> dict[str, Any]:
    """Normalize a stream payload and materialize large/code-like text leaves."""
    normalized = as_dict(value)
    materialized = _materialize_stream_payload(
        normalized,
        run_id=run_id,
        step_name=step_name,
        direction=direction,
        tenant_id=tenant_id,
    )
    return materialized if isinstance(materialized, dict) else as_dict(materialized)


# Wire the stream-dict callable into _step_events so that _step_start_event
# and _step_end_event can call it without creating a circular import.
from . import _step_events as _step_events_mod

_step_events_mod.set_stream_dict_materializer(_stream_dict)


async def _run_via_native_adapter(
    adapter_name: str,
    workflow_name: str,
    run_id: str,
    workflow_inputs: dict[str, Any],
    on_update: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
) -> WorkflowResult:
    """Execute a workflow through a non-LangChain adapter and return a normalised
    :class:`WorkflowResult`.

    Args:
        adapter_name: Registered adapter name (e.g. ``"native"``).
        workflow_name: Name of the workflow to execute.
        run_id: Unique run identifier (used as ``workflow_id``).
        workflow_inputs: Input variables for the workflow.
        on_update: Optional async callback for step/workflow events.

    Returns:
        A fully populated :class:`WorkflowResult`.
    """
    from ..adapters.workflows import execute_workflow, load_workflow

    definition = load_workflow(adapter_name, workflow_name)
    return await execute_workflow(
        adapter_name, definition, workflow_inputs, run_id=run_id, on_update=on_update
    )


def _planned_native_step_names(adapter_name: str, workflow_name: str) -> list[str]:
    """Best-effort extraction of planned step names for a native workflow."""
    try:
        from ..adapters.workflows import load_workflow

        definition = load_workflow(adapter_name, workflow_name)
    except Exception:
        return []
    steps = getattr(definition, "steps", None)
    if isinstance(steps, Mapping):
        return [str(name) for name in steps]
    if isinstance(steps, list):
        names: list[str] = []
        for step in steps:
            name = getattr(step, "name", None)
            if isinstance(name, str) and name:
                names.append(name)
        return names
    return []


async def _run_native_stream(
    adapter_name: str,
    workflow_name: str,
    run_id: str,
    workflow_inputs: dict[str, Any],
) -> WorkflowResult:
    """Execute via a non-LangChain adapter, broadcasting and scoring updates."""
    scoring_listener = build_step_scoring_listener()
    started_at = datetime.now(UTC)
    observed_steps: dict[str, StepResult] = {}
    running_steps: set[str] = set()
    step_start_times: dict[str, datetime] = {}

    async def _broadcast_and_score_update(event: dict[str, Any]) -> None:
        """Broadcast to WebSocket clients and collect per-step scores."""
        event_type = event.get("type")
        step_name = event.get("step")
        if event_type == "step_start" and isinstance(step_name, str) and step_name:
            running_steps.add(step_name)
            step_start_times.setdefault(step_name, datetime.now(UTC))
        elif event_type == "step_end" and isinstance(step_name, str) and step_name:
            running_steps.discard(step_name)
            end_dt = datetime.now(UTC)
            start_dt = step_start_times.get(step_name, end_dt)
            metadata: dict[str, Any] = {}
            if event.get("tokens_used") is not None:
                metadata["tokens_used"] = event["tokens_used"]
            observed_steps[step_name] = StepResult(
                step_name=step_name,
                status=coerce_step_status(event.get("status")),
                tier=event.get("tier") if isinstance(event.get("tier"), int) else None,
                model_used=(
                    event.get("model_used")
                    if isinstance(event.get("model_used"), str)
                    else None
                ),
                input_data=as_dict(event.get("input")),
                output_data=as_dict(event.get("output")),
                error=(
                    str(event.get("error")) if event.get("error") is not None else None
                ),
                start_time=start_dt,
                end_time=end_dt,
                metadata=metadata,
            )

        if scoring_listener is not None:
            await scoring_listener.handle_update(event)
        if event_type == "workflow_end":
            # _run_and_evaluate broadcasts the authoritative workflow_end
            # (with evaluation_enabled); the engine's own copy would end SSE
            # streams before evaluation events arrive.
            return
        await websocket.manager.broadcast(run_id, event)

    try:
        result = await _run_via_native_adapter(
            adapter_name,
            workflow_name,
            run_id,
            workflow_inputs,
            on_update=_broadcast_and_score_update,
        )
    except asyncio.CancelledError:
        logger.info("Native workflow execution cancelled for run_id=%s", run_id)
        now_dt = datetime.now(UTC)
        now_iso = now_dt.isoformat()
        for step_name in list(running_steps):
            start_dt = step_start_times.get(step_name, now_dt)
            cancelled_step = StepResult(
                step_name=step_name,
                status=StepStatus.CANCELLED,
                error="Workflow cancelled by user",
                error_type="CancelledError",
                start_time=start_dt,
                end_time=now_dt,
            )
            observed_steps[step_name] = cancelled_step
            try:
                await websocket.manager.broadcast(
                    run_id,
                    {
                        "type": "step_end",
                        "run_id": run_id,
                        "step": step_name,
                        "status": StepStatus.CANCELLED.value,
                        "duration_ms": cancelled_step.duration_ms or 0.0,
                        "model_used": None,
                        "tokens_used": None,
                        "tier": None,
                        "input": {},
                        "output": {},
                        "error": cancelled_step.error,
                        "timestamp": now_iso,
                    },
                )
            except Exception:
                logger.warning(
                    "Could not broadcast cancelled step_end for run_id=%s step=%s",
                    run_id,
                    step_name,
                    exc_info=True,
                )

        planned_names = _planned_native_step_names(adapter_name, workflow_name)
        for step_name in planned_names:
            if step_name in observed_steps:
                continue
            skipped_step = StepResult(
                step_name=step_name,
                status=StepStatus.SKIPPED,
                start_time=now_dt,
                end_time=now_dt,
                metadata={"skip_reason": "workflow cancelled"},
            )
            observed_steps[step_name] = skipped_step
            try:
                await websocket.manager.broadcast(
                    run_id,
                    {
                        "type": "step_end",
                        "run_id": run_id,
                        "step": step_name,
                        "status": StepStatus.SKIPPED.value,
                        "duration_ms": 0.0,
                        "model_used": None,
                        "tokens_used": None,
                        "tier": None,
                        "input": {},
                        "output": {},
                        "error": None,
                        "timestamp": now_iso,
                    },
                )
            except Exception:
                logger.warning(
                    "Could not broadcast skipped step_end for run_id=%s step=%s",
                    run_id,
                    step_name,
                    exc_info=True,
                )

        ordered_steps: list[StepResult] = []
        seen_names: set[str] = set()
        for step_name in planned_names:
            if step_name in observed_steps:
                ordered_steps.append(observed_steps[step_name])
                seen_names.add(step_name)
        for step_name, step_res in observed_steps.items():
            if step_name not in seen_names:
                ordered_steps.append(step_res)

        cancelled_result = WorkflowResult(
            workflow_id=run_id,
            workflow_name=workflow_name,
            steps=ordered_steps,
            overall_status=StepStatus.CANCELLED,
            start_time=started_at,
            end_time=now_dt,
            final_output={},
            metadata={"cancelled": True},
        )
        if scoring_listener is not None:
            cancelled_result.metadata["step_scores"] = scoring_listener.get_summary()
        return cancelled_result

    if scoring_listener is not None:
        result.metadata["step_scores"] = scoring_listener.get_summary()
    return result


async def _stream_and_run(
    workflow_name: str,
    run_id: str,
    workflow_inputs: dict[str, Any],
    adapter_name: str = "langchain",
    tenant_id: str = DEFAULT_TENANT_ID,
    model_override: str | None = None,
    use_cache: bool = True,
) -> WorkflowResult:
    """Stream LangGraph node events to WebSocket clients, then build a final
    WorkflowResult.

    When *adapter_name* is ``"langchain"`` (the default), iterates over the
    LangGraph async stream, broadcasting ``step_start`` and ``step_end``
    events via WebSocket.  If the stream raises, the run is returned as
    failed with the steps completed so far; it is never executed a second
    time, because completed steps and their tool calls would repeat.  The
    step that raised is recorded ``failed`` and any other planned step
    without a result ``skipped``.

    Args:
        workflow_name: Name of the workflow to execute.
        run_id: Unique run identifier.
        workflow_inputs: Input variables for the workflow.
        adapter_name: Execution adapter to use (default ``"langchain"``).
        model_override: Optional full prefixed model id applied to every
            step for this run (langchain adapter only; the route rejects it
            for other adapters).
        use_cache: Whether the LangChain runner may read and populate its
            shared compiled-graph cache.  Pass False when run-scoped
            routing state (an active model pack) would be baked into the
            compiled graph, mirroring the ``model_override`` cache bypass.
            Ignored by non-langchain adapters.

    Returns:
        The completed :class:`WorkflowResult`.
    """
    if adapter_name != "langchain":
        return await _run_native_stream(
            adapter_name,
            workflow_name,
            run_id,
            workflow_inputs,
        )

    scoring_listener = build_step_scoring_listener()
    started_perf = time.perf_counter()
    step_start_times: dict[str, float] = {}
    last_status_by_step: dict[str, str] = {}
    aggregated_state: dict[str, Any] = {
        "context": {},
        "steps": {},
        "outputs": {},
        "errors": [],
    }

    # Per-step observer channel config (None = every channel enabled).
    step_observers: dict[str, list[str] | None] | None = None
    planned_step_names: list[str] = []
    try:
        # File I/O + YAML parse (on cache miss) stays off the event loop.
        workflow_cfg = await asyncio.to_thread(load_workflow_config, workflow_name)
        step_observers = {s.name: s.observers for s in workflow_cfg.steps}
        planned_step_names = [s.name for s in workflow_cfg.steps]
    except (OSError, ValueError, yaml.YAMLError) as exc:
        logger.debug("Observer config unavailable for %s: %s", workflow_name, exc)
    except Exception:
        logger.exception("Unexpected observer config error for %s", workflow_name)

    cancelled = False
    try:
        async for node_update in _get_lc_runner().astream(
            workflow_name,
            thread_id=run_id,
            model_override=model_override,
            use_cache=use_cache,
            **workflow_inputs,
        ):
            if not isinstance(node_update, Mapping):
                continue

            _merge_stream_state(aggregated_state, node_update)
            now = datetime.now(UTC).isoformat()
            await _broadcast_node_steps(
                node_update,
                aggregated_state=aggregated_state,
                run_id=run_id,
                tenant_id=tenant_id,
                now=now,
                step_start_times=step_start_times,
                last_status_by_step=last_status_by_step,
                scoring_listener=scoring_listener,
                step_observers=step_observers,
            )
    except asyncio.CancelledError:
        cancelled = True
        logger.info("Workflow stream cancelled for run_id=%s", run_id)
        if not planned_step_names:
            try:
                cfg = load_workflow_config(workflow_name)
                planned_step_names = [step.name for step in getattr(cfg, "steps", [])]
            except Exception:
                planned_step_names = []
        cancelled_update = _cancelled_steps_update(
            planned_step_names,
            aggregated_state["steps"],
            last_status_by_step,
        )
        _merge_stream_state(aggregated_state, cancelled_update)
        try:
            await _broadcast_node_steps(
                cancelled_update,
                aggregated_state=aggregated_state,
                run_id=run_id,
                tenant_id=tenant_id,
                now=datetime.now(UTC).isoformat(),
                step_start_times=step_start_times,
                last_status_by_step=last_status_by_step,
                scoring_listener=scoring_listener,
                step_observers=step_observers,
            )
        except Exception:
            logger.warning(
                "Could not report cancelled steps for run_id=%s",
                run_id,
                exc_info=True,
            )
    except Exception as stream_err:
        logger.warning(
            "Workflow stream failed for run_id=%s: %s",
            run_id,
            stream_err,
            exc_info=True,
        )
        # An exception with no message must still mark the run as failed.
        aggregated_state["errors"].append(str(stream_err) or type(stream_err).__name__)
        # Record the whole plan, not only the steps that reported a result.
        cfg = load_workflow_config(workflow_name)
        unfinished = _unfinished_steps_update(
            [step.name for step in cfg.steps], aggregated_state["steps"], stream_err
        )
        _merge_stream_state(aggregated_state, unfinished)
        try:
            await _broadcast_node_steps(
                unfinished,
                aggregated_state=aggregated_state,
                run_id=run_id,
                tenant_id=tenant_id,
                now=datetime.now(UTC).isoformat(),
                step_start_times=step_start_times,
                last_status_by_step=last_status_by_step,
                scoring_listener=scoring_listener,
                step_observers=step_observers,
            )
        except Exception:
            # The broadcast may be what failed; the run record still matters.
            logger.warning(
                "Could not report unfinished steps for run_id=%s",
                run_id,
                exc_info=True,
            )

    result = _build_stream_result(
        aggregated_state,
        workflow_name=workflow_name,
        run_id=run_id,
        started_perf=started_perf,
        overall_status=StepStatus.CANCELLED if cancelled else StepStatus.SUCCESS,
    )
    if cancelled:
        result.metadata["cancelled"] = True
    if scoring_listener is not None:
        result.metadata["step_scores"] = scoring_listener.get_summary()
    return result


def _build_stream_result(
    aggregated_state: dict[str, Any],
    *,
    workflow_name: str,
    run_id: str,
    started_perf: float,
    overall_status: StepStatus = StepStatus.SUCCESS,
) -> WorkflowResult:
    """Resolve outputs/metadata from aggregate state into a WorkflowResult."""
    workflow_cfg = load_workflow_config(workflow_name)
    resolved_outputs = _get_lc_runner().resolve_outputs(workflow_cfg, aggregated_state)
    if not isinstance(resolved_outputs, dict):
        resolved_outputs = {}
    if not resolved_outputs:
        resolved_outputs = as_dict(aggregated_state.get("outputs"))

    token_counts, models_used = _get_lc_runner().extract_metadata(aggregated_state)
    errors = [str(err) for err in aggregated_state.get("errors", []) if err]

    step_state = aggregated_state.get("steps", {})
    raw_result = SimpleNamespace(
        steps=step_state,
        token_counts=token_counts,
        models_used=models_used,
        errors=errors,
        overall_status=overall_status,
        elapsed_seconds=max(0.0, time.perf_counter() - started_perf),
        final_output=resolved_outputs,
    )
    return normalize_workflow_result(
        raw_result,
        workflow_name=workflow_name,
        run_id=run_id,
    )


async def _execute_run(
    workflow_name: str,
    run_id: str,
    workflow_inputs: dict[str, Any],
    evaluation: Any,
    adapter_name: str,
    tenant_id: str,
    model_override: str | None,
    model_pack: ModelPack | None,
) -> tuple[WorkflowResult, list[dict[str, str]]]:
    """Run phase: broadcast ``workflow_start``, execute, broadcast ``workflow_end``.

    Returns the result and the degraded-step entries stamped onto it.
    """
    websocket.manager.bind_run_tenant(run_id, tenant_id)
    await websocket.manager.broadcast(
        run_id,
        {
            "type": "workflow_start",
            "run_id": run_id,
            "workflow_name": workflow_name,
            "timestamp": datetime.now(UTC).isoformat(),
        },
    )
    with (
        model_pack_routing(model_pack),
        approval_context(run_id=run_id, tenant_id=tenant_id),
    ):
        # Pack tier chains are read at graph-compile time, so a run with
        # an active pack must bypass the shared compiled-graph cache
        # (same rule as model_override): the pack-blind cache is neither
        # read from nor poisoned by pack-specific compiles.
        result = await _stream_and_run(
            workflow_name,
            run_id,
            workflow_inputs,
            adapter_name=adapter_name,
            tenant_id=tenant_id,
            model_override=model_override,
            use_cache=model_pack is None,
        )

    # Steps whose LLM call failed or was blocked return placeholder output
    # the engine records as SUCCESS; surface them so no consumer of this
    # run mistakes it for a clean success.
    is_cancelled = result.overall_status == StepStatus.CANCELLED
    degraded = [] if is_cancelled else mark_degraded(result)
    if is_cancelled:
        status = StepStatus.CANCELLED.value
    else:
        status = "degraded" if degraded else result.overall_status.value
    workflow_errors = [
        step.error
        for step in result.steps
        if step.status == StepStatus.FAILED and step.error
    ]
    metadata_errors = result.metadata.get("errors")
    if isinstance(metadata_errors, list):
        workflow_errors.extend(str(err) for err in metadata_errors if err)
    workflow_errors.extend(
        f"Step '{d['step']}' produced placeholder output "
        f"({d['reason']}): {d['detail']}"
        for d in degraded
    )

    await websocket.manager.broadcast(
        run_id,
        {
            "type": "workflow_end",
            "run_id": run_id,
            "status": status,
            "outputs": result.final_output,
            "elapsed_seconds": (
                (result.total_duration_ms or 0.0) / 1000.0
                if result.total_duration_ms is not None
                else 0.0
            ),
            "errors": workflow_errors,
            **({"degraded_steps": degraded} if degraded else {}),
            # Tells SSE consumers whether evaluation events follow, so
            # they keep the stream open past workflow_end. Cancelled runs
            # skip post-run evaluation so streams terminate immediately.
            "evaluation_enabled": (
                False if is_cancelled else bool(evaluation and evaluation.enabled)
            ),
            "timestamp": datetime.now(UTC).isoformat(),
        },
    )
    return result, degraded


async def _evaluate_and_score(
    result: WorkflowResult,
    run_id: str,
    workflow_def: Any,
    evaluation: Any,
    dataset_sample: dict[str, Any] | None,
    dataset_meta: dict[str, Any] | None,
    model_pack: ModelPack | None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Evaluate phase: score the result and broadcast the evaluation events.

    Returns ``(scored_evaluation, evaluation_error)``; both are ``None`` when
    evaluation is not enabled.
    """
    if not (evaluation and evaluation.enabled):
        return None, None

    scored_evaluation: dict[str, Any] | None = None
    evaluation_error: str | None = None
    await websocket.manager.broadcast(
        run_id,
        {
            "type": "evaluation_start",
            "run_id": run_id,
            "timestamp": datetime.now(UTC).isoformat(),
        },
    )
    judge_model = _resolve_judge_model(model_pack)
    judge = LLMJudge(model=judge_model) if judge_model else LLMJudge()

    try:
        scored_evaluation = score_workflow_result(
            result,
            dataset_meta=dataset_meta,
            dataset_sample=dataset_sample,
            rubric=(evaluation.rubric_id or evaluation.rubric),
            workflow_definition=workflow_def,
            enforce_hard_gates=evaluation.enforce_hard_gates,
            judge=judge,
        )
    except JudgeRequiredError as exc:
        # The judge-required policy fails the *evaluation*, never the
        # run record: a completed workflow must not vanish from run
        # history because a post-hoc scoring policy was unmet.
        evaluation_error = str(exc)
        logger.error("Evaluation failed for run_id=%s: %s", run_id, exc)
        # evaluation_start already went out; without a terminal event
        # the live UI (useWorkflowStream) stays stuck in "evaluating".
        await websocket.manager.broadcast(
            run_id,
            {
                "type": "error",
                "run_id": run_id,
                "error": f"Evaluation failed: {exc}",
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )
    if scored_evaluation is not None:
        await websocket.manager.broadcast(
            run_id,
            {
                "type": "evaluation_complete",
                "run_id": run_id,
                **{
                    k: scored_evaluation[k]
                    for k in (
                        "rubric",
                        "rubric_id",
                        "rubric_version",
                        "weighted_score",
                        "overall_score",
                        "grade",
                        "passed",
                        "pass_threshold",
                        "criteria",
                        "hard_gates",
                        "hard_gate_failures",
                        "step_scores",
                        "judge_skipped",
                        "judge_skip_reason",
                        "judge_skip_code",
                        "expected_text_present",
                    )
                },
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )
    return scored_evaluation, evaluation_error


def _build_run_log_extra(
    result: WorkflowResult,
    *,
    evaluation: Any,
    scored_evaluation: dict[str, Any] | None,
    evaluation_error: str | None,
    degraded: list[dict[str, str]],
    model_override: str | None,
    model_pack: ModelPack | None,
    model_pack_source: str,
) -> dict[str, Any]:
    """Assemble the ``extra`` payload persisted with the run log."""
    log_extra: dict[str, Any] = {
        "evaluation_requested": bool(evaluation and evaluation.enabled),
        "evaluation": scored_evaluation,
        "routing": {
            "source": model_pack_source,
            "requested_model_override": model_override,
            "pack": (
                model_pack.model_dump(mode="json") if model_pack is not None else None
            ),
            "resolved_steps": [
                {
                    "step": step.step_name,
                    "tier": step.tier,
                    "model": step.model_used,
                    "provider": (
                        step.model_used.split(":", 1)[0]
                        if step.model_used and ":" in step.model_used
                        else None
                    ),
                }
                for step in result.steps
            ],
        },
    }
    if degraded:
        log_extra["degraded_steps"] = degraded
    if evaluation_error is not None:
        log_extra["evaluation_error"] = evaluation_error
    return log_extra


async def _broadcast_run_cancelled(run_id: str) -> None:
    """End the stream of a run that was stopped before its first step.

    No partial result exists, but the live page and SSE clients still need a
    terminal event.
    """
    await websocket.manager.broadcast(
        run_id,
        {
            "type": "workflow_end",
            "run_id": run_id,
            "status": StepStatus.CANCELLED.value,
            "outputs": {},
            "elapsed_seconds": 0.0,
            "errors": [],
            "evaluation_enabled": False,
            "timestamp": datetime.now(UTC).isoformat(),
        },
    )


async def _run_and_evaluate(
    workflow_name: str,
    run_id: str,
    workflow_inputs: dict[str, Any],
    workflow_def: Any,
    evaluation: Any,
    dataset_sample: dict[str, Any] | None,
    dataset_meta: dict[str, Any] | None,
    adapter_name: str = "langchain",
    tenant_id: str = DEFAULT_TENANT_ID,
    model_override: str | None = None,
    model_pack: ModelPack | None = None,
    model_pack_source: str = "default",
) -> None:
    """Background task: execute workflow, optionally evaluate, broadcast
    events, and log.

    Orchestrates the full run lifecycle:
    1. Broadcast ``workflow_start`` event.
    2. Execute via :func:`_stream_and_run` (with WebSocket step events).
    3. Broadcast ``workflow_end`` event.
    4. If evaluation is enabled, score the result and broadcast
       ``evaluation_complete``.
    5. Persist the run log.

    Args:
        workflow_name: Name of the workflow to execute.
        run_id: Unique run identifier.
        workflow_inputs: Input variables for the workflow.
        workflow_def: Loaded workflow definition.
        evaluation: Evaluation settings from the request (or None).
        dataset_sample: Dataset sample dict for scoring (or None).
        dataset_meta: Dataset metadata dict for scoring (or None).
        adapter_name: Execution adapter to use (default ``"langchain"``).
        model_override: Optional full prefixed model id applied to every
            step for this run (langchain adapter only).
        model_pack: Model pack resolved for this run (or None for default
            routing).  An active pack scopes tier routing via a ContextVar
            and forces a compiled-graph cache bypass for the run; it also
            supplies the evaluation judge model when no dedicated judge
            env var is set.
        model_pack_source: Provenance of the pack choice (``"run"``,
            ``"workflow"``, ``"global"``, or ``"default"``); recorded in
            the run log.
    """
    try:
        logger.info("Starting background execution for run_id=%s", run_id)
        result, degraded = await _execute_run(
            workflow_name,
            run_id,
            workflow_inputs,
            evaluation,
            adapter_name,
            tenant_id,
            model_override,
            model_pack,
        )
        if result.overall_status == StepStatus.CANCELLED:
            scored_evaluation, evaluation_error = None, None
        else:
            try:
                scored_evaluation, evaluation_error = await _evaluate_and_score(
                    result,
                    run_id,
                    workflow_def,
                    evaluation,
                    dataset_sample,
                    dataset_meta,
                    model_pack,
                )
            except asyncio.CancelledError:
                # The workflow itself finished, so its record is still saved.
                scored_evaluation = None
                evaluation_error = "Evaluation stopped before it finished"
                await websocket.manager.broadcast(
                    run_id,
                    {
                        "type": "error",
                        "run_id": run_id,
                        "error": evaluation_error,
                        "timestamp": datetime.now(UTC).isoformat(),
                    },
                )
        log_extra = _build_run_log_extra(
            result,
            evaluation=evaluation,
            scored_evaluation=scored_evaluation,
            evaluation_error=evaluation_error,
            degraded=degraded,
            model_override=model_override,
            model_pack=model_pack,
            model_pack_source=model_pack_source,
        )
        run_logger.for_tenant(tenant_id).log(
            result,
            dataset_meta=dataset_meta,
            workflow_inputs=workflow_inputs,
            extra=log_extra,
        )
        logger.info("Completed background execution for run_id=%s", run_id)
    except asyncio.CancelledError:
        await _broadcast_run_cancelled(run_id)
        raise
    except Exception as e:
        logger.error(
            "Error in background execution for run_id=%s: %s",
            run_id,
            e,
            exc_info=True,
        )
        await websocket.manager.broadcast(
            run_id,
            {
                "type": "error",
                "run_id": run_id,
                "error": str(e),
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )


# Runs with a resume in progress. A resume writes to its parent's checkpoint
# thread, so two at once would overwrite each other's state.
_active_resumes: set[str] = set()


def claim_resume(parent_run_id: str) -> bool:
    """Reserve *parent_run_id* for one resume; False when one is in progress."""
    if parent_run_id in _active_resumes:
        return False
    _active_resumes.add(parent_run_id)
    return True


def release_resume(parent_run_id: str) -> None:
    """Let *parent_run_id* be resumed again."""
    _active_resumes.discard(parent_run_id)


async def _run_native_resume_stream(
    adapter_name: str,
    workflow_name: str,
    run_id: str,
    parent_run_id: str,
    workflow_inputs: dict[str, Any],
) -> WorkflowResult:
    """Resume a workflow via a non-LangChain adapter, broadcasting updates."""
    from ..adapters.registry import get_registry
    from ..adapters.workflows import load_workflow
    from ..engine.context import ExecutionContext

    scoring_listener = build_step_scoring_listener()

    async def _broadcast_and_score_update(event: dict[str, Any]) -> None:
        if scoring_listener is not None:
            await scoring_listener.handle_update(event)
        if event.get("type") == "workflow_end":
            return
        await websocket.manager.broadcast(run_id, event)

    registry = get_registry()
    registry.validate_selected(adapter_name)
    engine = registry.get_adapter(adapter_name)
    definition = load_workflow(adapter_name, workflow_name)
    ctx = ExecutionContext(workflow_id=run_id)
    ctx.run_id = run_id
    result: WorkflowResult = await engine.resume(
        definition,
        thread_id=parent_run_id,
        ctx=ctx,
        on_update=_broadcast_and_score_update,
        workflow_inputs=dict(workflow_inputs),
    )
    result.workflow_id = run_id
    result.metadata["parent_run_id"] = parent_run_id
    if scoring_listener is not None:
        result.metadata["step_scores"] = scoring_listener.get_summary()
    return result


async def _stream_and_resume(
    workflow_name: str,
    run_id: str,
    parent_run_id: str,
    workflow_inputs: dict[str, Any],
    *,
    adapter_name: str = "langchain",
    tenant_id: str = DEFAULT_TENANT_ID,
    model_override: str | None = None,
    use_cache: bool = True,
    resumed_from_step: str | None = None,
) -> WorkflowResult:
    """Stream resumed execution events from a checkpoint, then build a WorkflowResult."""
    if adapter_name != "langchain":
        return await _run_native_resume_stream(
            adapter_name,
            workflow_name,
            run_id,
            parent_run_id,
            workflow_inputs,
        )

    scoring_listener = build_step_scoring_listener()
    started_perf = time.perf_counter()
    step_start_times: dict[str, float] = {}
    last_status_by_step: dict[str, str] = {}
    aggregated_state: dict[str, Any] = {
        "context": {},
        "steps": {},
        "outputs": {},
        "errors": [],
    }

    runner = _get_lc_runner()
    resume_point = await asyncio.to_thread(
        runner.get_resume_point,
        workflow_name,
        thread_id=parent_run_id,
        failed_step=resumed_from_step,
    )
    if resume_point is None:
        raise RuntimeError(f"No checkpoint is available for run {parent_run_id!r}")
    for key in ("context", "steps", "outputs"):
        value = resume_point["values"].get(key)
        if isinstance(value, Mapping):
            aggregated_state[key] = dict(value)

    cancelled = False
    planned_step_names: list[str] = []
    step_observers: dict[str, list[str] | None] | None = None
    try:
        workflow_cfg = await asyncio.to_thread(load_workflow_config, workflow_name)
        planned_step_names = [s.name for s in workflow_cfg.steps]
        step_observers = {s.name: s.observers for s in workflow_cfg.steps}
    except (OSError, ValueError, yaml.YAMLError) as exc:
        logger.debug("Observer config unavailable for %s: %s", workflow_name, exc)
    except Exception:
        logger.exception("Unexpected observer config error for %s", workflow_name)

    try:
        async for node_update in runner.astream_resume(
            workflow_name,
            thread_id=parent_run_id,
            checkpoint_id=resume_point["checkpoint_id"],
            model_override=model_override,
            use_cache=use_cache,
        ):
            if not isinstance(node_update, Mapping):
                continue

            _merge_stream_state(aggregated_state, node_update)
            now = datetime.now(UTC).isoformat()
            await _broadcast_node_steps(
                node_update,
                aggregated_state=aggregated_state,
                run_id=run_id,
                tenant_id=tenant_id,
                now=now,
                step_start_times=step_start_times,
                last_status_by_step=last_status_by_step,
                scoring_listener=scoring_listener,
                step_observers=step_observers,
            )
    except asyncio.CancelledError:
        cancelled = True
        logger.info("Resumed workflow stream cancelled for run_id=%s", run_id)
        cancelled_update = _cancelled_steps_update(
            planned_step_names, aggregated_state["steps"], last_status_by_step
        )
        _merge_stream_state(aggregated_state, cancelled_update)
        try:
            await _broadcast_node_steps(
                cancelled_update,
                aggregated_state=aggregated_state,
                run_id=run_id,
                tenant_id=tenant_id,
                now=datetime.now(UTC).isoformat(),
                step_start_times=step_start_times,
                last_status_by_step=last_status_by_step,
                scoring_listener=scoring_listener,
                step_observers=step_observers,
            )
        except Exception:
            logger.warning(
                "Could not report cancelled steps for resumed run_id=%s",
                run_id,
                exc_info=True,
            )
    except Exception as stream_err:
        logger.warning(
            "Resumed workflow stream failed for run_id=%s (parent=%s): %s",
            run_id,
            parent_run_id,
            stream_err,
            exc_info=True,
        )
        aggregated_state["errors"].append(str(stream_err) or type(stream_err).__name__)
        cfg = load_workflow_config(workflow_name)
        unfinished = _unfinished_steps_update(
            [step.name for step in cfg.steps], aggregated_state["steps"], stream_err
        )
        _merge_stream_state(aggregated_state, unfinished)
        try:
            await _broadcast_node_steps(
                unfinished,
                aggregated_state=aggregated_state,
                run_id=run_id,
                tenant_id=tenant_id,
                now=datetime.now(UTC).isoformat(),
                step_start_times=step_start_times,
                last_status_by_step=last_status_by_step,
                scoring_listener=scoring_listener,
                step_observers=step_observers,
            )
        except Exception:
            logger.warning(
                "Could not report unfinished steps for resumed run_id=%s",
                run_id,
                exc_info=True,
            )

    result = _build_stream_result(
        aggregated_state,
        workflow_name=workflow_name,
        run_id=run_id,
        started_perf=started_perf,
        overall_status=StepStatus.CANCELLED if cancelled else StepStatus.SUCCESS,
    )
    if cancelled:
        result.metadata["cancelled"] = True
    result.metadata["parent_run_id"] = parent_run_id
    if scoring_listener is not None:
        result.metadata["step_scores"] = scoring_listener.get_summary()
    return result


async def _resume_and_log(
    workflow_name: str,
    run_id: str,
    parent_run_id: str,
    workflow_inputs: dict[str, Any],
    *,
    adapter_name: str = "langchain",
    tenant_id: str = DEFAULT_TENANT_ID,
    model_override: str | None = None,
    model_pack: ModelPack | None = None,
    model_pack_source: str = "default",
    resumed_from_step: str | None = None,
) -> None:
    """Background task: resume workflow from checkpoint, stream events, and log."""
    try:
        logger.info(
            "Starting background resume for run_id=%s (parent_run_id=%s, adapter=%s)",
            run_id,
            parent_run_id,
            adapter_name,
        )
        websocket.manager.bind_run_tenant(run_id, tenant_id)
        await websocket.manager.broadcast(
            run_id,
            {
                "type": "workflow_start",
                "run_id": run_id,
                "parent_run_id": parent_run_id,
                "workflow_name": workflow_name,
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )
        with (
            model_pack_routing(model_pack),
            approval_context(run_id=run_id, tenant_id=tenant_id),
        ):
            result = await _stream_and_resume(
                workflow_name,
                run_id,
                parent_run_id,
                workflow_inputs,
                adapter_name=adapter_name,
                tenant_id=tenant_id,
                model_override=model_override,
                use_cache=model_pack is None,
                resumed_from_step=resumed_from_step,
            )

        degraded = mark_degraded(result)
        status = "degraded" if degraded else result.overall_status.value
        workflow_errors = [
            step.error
            for step in result.steps
            if step.status == StepStatus.FAILED and step.error
        ]
        metadata_errors = result.metadata.get("errors")
        if isinstance(metadata_errors, list):
            workflow_errors.extend(str(err) for err in metadata_errors if err)
        workflow_errors.extend(
            f"Step '{d['step']}' produced placeholder output "
            f"({d['reason']}): {d['detail']}"
            for d in degraded
        )

        await websocket.manager.broadcast(
            run_id,
            {
                "type": "workflow_end",
                "run_id": run_id,
                "parent_run_id": parent_run_id,
                "status": status,
                "outputs": result.final_output,
                "elapsed_seconds": (
                    (result.total_duration_ms or 0.0) / 1000.0
                    if result.total_duration_ms is not None
                    else 0.0
                ),
                "errors": workflow_errors,
                **({"degraded_steps": degraded} if degraded else {}),
                "evaluation_enabled": False,
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )

        log_extra = _build_run_log_extra(
            result,
            evaluation=None,
            scored_evaluation=None,
            evaluation_error=None,
            degraded=degraded,
            model_override=model_override,
            model_pack=model_pack,
            model_pack_source=model_pack_source,
        )
        log_extra["parent_run_id"] = parent_run_id
        if resumed_from_step:
            log_extra["resumed_from_step"] = resumed_from_step
        run_logger.for_tenant(tenant_id).log(
            result,
            workflow_inputs=workflow_inputs,
            extra=log_extra,
        )
        logger.info(
            "Completed background resume for run_id=%s (parent_run_id=%s)",
            run_id,
            parent_run_id,
        )
    except asyncio.CancelledError:
        await _broadcast_run_cancelled(run_id)
        raise
    except Exception as e:
        logger.error(
            "Error in background resume for run_id=%s (parent_run_id=%s): %s",
            run_id,
            parent_run_id,
            e,
            exc_info=True,
        )
        await websocket.manager.broadcast(
            run_id,
            {
                "type": "error",
                "run_id": run_id,
                "error": str(e),
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )
