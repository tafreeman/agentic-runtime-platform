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
from collections import deque
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, is_dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import yaml

from ..contracts import StepResult, StepStatus, WorkflowResult
from ..core.tenant import DEFAULT_TENANT_ID
from ..engine.context import ExecutionContext, _fingerprint_files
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
from .io_pool import run_blocking_io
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
        await run_blocking_io(
            run_logger.for_tenant(tenant_id).log,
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
        await run_blocking_io(
            run_logger.for_tenant(tenant_id).log,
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


# ---------------------------------------------------------------------------
# Run-log state rehydration & arbitrary-step forking
# ---------------------------------------------------------------------------


@dataclass
class RehydratedForkState:
    """Reconstructed execution state ready to fork a workflow from *from_step*."""

    context: ExecutionContext
    langgraph_state: dict[str, Any]
    reused_steps: list[str]
    downstream_steps: list[str]
    rehydrated_from: str
    changed_files: list[str]
    changed_files_notice: str
    merged_inputs: dict[str, Any]


def detect_run_changed_files(
    run_log_path: Path | None,
    run_data: Mapping[str, Any],
) -> tuple[list[str], str]:
    """Return ``(changed_files, notice)`` for tracked files recorded on a run.

    Delegates to :meth:`ExecutionContext.detect_changed_files` and
    :meth:`ExecutionContext.build_changed_files_notice` (ADR-026). Supports
    fingerprints stored either at the top level of the run JSON file
    (``file_fingerprints``) or nested under ``extra.file_fingerprints``.
    """
    changed: list[str] = []
    if (
        run_log_path is not None
        and run_log_path.exists()
        and isinstance(run_data.get("file_fingerprints"), Mapping)
        and run_data.get("file_fingerprints")
    ):
        try:
            changed = ExecutionContext.detect_changed_files(run_log_path)
        except (OSError, ValueError):
            logger.debug(
                "Could not inspect top-level file_fingerprints for %s",
                run_log_path,
                exc_info=True,
            )
    else:
        extra = run_data.get("extra")
        recorded = (
            extra.get("file_fingerprints") if isinstance(extra, Mapping) else None
        )
        if isinstance(recorded, Mapping) and recorded:
            current = _fingerprint_files([str(p) for p in recorded])
            changed = sorted(
                str(path)
                for path, old_digest in recorded.items()
                if current.get(str(path)) != old_digest
            )

    notice = ExecutionContext.build_changed_files_notice(changed)
    return changed, notice


def compute_fork_step_partition(
    run_steps: list[dict[str, Any]],
    workflow_cfg: Any,
    from_step: str,
    *,
    succeeded_names: set[str] | frozenset[str] | None = None,
    ordered_names: list[str] | None = None,
    dependents: Mapping[str, list[str]] | None = None,
) -> tuple[list[str], list[str]]:
    """Partition workflow steps into ``(reused_steps, downstream_steps)`` for a fork.

    *downstream_steps* contains *from_step*, all steps that transitively depend
    on *from_step*, and any step that did not succeed in the parent run.
    *reused_steps* contains all remaining steps that succeeded in the parent run.
    """
    if succeeded_names is None:
        succeeded_names = {
            str(s.get("step_name"))
            for s in run_steps
            if isinstance(s, Mapping)
            and s.get("status") == StepStatus.SUCCESS.value
            and s.get("step_name")
        }

    if ordered_names is None or dependents is None:
        cfg_steps = (
            list(workflow_cfg.steps)
            if workflow_cfg is not None and getattr(workflow_cfg, "steps", None)
            else []
        )
        if cfg_steps:
            if ordered_names is None:
                ordered_names = [
                    str(getattr(step, "name", ""))
                    for step in cfg_steps
                    if getattr(step, "name", None)
                ]
            if dependents is None:
                built_dependents: dict[str, list[str]] = {
                    name: [] for name in ordered_names
                }
                for step in cfg_steps:
                    name = str(getattr(step, "name", ""))
                    for dep in getattr(step, "depends_on", None) or []:
                        built_dependents.setdefault(str(dep), []).append(name)
                dependents = built_dependents

    if ordered_names and dependents is not None:
        downstream_set: set[str] = {from_step}
        queue: deque[str] = deque([from_step])
        while queue:
            current = queue.popleft()
            for child in dependents.get(current, []):
                if child not in downstream_set:
                    downstream_set.add(child)
                    queue.append(child)

        reused: list[str] = []
        downstream: list[str] = []
        for name in ordered_names:
            if name not in downstream_set and name in succeeded_names:
                reused.append(name)
            else:
                downstream.append(name)
        return reused, downstream

    # Fallback when workflow YAML is unavailable: sequential order from run log.
    reused = []
    downstream = []
    seen_target = False
    for step in run_steps:
        if not isinstance(step, Mapping):
            continue
        name = str(step.get("step_name") or "")
        if not name:
            continue
        if name == from_step:
            seen_target = True
        if not seen_target and name in succeeded_names:
            reused.append(name)
        else:
            downstream.append(name)
    return reused, downstream


def build_pruned_workflow_config(
    workflow_cfg: Any,
    reused_steps: set[str],
) -> Any:
    """Return a copy of *workflow_cfg* with *reused_steps* pruned out.

    Remaining steps have any dependency in *reused_steps* removed from their
    ``depends_on`` list so LangGraph wires ``START`` directly to the fork point
    (and any other ready uncompleted branches) without re-running completed
    upstream steps.
    """
    if workflow_cfg is None or not reused_steps:
        return workflow_cfg

    cfg_steps = list(getattr(workflow_cfg, "steps", []) or [])
    pruned_steps: list[Any] = []
    for step in cfg_steps:
        name = str(getattr(step, "name", ""))
        if name in reused_steps:
            continue
        raw_deps = list(getattr(step, "depends_on", None) or [])
        filtered_deps = [d for d in raw_deps if d not in reused_steps]
        if is_dataclass(step) and not isinstance(step, type):
            pruned_steps.append(replace(step, depends_on=filtered_deps))
        else:
            attrs = dict(vars(step))
            attrs["depends_on"] = filtered_deps
            pruned_steps.append(SimpleNamespace(**attrs))

    if is_dataclass(workflow_cfg) and not isinstance(workflow_cfg, type):
        return replace(workflow_cfg, steps=pruned_steps)
    attrs = dict(vars(workflow_cfg))
    attrs["steps"] = pruned_steps
    return SimpleNamespace(**attrs)


def rehydrate_fork_state(
    run_data: Mapping[str, Any],
    *,
    workflow_cfg: Any,
    from_step: str,
    fork_run_id: str,
    run_log_path: Path | None = None,
    live_checkpoint_values: Mapping[str, Any] | None = None,
    rehydrated_from: str = "run_log",
    input_overrides: Mapping[str, Any] | None = None,
    step_partition: tuple[list[str], list[str]] | None = None,
    changed_files_result: tuple[list[str], str] | None = None,
) -> RehydratedForkState:
    """Reconstruct ``ExecutionContext`` and LangGraph initial state for a fork.

    Reuses completed upstream steps from *live_checkpoint_values* (when
    supplied) or the persisted *run_data* JSON record, branches via
    :meth:`ExecutionContext.fork_session` so baseline state is never mutated,
    and attaches ADR-026 lineage and changed-file notices.
    """
    parent_run_id = str(run_data.get("run_id") or "")
    workflow_name = str(run_data.get("workflow_name") or "")
    raw_steps = run_data.get("steps")
    run_steps: list[dict[str, Any]] = (
        [dict(s) for s in raw_steps if isinstance(s, Mapping)]
        if isinstance(raw_steps, list)
        else []
    )
    step_by_name: dict[str, dict[str, Any]] = {
        str(s.get("step_name")): s for s in run_steps if s.get("step_name")
    }
    cfg_step_by_name: dict[str, Any] = {
        str(getattr(s, "name", "")): s
        for s in (getattr(workflow_cfg, "steps", None) or [])
        if getattr(s, "name", None)
    }

    if step_partition is not None:
        reused_steps, downstream_steps = (
            list(step_partition[0]),
            list(step_partition[1]),
        )
    else:
        reused_steps, downstream_steps = compute_fork_step_partition(
            run_steps, workflow_cfg, from_step
        )
    reused_set = set(reused_steps)

    captured_inputs = (
        dict(run_data["inputs"]) if isinstance(run_data.get("inputs"), Mapping) else {}
    )
    overrides = dict(input_overrides or {})
    merged_inputs = {**captured_inputs, **overrides}

    # 1. Build baseline ExecutionContext representing the parent run state.
    baseline_ctx = ExecutionContext(
        workflow_id=workflow_name or parent_run_id,
        run_id=parent_run_id or fork_run_id,
    )
    baseline_ctx.set_sync("inputs", dict(captured_inputs))
    for key, value in captured_inputs.items():
        try:
            baseline_ctx.set_sync(str(key), value)
        except (TypeError, ValueError):
            pass

    # 2. Populate reused upstream step outputs into baseline context and
    #    LangGraph state.
    lg_context: dict[str, Any] = {}
    lg_steps: dict[str, dict[str, Any]] = {}
    lg_outputs: dict[str, Any] = {}

    if isinstance(live_checkpoint_values, Mapping):
        raw_ctx = live_checkpoint_values.get("context")
        if isinstance(raw_ctx, Mapping):
            lg_context.update(dict(raw_ctx))
        raw_out = live_checkpoint_values.get("outputs")
        if isinstance(raw_out, Mapping):
            lg_outputs.update(dict(raw_out))

    live_steps_map = (
        live_checkpoint_values.get("steps")
        if isinstance(live_checkpoint_values, Mapping)
        and isinstance(live_checkpoint_values.get("steps"), Mapping)
        else {}
    )

    map_outputs_fn: Any = None
    if _LANGCHAIN_AVAILABLE:
        try:
            from ..langchain.graph_io import map_step_outputs_to_context

            map_outputs_fn = map_step_outputs_to_context
        except ImportError:
            map_outputs_fn = None

    for step_name in reused_steps:
        baseline_ctx.completed_steps.append(step_name)
        live_entry = (
            live_steps_map.get(step_name)
            if isinstance(live_steps_map, Mapping)
            else None
        )
        log_entry = step_by_name.get(step_name, {})

        if isinstance(live_entry, Mapping):
            step_outputs = as_dict(
                live_entry.get("outputs") or live_entry.get("output")
            )
            step_inputs = as_dict(live_entry.get("inputs") or live_entry.get("input"))
            step_meta = dict(live_entry.get("metadata") or {})
        else:
            step_outputs = as_dict(log_entry.get("output"))
            step_inputs = as_dict(log_entry.get("input"))
            step_meta = dict(log_entry.get("metadata") or {})

        step_meta["reused_from_run"] = parent_run_id
        step_meta["rehydrated_from"] = rehydrated_from

        for out_key, out_val in step_outputs.items():
            try:
                baseline_ctx.set_sync(str(out_key), out_val)
            except (TypeError, ValueError):
                pass
            lg_context[str(out_key)] = out_val

        step_cfg = cfg_step_by_name.get(step_name)
        if step_cfg is not None and map_outputs_fn is not None:
            try:
                lg_context = map_outputs_fn(step_cfg, step_outputs, lg_context)
            except Exception:
                logger.debug(
                    "Could not map outputs for reused step %s",
                    step_name,
                    exc_info=True,
                )

        lg_steps[step_name] = {
            "status": StepStatus.SUCCESS.value,
            "outputs": step_outputs,
            "inputs": step_inputs,
            "model_used": log_entry.get("model_used"),
            "tier": log_entry.get("tier"),
            "duration_ms": log_entry.get("duration_ms"),
            "metadata": step_meta,
        }

    # Preserve any reused steps in baseline_ctx's steps view.
    baseline_ctx.set_sync(
        "steps",
        {
            name: {
                "status": entry["status"],
                "outputs": entry["outputs"],
            }
            for name, entry in lg_steps.items()
        },
    )

    # 3. Branch via ExecutionContext.fork_session (ADR-026).
    fork_ctx = baseline_ctx.fork_session(f"fork:{from_step}")
    fork_ctx.run_id = fork_run_id
    fork_ctx.completed_steps = list(reused_steps)
    fork_ctx.metadata.update(
        {
            "forked_from_run": parent_run_id,
            "forked_from_step": from_step,
            "rehydrated_from": rehydrated_from,
        }
    )

    # Apply overrides locally on the forked child context (never mutates parent).
    fork_ctx.set_sync("inputs", dict(merged_inputs))
    for key, value in overrides.items():
        try:
            fork_ctx.set_sync(str(key), value)
        except (TypeError, ValueError):
            pass

    # 4. Assemble LangGraph WorkflowState seeded with rehydrated upstream data.
    lg_context["inputs"] = dict(merged_inputs)
    lg_context["workflow_run_id"] = fork_run_id
    lg_context["forked_from_run"] = parent_run_id
    lg_context["forked_from_step"] = from_step
    lg_context["rehydrated_from"] = rehydrated_from
    for key, value in merged_inputs.items():
        lg_context[str(key)] = value
    if overrides:
        lg_context["__step_input_overrides__"] = {from_step: dict(overrides)}

    # Keep only reused steps in the initial LangGraph state (downstream steps
    # will execute fresh and populate their own entries).
    lg_steps = {k: v for k, v in lg_steps.items() if k in reused_set}

    langgraph_state: dict[str, Any] = {
        "messages": [],
        "context": lg_context,
        "inputs": dict(merged_inputs),
        "outputs": lg_outputs,
        "steps": lg_steps,
        "current_step": "",
        "errors": [],
    }

    if changed_files_result is not None:
        changed_files, changed_files_notice = (
            list(changed_files_result[0]),
            changed_files_result[1],
        )
    else:
        changed_files, changed_files_notice = detect_run_changed_files(
            run_log_path, run_data
        )

    return RehydratedForkState(
        context=fork_ctx,
        langgraph_state=langgraph_state,
        reused_steps=reused_steps,
        downstream_steps=downstream_steps,
        rehydrated_from=rehydrated_from,
        changed_files=changed_files,
        changed_files_notice=changed_files_notice,
        merged_inputs=merged_inputs,
    )


async def _run_native_fork_stream(
    adapter_name: str,
    workflow_name: str,
    run_id: str,
    parent_run_id: str,
    rehydrated: RehydratedForkState,
) -> WorkflowResult:
    """Execute a forked workflow via a non-LangChain adapter on a new thread."""
    from ..adapters.registry import get_registry
    from ..adapters.workflows import load_workflow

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
    result: WorkflowResult = await engine.execute(
        definition,
        ctx=rehydrated.context,
        thread_id=run_id,
        on_update=_broadcast_and_score_update,
        workflow_inputs=dict(rehydrated.merged_inputs),
    )
    result.workflow_id = run_id
    result.metadata["parent_run_id"] = parent_run_id
    result.metadata["forked_from_run"] = parent_run_id
    result.metadata["forked_from_step"] = rehydrated.context.metadata.get(
        "forked_from_step"
    )
    result.metadata["rehydrated_from"] = rehydrated.rehydrated_from
    if scoring_listener is not None:
        result.metadata["step_scores"] = scoring_listener.get_summary()
    return result


async def _stream_and_fork(
    workflow_name: str,
    run_id: str,
    parent_run_id: str,
    rehydrated: RehydratedForkState,
    *,
    workflow_cfg: Any = None,
    adapter_name: str = "langchain",
    tenant_id: str = DEFAULT_TENANT_ID,
    model_override: str | None = None,
) -> WorkflowResult:
    """Stream forked execution events on a fresh thread, then build a WorkflowResult."""
    if adapter_name != "langchain":
        return await _run_native_fork_stream(
            adapter_name,
            workflow_name,
            run_id,
            parent_run_id,
            rehydrated,
        )

    scoring_listener = build_step_scoring_listener()
    started_perf = time.perf_counter()
    step_start_times: dict[str, float] = {}
    last_status_by_step: dict[str, str] = {}
    aggregated_state: dict[str, Any] = {
        "context": dict(rehydrated.langgraph_state.get("context") or {}),
        "steps": dict(rehydrated.langgraph_state.get("steps") or {}),
        "outputs": dict(rehydrated.langgraph_state.get("outputs") or {}),
        "errors": [],
    }

    if workflow_cfg is None:
        try:
            workflow_cfg = await asyncio.to_thread(load_workflow_config, workflow_name)
        except (OSError, ValueError, yaml.YAMLError) as exc:
            logger.debug("Workflow config unavailable for %s: %s", workflow_name, exc)

    planned_step_names: list[str] = []
    step_observers: dict[str, list[str] | None] | None = None
    if workflow_cfg is not None and getattr(workflow_cfg, "steps", None):
        planned_step_names = [s.name for s in workflow_cfg.steps]
        step_observers = {
            s.name: getattr(s, "observers", None) for s in workflow_cfg.steps
        }

    pruned_cfg = (
        build_pruned_workflow_config(workflow_cfg, set(rehydrated.reused_steps))
        if workflow_cfg is not None
        else workflow_name
    )

    cancelled = False
    runner = _get_lc_runner()
    try:
        async for node_update in runner.astream_fork(
            pruned_cfg,
            initial_state_override=rehydrated.langgraph_state,
            thread_id=run_id,
            model_override=model_override,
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
        logger.info("Forked workflow stream cancelled for run_id=%s", run_id)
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
                "Could not report cancelled steps for forked run_id=%s",
                run_id,
                exc_info=True,
            )
    except Exception as stream_err:
        logger.warning(
            "Forked workflow stream failed for run_id=%s (parent=%s): %s",
            run_id,
            parent_run_id,
            stream_err,
            exc_info=True,
        )
        aggregated_state["errors"].append(str(stream_err) or type(stream_err).__name__)
        step_names = planned_step_names
        if not step_names:
            try:
                cfg = load_workflow_config(workflow_name)
                step_names = [step.name for step in cfg.steps]
            except Exception:
                step_names = []
        unfinished = _unfinished_steps_update(
            step_names, aggregated_state["steps"], stream_err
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
                "Could not report unfinished steps for forked run_id=%s",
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
    result.metadata["forked_from_run"] = parent_run_id
    result.metadata["forked_from_step"] = rehydrated.context.metadata.get(
        "forked_from_step"
    )
    result.metadata["rehydrated_from"] = rehydrated.rehydrated_from
    if scoring_listener is not None:
        result.metadata["step_scores"] = scoring_listener.get_summary()
    return result


async def _fork_and_log(
    workflow_name: str,
    run_id: str,
    parent_run_id: str,
    from_step: str,
    rehydrated: RehydratedForkState,
    *,
    workflow_cfg: Any = None,
    adapter_name: str = "langchain",
    tenant_id: str = DEFAULT_TENANT_ID,
    model_override: str | None = None,
    model_pack: ModelPack | None = None,
    model_pack_source: str = "default",
) -> None:
    """Background task: fork workflow from rehydrated state, stream events, and log."""
    try:
        logger.info(
            "Starting background fork for run_id=%s "
            "(forked_from_run=%s, forked_from_step=%s, rehydrated_from=%s)",
            run_id,
            parent_run_id,
            from_step,
            rehydrated.rehydrated_from,
        )
        websocket.manager.bind_run_tenant(run_id, tenant_id)
        await websocket.manager.broadcast(
            run_id,
            {
                "type": "workflow_start",
                "run_id": run_id,
                "parent_run_id": parent_run_id,
                "forked_from_run": parent_run_id,
                "forked_from_step": from_step,
                "rehydrated_from": rehydrated.rehydrated_from,
                "workflow_name": workflow_name,
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )
        with (
            model_pack_routing(model_pack),
            approval_context(run_id=run_id, tenant_id=tenant_id),
        ):
            result = await _stream_and_fork(
                workflow_name,
                run_id,
                parent_run_id,
                rehydrated,
                workflow_cfg=workflow_cfg,
                adapter_name=adapter_name,
                tenant_id=tenant_id,
                model_override=model_override,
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
                "forked_from_run": parent_run_id,
                "forked_from_step": from_step,
                "rehydrated_from": rehydrated.rehydrated_from,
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
        log_extra["forked_from_run"] = parent_run_id
        log_extra["forked_from_step"] = from_step
        log_extra["rehydrated_from"] = rehydrated.rehydrated_from
        if rehydrated.changed_files:
            log_extra["changed_files"] = list(rehydrated.changed_files)
            log_extra["changed_files_notice"] = rehydrated.changed_files_notice
        await run_blocking_io(
            run_logger.for_tenant(tenant_id).log,
            result,
            workflow_inputs=rehydrated.merged_inputs,
            extra=log_extra,
        )
        logger.info(
            "Completed background fork for run_id=%s (forked_from_run=%s)",
            run_id,
            parent_run_id,
        )
    except asyncio.CancelledError:
        await _broadcast_run_cancelled(run_id)
        raise
    except Exception as e:
        logger.error(
            "Error in background fork for run_id=%s (forked_from_run=%s): %s",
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


def _extract_step_test_result(
    step_name: str,
    step_data: Mapping[str, Any],
    *,
    duration_ms: float,
) -> dict[str, Any]:
    """Build a ``StepTestResultModel``-compatible dict from streamed step state."""
    from .models import StepTestResultModel
    from .result_normalization import extract_tokens

    raw_status = str(step_data.get("status", "failed")).strip().lower()
    status_enum = coerce_step_status(raw_status)
    outputs_raw = step_data.get("outputs")
    outputs = dict(outputs_raw) if isinstance(outputs_raw, Mapping) else {}
    inputs_raw = step_data.get("inputs")
    resolved_inputs = dict(inputs_raw) if isinstance(inputs_raw, Mapping) else {}
    metadata_raw = step_data.get("metadata")
    metadata: dict[str, Any] = (
        dict(metadata_raw) if isinstance(metadata_raw, Mapping) else {}
    )
    model_used = metadata.get("model")
    if not isinstance(model_used, str):
        model_used = None
    tokens_used = extract_tokens(metadata)
    if tokens_used is not None and "tokens_used" not in metadata:
        metadata["tokens_used"] = tokens_used

    raw_diagnostics = metadata.get("contract_diagnostics")
    contract_diagnostics = (
        list(raw_diagnostics) if isinstance(raw_diagnostics, list) else []
    )
    raw_response = step_data.get("raw_response")
    if not isinstance(raw_response, str):
        candidate = outputs.get("raw_response")
        raw_response = candidate if isinstance(candidate, str) else None

    error_val = step_data.get("error")
    error_text = str(error_val) if error_val else None

    result_model = StepTestResultModel(
        step_name=step_name,
        status=status_enum,
        outputs=outputs,
        resolved_inputs=resolved_inputs,
        raw_response=raw_response,
        model_used=model_used,
        metadata=metadata,
        contract_diagnostics=contract_diagnostics,
        duration_ms=max(0.0, float(duration_ms)),
        error=error_text,
    )
    return dict(result_model.model_dump(mode="json"))


async def _run_single_step_replay(
    workflow_def: Any,
    step_name: str,
    run_id: str,
    workflow_inputs: dict[str, Any],
    seeded_steps: dict[str, dict[str, Any]],
    *,
    evaluate_when: bool = True,
    source_run_id: str | None = None,
    tenant_id: str = DEFAULT_TENANT_ID,
    model_override: str | None = None,
    model_pack: ModelPack | None = None,
) -> None:
    """Background task: execute one workflow step in isolation and stream events.

    Compiles a one-node LangGraph ``StateGraph`` via ``WorkflowRunner.astream_step``,
    broadcasts ``workflow_start``, ``step_start``, ``step_end`` (with structured
    ``contract_diagnostics``, ``resolved_inputs``, ``raw_response``, and
    ``metadata``), and ``workflow_end`` (with ``ephemeral: True`` and
    ``step_result``).  Logs an ephemeral run record tagged so
    ``GET /api/runs/summary`` ignores it.
    """
    started_perf = time.perf_counter()
    start_ts = datetime.now(UTC)
    workflow_name = str(getattr(workflow_def, "name", "workflow"))
    websocket.manager.bind_run_tenant(run_id, tenant_id)
    try:
        await websocket.manager.broadcast(
            run_id,
            {
                "type": "workflow_start",
                "run_id": run_id,
                "workflow_name": workflow_name,
                "timestamp": start_ts.isoformat(),
            },
        )
        await websocket.manager.broadcast(
            run_id,
            _step_start_event(
                {"inputs": workflow_inputs},
                run_id=run_id,
                step_name=step_name,
                tenant_id=tenant_id,
                now=datetime.now(UTC).isoformat(),
            ),
        )

        step_start_times: dict[str, float] = {step_name: time.time()}
        last_status_by_step: dict[str, str] = {step_name: "running"}
        aggregated_state: dict[str, Any] = {
            "context": {},
            "steps": {k: dict(v) for k, v in seeded_steps.items() if k != step_name},
            "outputs": {},
            "errors": [],
        }

        with (
            model_pack_routing(model_pack),
            approval_context(run_id=run_id, tenant_id=tenant_id),
        ):
            async for node_update in _get_lc_runner().astream_step(
                workflow_def,
                step_name,
                workflow_inputs=workflow_inputs,
                seeded_steps=seeded_steps,
                evaluate_when=evaluate_when,
                thread_id=run_id,
                model_override=model_override,
            ):
                if not isinstance(node_update, Mapping):
                    continue
                _merge_stream_state(aggregated_state, node_update)
                now = datetime.now(UTC).isoformat()
                target_step_update = node_update.get(step_name)
                filtered_update: Mapping[str, Any] = (
                    {step_name: target_step_update}
                    if isinstance(target_step_update, Mapping)
                    else node_update
                )
                # Only broadcast updates for the target step so pre-seeded
                # upstream step entries do not emit spurious events.
                step_payload = filtered_update.get(step_name)
                if isinstance(step_payload, Mapping):
                    steps_map = step_payload.get("steps")
                    if isinstance(steps_map, Mapping) and step_name in steps_map:
                        filtered_update = {
                            step_name: {
                                **step_payload,
                                "steps": {step_name: steps_map[step_name]},
                            }
                        }
                await _broadcast_node_steps(
                    filtered_update,
                    aggregated_state=aggregated_state,
                    run_id=run_id,
                    tenant_id=tenant_id,
                    now=now,
                    step_start_times=step_start_times,
                    last_status_by_step=last_status_by_step,
                    scoring_listener=None,
                    step_observers=None,
                )

        elapsed_ms = max(0.0, (time.perf_counter() - started_perf) * 1000.0)
        final_step_data = aggregated_state.get("steps", {}).get(step_name, {})
        if not isinstance(final_step_data, Mapping):
            final_step_data = {}

        step_result_dict = _extract_step_test_result(
            step_name,
            final_step_data,
            duration_ms=_step_duration_ms(
                final_step_data,
                step_name=step_name,
                step_start_times=step_start_times,
            )
            or elapsed_ms,
        )
        overall_status = coerce_step_status(step_result_dict["status"])
        errors = [step_result_dict["error"]] if step_result_dict.get("error") else []

        # Persist an ephemeral run record tagged so RunLogger.summary() excludes it.
        step_result_obj = StepResult(
            step_name=step_name,
            status=overall_status,
            input_data=step_result_dict["resolved_inputs"],
            output_data=step_result_dict["outputs"],
            error=step_result_dict["error"],
            model_used=step_result_dict["model_used"],
            metadata={
                **step_result_dict["metadata"],
                "ephemeral": True,
                "execution_kind": "step_test",
            },
            start_time=start_ts,
            end_time=datetime.now(UTC),
        )
        wf_result = WorkflowResult(
            workflow_id=run_id,
            workflow_name=workflow_name,
            steps=[step_result_obj],
            overall_status=overall_status,
            final_output=step_result_dict["outputs"],
            start_time=start_ts,
            end_time=datetime.now(UTC),
            metadata={
                "ephemeral": True,
                "execution_kind": "step_test",
                "target_step": step_name,
                "source_run_id": source_run_id,
                "evaluate_when": evaluate_when,
            },
        )
        run_logger.for_tenant(tenant_id).log(
            wf_result,
            workflow_inputs=workflow_inputs,
            extra={
                "ephemeral": True,
                "execution_kind": "step_test",
                "target_step": step_name,
                "source_run_id": source_run_id,
                "evaluate_when": evaluate_when,
            },
        )

        await websocket.manager.broadcast(
            run_id,
            {
                "type": "workflow_end",
                "run_id": run_id,
                "status": overall_status.value,
                "outputs": step_result_dict["outputs"],
                "elapsed_seconds": round(elapsed_ms / 1000.0, 4),
                "errors": errors,
                "step_result": step_result_dict,
                "ephemeral": True,
                "evaluation_enabled": False,
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )
    except asyncio.CancelledError:
        await _broadcast_run_cancelled(run_id)
        raise
    except Exception as exc:
        logger.error(
            "Error in single-step replay for run_id=%s step=%s: %s",
            run_id,
            step_name,
            exc,
            exc_info=True,
        )
        await websocket.manager.broadcast(
            run_id,
            {
                "type": "error",
                "run_id": run_id,
                "error": str(exc),
                "timestamp": datetime.now(UTC).isoformat(),
            },
        )
