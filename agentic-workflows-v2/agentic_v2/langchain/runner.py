"""Top-level workflow runner.

Provides the high-level ``WorkflowRunner`` class that:
1. Loads a YAML workflow config
2. Validates inputs
3. Compiles it into a LangGraph
4. Executes (invoke / stream)
5. Resolves outputs

Result construction helpers are implemented in :mod:`.result_builder` and
imported here.  The private aliases ``_steps_dict_to_list`` and
``_build_workflow_result`` are kept at module level so any existing internal
call sites continue to work without change.
"""

from __future__ import annotations

import dataclasses
import logging
import sys
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from contextlib import aclosing, contextmanager
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..contracts import WorkflowResult
from ..integrations.base import TraceAdapter
from ..integrations.tracing import NullTraceAdapter
from ..settings import get_settings
from ..utils.path_safety import ensure_within_base
from ..workflow_contract import validate_workflow_inputs
from .config import (
    WorkflowConfig,
    _parse_file,
    list_workflows,
    load_workflow_config,
)
from .expressions import resolve_expression
from .graph import compile_workflow
from .graph_wiring import is_loop_exit_node, make_step_node, wrap_with_skip_check
from .result_builder import (
    build_workflow_result,
    extract_metadata,
    steps_dict_to_list,
)
from .state import WorkflowState, initial_state

logger = logging.getLogger(__name__)

# Private aliases keep call-site names stable throughout this module.
_steps_dict_to_list = steps_dict_to_list
_build_workflow_result = build_workflow_result


class _ProgressCallbackError(Exception):
    """Distinguish observer failures from graph failures; never replay either."""

    def __init__(self, error: Exception) -> None:
        super().__init__(str(error))
        self.error = error


def _is_loop_exit_event(event: Any) -> bool:
    """Whether a stream update comes only from synthetic loop-exit nodes.

    Those nodes are wiring, not workflow steps, so callers never see
    them.
    """
    return (
        isinstance(event, Mapping)
        and bool(event)
        and all(isinstance(key, str) and is_loop_exit_node(key) for key in event)
    )


def _is_workflow_path(workflow: str | Path) -> bool:
    return (
        isinstance(workflow, Path)
        or "/" in workflow
        or "\\" in workflow
        or Path(workflow).suffix in {".yaml", ".yml"}
    )


def _task_progress_update(task: dict[str, Any], run_id: str) -> dict[str, Any]:
    """Translate a real LangGraph task lifecycle event into engine progress."""
    event = {
        "run_id": run_id,
        "step": task["name"],
        "task_id": task["id"],
        "timestamp": datetime.now(UTC).isoformat(),
    }
    if "input" in task:
        return {**event, "type": "step_start", "input": task["input"]}

    update = dict(task.get("result") or {})
    step = update.get("steps", {}).get(task["name"], {})
    error = task.get("error") or step.get("error")
    status = step.get("status", "success")
    if error or status in {"failed", "error"}:
        status = "failed"
    elif task.get("interrupts"):
        status = "interrupted"
    return {
        **event,
        "type": "step_error" if status == "failed" else "step_end",
        "status": status,
        "output": step.get("outputs", update),
        "error": str(error) if error else None,
    }


def _checkpoint_thread_id(
    checkpointer: Any,
    *,
    thread_id: str | None,
    run_id: str,
) -> str | None:
    """Resolve the checkpoint thread identifier for a workflow execution."""
    if thread_id:
        return thread_id
    if checkpointer is None:
        return None
    return run_id


def _apply_model_override(config: WorkflowConfig, override: str) -> WorkflowConfig:
    """Return a copy of *config* with every step's model override set.

    Pure helper: the input config and its steps are never mutated.  Each
    :class:`~.config.StepConfig` is copied via :func:`dataclasses.replace`
    with ``model_override`` set to *override*, and a new
    :class:`~.config.WorkflowConfig` referencing the copied steps is
    returned.

    Model candidates are frozen into the graph at compile time
    (``graph_wiring._build_llm_node``), so callers must compile the returned
    copy — bypassing the compiled-graph cache — for the override to take
    effect for a single run.
    """
    overridden_steps = [
        dataclasses.replace(step, model_override=override) for step in config.steps
    ]
    return dataclasses.replace(config, steps=overridden_steps)


def _default_checkpointer() -> Any:
    """Return the platform default checkpointer (MemorySaver in-memory).

    Uses ``MemorySaver`` so each runner instance gets a fresh in-memory
    checkpoint store.  Callers wanting a persistent file-backed store should
    construct ``AsyncSqliteSaver`` themselves and inject it via the
    ``checkpointer`` parameter.

    If the import fails (langgraph not installed), emits a warning and
    returns ``None`` — the runner will then compile graphs without
    checkpointing, which defeats the "persistence on by default" contract
    but lets the test harness still construct a runner without the
    [langchain] extra installed.
    """
    try:
        from langgraph.checkpoint.memory import MemorySaver

        return MemorySaver()
    except ImportError:
        logger.warning(
            "_default_checkpointer: langgraph.checkpoint.memory.MemorySaver "
            "not available; WorkflowRunner will run WITHOUT checkpointing. "
            "Install the [langchain] extra (langgraph>=1.2) to enable "
            "persistence, HITL interrupts, and time-travel debugging."
        )
        return None


def _checkpointer_from_url(url: str) -> Any:
    """Build an AsyncPostgresSaver from a connection URL.

    Attempts to import ``langgraph.checkpoint.postgres.aio.AsyncPostgresSaver``.
    Falls back to ``_default_checkpointer()`` (in-memory MemorySaver) when the
    ``[postgres]`` extra is not installed, logging a warning so operators know
    the URL was ignored.

    Note: ``AsyncPostgresSaver.setup()`` (which creates the checkpoint tables)
    is *not* called here — callers that need the schema to exist must call it
    explicitly before the first workflow run.
    """
    try:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        return AsyncPostgresSaver.from_conn_string(url)
    except ImportError:
        logger.warning(
            "_checkpointer_from_url: langgraph-checkpoint-postgres is not "
            "installed; ignoring AGENTIC_CHECKPOINTER_URL and falling back to "
            "in-memory MemorySaver. Install the [postgres] extra to enable "
            "persistent checkpointing: pip install 'agentic-workflows-v2[postgres]'."
        )
        return _default_checkpointer()


_CONTEXT_SYNC_WORKFLOW_RESERVED_KEYS = frozenset({"inputs", "workflow_run_id"})
_CONTEXT_SYNC_PROTECTED_KEYS = frozenset(
    {
        "workflow_id",
        "run_id",
        "services",
        "start_time",
        "metadata",
        "current_step",
        "completed_steps",
        "failed_steps",
        "checkpoint_dir",
    }
)
_CONTEXT_SYNC_DYNAMIC_KEY_ATTRS = (
    "RESERVED_KEYS",
    "_RESERVED_KEYS",
    "PROTECTED_KEYS",
    "_PROTECTED_KEYS",
    "PROTECTED_FIELDS",
    "_PROTECTED_FIELDS",
    "PROTECTED_VARIABLE_KEYS",
    "_PROTECTED_VARIABLE_KEYS",
    "RESERVED_VARIABLE_KEYS",
    "_RESERVED_VARIABLE_KEYS",
    "reserved_keys",
    "_reserved_keys",
    "protected_keys",
    "_protected_keys",
    "protected_fields",
    "_protected_fields",
)


def _declared_context_sync_skip_keys(ctx: Any) -> set[str]:
    """Return context keys that must never be written back to ``ctx``."""
    skip_keys = set(_CONTEXT_SYNC_WORKFLOW_RESERVED_KEYS)
    skip_keys.update(_CONTEXT_SYNC_PROTECTED_KEYS)

    module = sys.modules.get(type(ctx).__module__)
    owners = (ctx, type(ctx), module) if module is not None else (ctx, type(ctx))

    for owner in owners:
        for attr in _CONTEXT_SYNC_DYNAMIC_KEY_ATTRS:
            value = getattr(owner, attr, None)
            if isinstance(value, (dict, frozenset, list, set, tuple)):
                skip_keys.update(str(key) for key in value)

    return skip_keys


def _merge_execution_context_into_state(
    state: WorkflowState | dict[str, Any],
    ctx: Any,
    workflow_name: str,
    *,
    stream: bool = False,
) -> None:
    """Merge caller-supplied context variables into LangGraph state."""
    all_variables = getattr(ctx, "all_variables", None)
    if not callable(all_variables):
        return

    ctx_vars = all_variables()
    if not isinstance(ctx_vars, dict):
        logger.debug(
            "ExecutionContext all_variables() returned %s for workflow %r; "
            "skipping context merge.",
            type(ctx_vars).__name__,
            workflow_name,
        )
        return

    if not ctx_vars:
        return

    logger.debug(
        "Merging %d ExecutionContext variable(s) into LangGraph state "
        "for workflow %r%s",
        len(ctx_vars),
        workflow_name,
        " (astream)" if stream else "",
    )
    # Workflow-level keys (inputs, workflow_run_id) take precedence.
    merged = {**ctx_vars, **state["context"]}
    state["context"] = merged


def _set_execution_context_variable(ctx: Any, key: str, value: Any) -> bool:
    """Set one variable on an ExecutionContext-like object when supported."""
    set_sync = getattr(ctx, "set_sync", None)
    if callable(set_sync):
        set_sync(key, value)
        return True

    variables = getattr(ctx, "_variables", None)
    if isinstance(variables, dict):
        variables[key] = value
        return True

    return False


def _sync_execution_context_from_state(
    ctx: Any,
    final_state: dict[str, Any],
    workflow_name: str,
) -> None:
    """Write safe final ``state["context"]`` values back into ``ctx``."""
    final_context = final_state.get("context")
    if not isinstance(final_context, dict):
        return

    skip_keys = _declared_context_sync_skip_keys(ctx)
    synced = 0

    for key, value in final_context.items():
        if not isinstance(key, str) or key.startswith("_") or key in skip_keys:
            continue

        try:
            if _set_execution_context_variable(ctx, key, value):
                synced += 1
        except Exception:
            logger.warning(
                "Failed to sync LangGraph context key %r back into "
                "ExecutionContext for workflow %r.",
                key,
                workflow_name,
                exc_info=True,
            )

    if synced:
        logger.debug(
            "Synced %d LangGraph context key(s) back into ExecutionContext "
            "for workflow %r.",
            synced,
            workflow_name,
        )


def _attach_recording_callback(
    langgraph_config: dict[str, Any],
    recorder: Any,
) -> dict[str, Any]:
    """Return a copy of *langgraph_config* with ``ToolRecordingCallbackHandler``
    added."""
    from .tool_recording_callback import ToolRecordingCallbackHandler

    updated = dict(langgraph_config)
    existing = updated.get("callbacks")
    if existing is None:
        updated["callbacks"] = [ToolRecordingCallbackHandler(recorder)]
        return updated

    if isinstance(existing, list):
        if any(
            isinstance(cb, ToolRecordingCallbackHandler) and cb.recorder is recorder
            for cb in existing
        ):
            return updated
        updated["callbacks"] = [*existing, ToolRecordingCallbackHandler(recorder)]
        return updated

    # CallbackManager or custom iterable — copy/wrap without mutating caller state.
    copy_fn = getattr(existing, "copy", None)
    add_handler = getattr(existing, "add_handler", None)
    if callable(copy_fn) and callable(add_handler):
        cloned = copy_fn()
        cloned.add_handler(ToolRecordingCallbackHandler(recorder), inherit=True)
        updated["callbacks"] = cloned
        return updated

    try:
        items = list(existing)
    except TypeError:
        items = [existing]
    if not any(
        isinstance(cb, ToolRecordingCallbackHandler) and cb.recorder is recorder
        for cb in items
    ):
        items.append(ToolRecordingCallbackHandler(recorder))
    updated["callbacks"] = items
    return updated


@contextmanager
def _tool_recording_session(
    run_id: str,
    langgraph_config: dict[str, Any],
    *,
    sample_id: str = "",
) -> Iterator[dict[str, Any]]:
    """Activate opt-in tool-call recording for a LangGraph run when enabled.

    When recording is off (``AGENTIC_TOOL_RECORD_DIR`` unset and no outer
    recording scope active), yields *langgraph_config* untouched with zero
    overhead or dict mutation.
    """
    from ..engine.tool_recording import (
        activate_recording,
        get_active_recording,
        maybe_create_recorder,
    )

    active = get_active_recording()
    if active is not None:
        yield _attach_recording_callback(langgraph_config, active.recorder)
        return

    recorder = maybe_create_recorder(run_id=run_id, sample_id=sample_id)
    if recorder is None:
        yield langgraph_config
        return

    with activate_recording(recorder):
        yield _attach_recording_callback(langgraph_config, recorder)


class WorkflowRunner:
    """Load, validate, compile, and execute YAML workflows.

    Usage::

        runner = WorkflowRunner()
        result = await runner.run("code_review", code_file="main.py")

    Or synchronously::

        result = runner.invoke("code_review", code_file="main.py")
    """

    def __init__(
        self,
        definitions_dir: Path | None = None,
        checkpointer: Any = None,
        checkpointer_url: str | None = None,
        trace_adapter: TraceAdapter | None = None,
    ):
        """
        Parameters
        ----------
        definitions_dir:
            Directory containing YAML workflow files.
        checkpointer:
            Optional LangGraph checkpointer instance (e.g. ``MemorySaver()``).
            Takes precedence over ``checkpointer_url`` and
            ``AGENTIC_CHECKPOINTER_URL``.
        checkpointer_url:
            Optional PostgreSQL connection URL for persistent checkpointing
            (e.g. ``'postgresql://user:pass@host:5432/db'``).  Requires the
            ``[postgres]`` extra.  When omitted, falls back to the
            ``AGENTIC_CHECKPOINTER_URL`` environment variable, then to the
            default in-memory ``MemorySaver``.
        trace_adapter:
            Optional trace adapter for workflow-level observability.
        """
        self._definitions_dir = definitions_dir
        if checkpointer is not None:
            self._checkpointer = checkpointer
        else:
            url = checkpointer_url or get_settings().agentic_checkpointer_url
            self._checkpointer = (
                _checkpointer_from_url(url) if url else _default_checkpointer()
            )
        self._trace_adapter = (
            trace_adapter if trace_adapter is not None else NullTraceAdapter()
        )
        self._graph_cache: dict[tuple[str, int | None, int], Any] = {}

    # -----------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------

    def load_workflow(
        self, workflow_name: str | Path, *, definitions_dir: Path | None = None
    ) -> WorkflowConfig:
        """Load a YAML name/path without changing runner execution services.

        Bare names use the supplied directory, this runner's directory,
        or the package default. Relative file paths use the supplied
        directory when present; bare filenames also honor this runner's
        directory. Explicit paths select the exact .yaml/.yml file.
        Returned configs are independent copies, so edits cannot poison
        the YAML loader cache.
        """
        if not isinstance(workflow_name, (str, Path)):
            raise TypeError("Workflow name must be a string or Path")
        directory = (
            definitions_dir if definitions_dir is not None else self._definitions_dir
        )
        if not _is_workflow_path(workflow_name):
            return deepcopy(load_workflow_config(workflow_name, directory))
        path = Path(workflow_name)
        if not path.is_absolute() and directory is not None:
            if definitions_dir is not None or path.parent == Path("."):
                path = directory / path
        if path.suffix in {".yaml", ".yml"}:
            # The caller explicitly selected this directory; retain the loader's
            # containment check, including rejection of symlinks outside it.
            return _parse_file(ensure_within_base(path, path.parent))
        return deepcopy(load_workflow_config(path.name, path.parent))

    def _execution_config(
        self, workflow: str | Path | WorkflowConfig, use_cache: bool
    ) -> tuple[WorkflowConfig, bool]:
        if isinstance(workflow, WorkflowConfig):
            # Loaded definitions may share a name or be edited between calls.
            # Snapshot their contents and neither read nor write the name cache.
            return deepcopy(workflow), False
        if not isinstance(workflow, (str, Path)):
            raise TypeError(
                "Workflow must be a YAML name/path or LangChain WorkflowConfig; "
                "native WorkflowDefinition/DAG objects are unsupported"
            )
        return self.load_workflow(workflow), use_cache and not _is_workflow_path(
            workflow
        )

    def invoke(
        self,
        workflow_name: str,
        *,
        use_cache: bool = True,
        thread_id: str | None = None,
        run_config: dict[str, Any] | None = None,
        **inputs: Any,
    ) -> WorkflowResult:
        """Run a workflow synchronously.

        Parameters
        ----------
        workflow_name:
            Name of the YAML workflow (without extension).
        inputs:
            Keyword arguments matching the workflow's declared inputs.
        """
        config = load_workflow_config(workflow_name, self._definitions_dir)
        validated = self._validate_inputs(config, inputs)
        graph = self._get_or_compile(config, use_cache)
        run_id = thread_id or str(uuid.uuid4())
        langgraph_config = self._build_langgraph_config(
            _checkpoint_thread_id(
                self._checkpointer,
                thread_id=thread_id,
                run_id=run_id,
            ),
            run_config,
        )

        self._trace_adapter.emit_workflow_start(workflow_name, run_id, validated)

        state = initial_state(workflow_inputs=validated)
        # Seed context with inputs so ${inputs.X} resolves
        state["context"]["inputs"] = validated
        # Seed workflow_run_id for step tracing
        state["context"]["workflow_run_id"] = run_id

        started_at = datetime.now(UTC)
        start = time.perf_counter()
        try:
            with _tool_recording_session(run_id, langgraph_config) as effective_config:
                final = graph.invoke(state, config=effective_config)
        except Exception as e:
            elapsed = time.perf_counter() - start
            self._trace_adapter.emit_workflow_end(
                workflow_name,
                run_id,
                "failed",
                {"errors": [str(e)]},
            )
            return _build_workflow_result(
                workflow_name=workflow_name,
                run_id=run_id,
                started_at=started_at,
                elapsed_seconds=elapsed,
                errors=[str(e)],
                failed=True,
            )

        elapsed = time.perf_counter() - start

        # Resolve declared outputs
        outputs = self.resolve_outputs(config, final)

        token_counts, models_used = self.extract_metadata(final)
        errors = [str(e) for e in final.get("errors", []) if e]
        step_results = _steps_dict_to_list(
            final.get("steps", {}), token_counts, models_used
        )
        result = _build_workflow_result(
            workflow_name=workflow_name,
            run_id=run_id,
            started_at=started_at,
            elapsed_seconds=elapsed,
            final_state=dict(final),
            outputs=outputs,
            steps=step_results,
            errors=errors,
            token_counts=token_counts,
            models_used=models_used,
        )
        self._trace_adapter.emit_workflow_end(
            workflow_name,
            run_id,
            result.overall_status.value,
            result.final_output,
        )
        return result

    async def run(
        self,
        workflow_name: str | Path | WorkflowConfig,
        *,
        ctx: Any = None,
        use_cache: bool = True,
        thread_id: str | None = None,
        run_config: dict[str, Any] | None = None,
        model_override: str | None = None,
        on_update: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        workflow_inputs: Mapping[str, Any] | None = None,
        **inputs: Any,
    ) -> WorkflowResult:
        """Run a workflow asynchronously.

        Parameters
        ----------
        workflow_name:
            YAML name/path or a loaded LangChain WorkflowConfig. Loaded
            configs execute their contents and bypass the compiled name cache.
        ctx:
            Optional execution context.  When supplied, its variables are
            merged into the LangGraph ``state["context"]`` so that workflow
            steps can access caller-supplied state (e.g. ``workflow_id``,
            ``run_id``, and any variables set on the context before the run).
        model_override:
            Optional full prefixed model id (e.g. ``ollama:qwen3-coder:30b``)
            applied to every step for this run.  The overridden config copy
            is compiled with the graph cache bypassed so the cached graph
            for the unmodified workflow is never read or poisoned.
        inputs:
            Keyword arguments matching the workflow's declared inputs.
        workflow_inputs:
            Structured data, overriding legacy keyword inputs. Keys such as
            ``ctx`` and ``on_update`` are data here, never execution controls.
        on_update:
            Awaited callback for actual step_start/step_end/step_error events.
            Uses one graph stream with reducer-applied state snapshots for the
            result. Callback exceptions propagate; graph exceptions retain the
            existing failed-result behavior. Neither failure replays the graph.
        """
        config, use_cache = self._execution_config(workflow_name, use_cache)
        workflow_name = config.name
        if model_override is not None:
            config = _apply_model_override(config, model_override)
        validated = self._validate_inputs(config, {**inputs, **(workflow_inputs or {})})
        graph = self._get_or_compile(config, use_cache and model_override is None)
        run_id = thread_id or str(uuid.uuid4())
        langgraph_config = self._build_langgraph_config(
            _checkpoint_thread_id(
                self._checkpointer,
                thread_id=thread_id,
                run_id=run_id,
            ),
            run_config,
        )

        self._trace_adapter.emit_workflow_start(workflow_name, run_id, validated)

        state = initial_state(workflow_inputs=validated)
        state["context"]["inputs"] = validated
        # Ensure step-level trace events can be correlated to this run.
        state["context"]["workflow_run_id"] = run_id

        # Merge caller-supplied execution context variables into LangGraph state
        # so that downstream step nodes can access them via state["context"].
        if ctx is not None:
            _merge_execution_context_into_state(state, ctx, workflow_name)

        started_at = datetime.now(UTC)
        start = time.perf_counter()
        try:
            with _tool_recording_session(run_id, langgraph_config) as effective_config:
                if on_update is None:
                    final = await graph.ainvoke(state, config=effective_config)
                else:
                    final = await self._run_with_updates(
                        graph, state, effective_config, run_id, on_update
                    )
        except Exception as e:
            elapsed = time.perf_counter() - start
            self._trace_adapter.emit_workflow_end(
                workflow_name,
                run_id,
                "failed",
                {"errors": [str(e)]},
            )
            if isinstance(e, _ProgressCallbackError):
                raise e.error from None
            return _build_workflow_result(
                workflow_name=workflow_name,
                run_id=run_id,
                started_at=started_at,
                elapsed_seconds=elapsed,
                errors=[str(e)],
                failed=True,
            )

        elapsed = time.perf_counter() - start
        if ctx is not None:
            _sync_execution_context_from_state(ctx, final, workflow_name)
        outputs = self.resolve_outputs(config, final)

        token_counts, models_used = self.extract_metadata(final)
        errors = [str(e) for e in final.get("errors", []) if e]
        step_results = _steps_dict_to_list(
            final.get("steps", {}), token_counts, models_used
        )
        result = _build_workflow_result(
            workflow_name=workflow_name,
            run_id=run_id,
            started_at=started_at,
            elapsed_seconds=elapsed,
            final_state=dict(final),
            outputs=outputs,
            steps=step_results,
            errors=errors,
            token_counts=token_counts,
            models_used=models_used,
        )
        self._trace_adapter.emit_workflow_end(
            workflow_name,
            run_id,
            result.overall_status.value,
            result.final_output,
        )
        return result

    def stream(
        self,
        workflow_name: str,
        *,
        use_cache: bool = True,
        thread_id: str | None = None,
        run_config: dict[str, Any] | None = None,
        **inputs: Any,
    ) -> Iterator[dict[str, Any]]:
        """Stream workflow execution events synchronously."""
        config = load_workflow_config(workflow_name, self._definitions_dir)
        validated = self._validate_inputs(config, inputs)
        graph = self._get_or_compile(config, use_cache)
        run_id = thread_id or str(uuid.uuid4())
        langgraph_config = self._build_langgraph_config(
            _checkpoint_thread_id(
                self._checkpointer,
                thread_id=thread_id,
                run_id=run_id,
            ),
            run_config,
        )

        state = initial_state(workflow_inputs=validated)
        state["context"]["inputs"] = validated
        # Ensure step-level trace events can be correlated to this run.
        state["context"]["workflow_run_id"] = run_id

        self._trace_adapter.emit_workflow_start(workflow_name, run_id, validated)

        stream_failed = False
        stream_error = ""

        try:
            with _tool_recording_session(run_id, langgraph_config) as effective_config:
                for event in graph.stream(state, config=effective_config):
                    if not _is_loop_exit_event(event):
                        yield event
        except Exception as e:
            stream_failed = True
            stream_error = str(e)
            raise
        finally:
            self._trace_adapter.emit_workflow_end(
                workflow_name,
                run_id,
                "failed" if stream_failed else "success",
                {"errors": [stream_error]} if stream_failed else {},
            )

    async def astream(
        self,
        workflow_name: str | Path | WorkflowConfig,
        *,
        ctx: Any = None,
        use_cache: bool = True,
        thread_id: str | None = None,
        run_config: dict[str, Any] | None = None,
        model_override: str | None = None,
        workflow_inputs: Mapping[str, Any] | None = None,
        **inputs: Any,
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream workflow execution events asynchronously.

        Parameters
        ----------
        workflow_name:
            YAML name/path or a loaded LangChain WorkflowConfig. Loaded
            configs execute their contents and bypass the compiled name cache.
        ctx:
            Optional execution context.  When supplied, its variables are
            merged into the LangGraph ``state["context"]`` before streaming
            begins.  Final context values are not synced back into ``ctx``:
            supported LangGraph ``astream`` implementations yield event
            deltas, not one reliable aggregate final state.
        model_override:
            Optional full prefixed model id (e.g. ``ollama:qwen3-coder:30b``)
            applied to every step for this run.  The overridden config copy
            is compiled with the graph cache bypassed so the cached graph
            for the unmodified workflow is never read or poisoned.
        inputs:
            Keyword arguments matching the workflow's declared inputs.
        workflow_inputs:
            Structured data, overriding legacy keyword inputs without
            colliding with execution controls.
        """
        config, use_cache = self._execution_config(workflow_name, use_cache)
        workflow_name = config.name
        if model_override is not None:
            config = _apply_model_override(config, model_override)
        validated = self._validate_inputs(config, {**inputs, **(workflow_inputs or {})})
        graph = self._get_or_compile(config, use_cache and model_override is None)
        run_id = thread_id or str(uuid.uuid4())
        langgraph_config = self._build_langgraph_config(
            _checkpoint_thread_id(
                self._checkpointer,
                thread_id=thread_id,
                run_id=run_id,
            ),
            run_config,
        )

        state = initial_state(workflow_inputs=validated)
        state["context"]["inputs"] = validated
        # Ensure step-level trace events can be correlated to this run.
        state["context"]["workflow_run_id"] = run_id

        # Merge caller-supplied execution context variables into LangGraph state.
        if ctx is not None:
            _merge_execution_context_into_state(
                state,
                ctx,
                workflow_name,
                stream=True,
            )

        self._trace_adapter.emit_workflow_start(workflow_name, run_id, validated)

        stream_failed = False
        stream_error = ""

        try:
            with _tool_recording_session(run_id, langgraph_config) as effective_config:
                async for event in graph.astream(state, config=effective_config):
                    if not _is_loop_exit_event(event):
                        yield event
        except Exception as e:
            stream_failed = True
            stream_error = str(e)
            raise
        finally:
            # LangGraph's async streaming API does not consistently expose a
            # final aggregate WorkflowState; callers that need ExecutionContext
            # sync should use run(), which receives the final state from ainvoke().
            self._trace_adapter.emit_workflow_end(
                workflow_name,
                run_id,
                "failed" if stream_failed else "success",
                {"errors": [stream_error]} if stream_failed else {},
            )

    async def astream_step(
        self,
        config: WorkflowConfig,
        step_name: str,
        *,
        workflow_inputs: Mapping[str, Any] | None = None,
        seeded_steps: Mapping[str, Mapping[str, Any]] | None = None,
        evaluate_when: bool = True,
        thread_id: str | None = None,
        run_config: dict[str, Any] | None = None,
        model_override: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Compile and stream a one-node StateGraph for a single workflow step.

        Seeds ``WorkflowState`` with *workflow_inputs* and upstream
        *seeded_steps* outputs without executing earlier steps in the DAG.
        When *evaluate_when* is True and the step declares a ``when``
        expression, wraps the node with ``wrap_with_skip_check``.
        """
        from langgraph.graph import END, START, StateGraph

        effective_config_obj = (
            _apply_model_override(config, model_override)
            if model_override is not None
            else config
        )
        target_step = next(
            (s for s in effective_config_obj.steps if s.name == step_name), None
        )
        if target_step is None:
            raise ValueError(
                f"Step {step_name!r} not found in workflow {effective_config_obj.name!r}"
            )

        graph: StateGraph[WorkflowState] = StateGraph(WorkflowState)
        node_fn = make_step_node(
            target_step,
            effective_config_obj,
            self._trace_adapter,
        )
        if evaluate_when and target_step.when:
            node_fn = wrap_with_skip_check(target_step, node_fn)
        graph.add_node(target_step.name, node_fn)
        graph.add_edge(START, target_step.name)
        graph.add_edge(target_step.name, END)
        compiled = graph.compile()

        run_id = thread_id or str(uuid.uuid4())
        langgraph_config = self._build_langgraph_config(None, run_config)

        inputs_dict = dict(workflow_inputs or {})
        state = initial_state(workflow_inputs=inputs_dict)
        state["context"]["inputs"] = inputs_dict
        state["context"]["workflow_run_id"] = run_id

        for upstream_name, upstream_entry in (seeded_steps or {}).items():
            if upstream_name == target_step.name:
                continue
            if isinstance(upstream_entry, Mapping):
                raw_outputs = upstream_entry.get("outputs", upstream_entry)
                outputs_dict = (
                    dict(raw_outputs) if isinstance(raw_outputs, Mapping) else {}
                )
                status = str(upstream_entry.get("status", "success"))
            else:
                outputs_dict = {}
                status = "success"
            state["steps"][upstream_name] = {
                "status": status,
                "outputs": outputs_dict,
            }

        self._trace_adapter.emit_workflow_start(
            effective_config_obj.name, run_id, inputs_dict
        )
        stream_failed = False
        stream_error = ""
        try:
            with _tool_recording_session(run_id, langgraph_config) as effective_config:
                async for event in compiled.astream(state, config=effective_config):
                    if not _is_loop_exit_event(event):
                        yield event
        except Exception as exc:
            stream_failed = True
            stream_error = str(exc)
            raise
        finally:
            self._trace_adapter.emit_workflow_end(
                effective_config_obj.name,
                run_id,
                "failed" if stream_failed else "success",
                {"errors": [stream_error]} if stream_failed else {},
            )

    def get_checkpoint_state(
        self,
        workflow_name: str,
        *,
        thread_id: str,
        use_cache: bool = True,
        run_config: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Return latest checkpoint state snapshot for a thread, if available."""
        config = load_workflow_config(workflow_name, self._definitions_dir)
        graph = self._get_or_compile(config, use_cache)
        langgraph_config = self._build_langgraph_config(thread_id, run_config)

        try:
            snapshot = graph.get_state(config=langgraph_config)
        except (AttributeError, TypeError):
            return None

        if snapshot is None:
            return None

        return {
            "values": getattr(snapshot, "values", None),
            "next": list(getattr(snapshot, "next", ()) or ()),
            "metadata": getattr(snapshot, "metadata", None),
            "created_at": getattr(snapshot, "created_at", None),
        }

    def get_resume_point(
        self,
        workflow_name: str,
        *,
        thread_id: str,
        failed_step: str | None = None,
    ) -> dict[str, Any] | None:
        """Return the checkpoint that a failed run can continue from.

        A step that fails records its failure and the graph still runs to the
        end, so the latest checkpoint usually has nothing left to do. The run
        then continues from the newest checkpoint taken just before
        *failed_step*. When a step raised instead, the latest checkpoint still
        has it pending, and ``checkpoint_id`` is ``None`` so that sibling steps
        that already finished aren't run again.
        """
        config = load_workflow_config(workflow_name, self._definitions_dir)
        graph = self._get_or_compile(config, True)
        langgraph_config = self._build_langgraph_config(thread_id, None)

        try:
            history = graph.get_state_history(config=langgraph_config)
        except (AttributeError, TypeError):
            return None

        for index, snapshot in enumerate(history):
            is_latest = index == 0
            pending = list(snapshot.next or ())
            if failed_step in pending or (failed_step is None and pending):
                checkpoint_id = (
                    (snapshot.config or {}).get("configurable", {}).get("checkpoint_id")
                )
                return {
                    "values": snapshot.values,
                    "next": pending,
                    "checkpoint_id": None if is_latest else checkpoint_id,
                }
            if failed_step is None:
                # Without a failed step, only unfinished work can be resumed.
                return None
        return None

    def get_checkpoint_history(
        self,
        workflow_name: str,
        *,
        thread_id: str,
        use_cache: bool = True,
        run_config: dict[str, Any] | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Return checkpoint history snapshots for a thread when supported."""
        config = load_workflow_config(workflow_name, self._definitions_dir)
        graph = self._get_or_compile(config, use_cache)
        langgraph_config = self._build_langgraph_config(thread_id, run_config)

        try:
            history_iter = graph.get_state_history(config=langgraph_config)
        except (AttributeError, TypeError):
            return []

        snapshots: list[dict[str, Any]] = []
        for idx, snapshot in enumerate(history_iter):
            if idx >= limit:
                break
            cfg = getattr(snapshot, "config", None) or {}
            checkpoint_id = (
                cfg.get("configurable", {}).get("checkpoint_id")
                if isinstance(cfg, Mapping)
                else None
            )
            snapshots.append(
                {
                    "values": getattr(snapshot, "values", None),
                    "next": list(getattr(snapshot, "next", ()) or ()),
                    "metadata": getattr(snapshot, "metadata", None),
                    "created_at": getattr(snapshot, "created_at", None),
                    "checkpoint_id": checkpoint_id,
                }
            )
        return snapshots

    def resume(
        self,
        workflow_name: str,
        *,
        thread_id: str,
        use_cache: bool = True,
        run_config: dict[str, Any] | None = None,
    ) -> WorkflowResult:
        """Resume an interrupted workflow from the latest checkpoint thread state."""
        config = load_workflow_config(workflow_name, self._definitions_dir)
        graph = self._get_or_compile(config, use_cache)
        langgraph_config = self._build_langgraph_config(thread_id, run_config)

        started_at = datetime.now(UTC)
        start = time.perf_counter()
        self._trace_adapter.emit_workflow_start(
            workflow_name,
            thread_id,
            {"resume": True},
        )

        try:
            with _tool_recording_session(
                thread_id, langgraph_config
            ) as effective_config:
                final = graph.invoke(None, config=effective_config)
        except Exception as e:
            elapsed = time.perf_counter() - start
            self._trace_adapter.emit_workflow_end(
                workflow_name,
                thread_id,
                "failed",
                {"errors": [str(e)]},
            )
            return _build_workflow_result(
                workflow_name=workflow_name,
                run_id=thread_id,
                started_at=started_at,
                elapsed_seconds=elapsed,
                errors=[str(e)],
                failed=True,
            )

        elapsed = time.perf_counter() - start
        outputs = self.resolve_outputs(config, final)
        token_counts, models_used = self.extract_metadata(final)
        errors = [str(e) for e in final.get("errors", []) if e]
        step_results = _steps_dict_to_list(
            final.get("steps", {}), token_counts, models_used
        )
        result = _build_workflow_result(
            workflow_name=workflow_name,
            run_id=thread_id,
            started_at=started_at,
            elapsed_seconds=elapsed,
            final_state=dict(final),
            outputs=outputs,
            steps=step_results,
            errors=errors,
            token_counts=token_counts,
            models_used=models_used,
        )
        self._trace_adapter.emit_workflow_end(
            workflow_name,
            thread_id,
            result.overall_status.value,
            result.final_output,
        )
        return result

    async def astream_resume(
        self,
        workflow_name: str | Path | WorkflowConfig,
        *,
        thread_id: str,
        checkpoint_id: str | None = None,
        use_cache: bool = True,
        run_config: dict[str, Any] | None = None,
        model_override: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream execution events while resuming from an existing checkpoint.

        Parameters
        ----------
        workflow_name:
            YAML name/path or a loaded LangChain WorkflowConfig.
        thread_id:
            Existing checkpoint thread identifier (the failed run's ``run_id``).
        checkpoint_id:
            Checkpoint in the thread to continue from, as returned by
            :meth:`get_resume_point`. The latest one when omitted.
        use_cache:
            Whether to read/populate the compiled-graph cache. Bypassed when
            *model_override* is supplied so the shared graph is never mutated.
        run_config:
            Optional additional LangGraph config keys.
        model_override:
            Optional full prefixed model id applied to remaining steps.
        """
        config, use_cache = self._execution_config(workflow_name, use_cache)
        workflow_name = config.name
        if model_override is not None:
            config = _apply_model_override(config, model_override)
        graph = self._get_or_compile(config, use_cache and model_override is None)
        langgraph_config = self._build_langgraph_config(thread_id, run_config)
        if checkpoint_id is not None:
            langgraph_config["configurable"]["checkpoint_id"] = checkpoint_id

        self._trace_adapter.emit_workflow_start(
            workflow_name,
            thread_id,
            {"resume": True},
        )

        stream_failed = False
        stream_error = ""

        try:
            with _tool_recording_session(
                thread_id, langgraph_config
            ) as effective_config:
                async for event in graph.astream(None, config=effective_config):
                    if not _is_loop_exit_event(event):
                        yield event
        except Exception as e:
            stream_failed = True
            stream_error = str(e)
            raise
        finally:
            self._trace_adapter.emit_workflow_end(
                workflow_name,
                thread_id,
                "failed" if stream_failed else "success",
                {"errors": [stream_error]} if stream_failed else {},
            )

    async def astream_fork(
        self,
        workflow_name: str | Path | WorkflowConfig,
        *,
        initial_state_override: Mapping[str, Any],
        thread_id: str,
        run_config: dict[str, Any] | None = None,
        model_override: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Stream execution events for a forked workflow from rehydrated state.

        Always compiles without mutating or reading the shared graph cache and
        always binds a fresh *thread_id* so the parent run's checkpoint thread
        is never touched.
        """
        config, _ = self._execution_config(workflow_name, False)
        resolved_name = config.name
        if model_override is not None:
            config = _apply_model_override(config, model_override)
        graph = self._get_or_compile(config, False)
        langgraph_config = self._build_langgraph_config(
            _checkpoint_thread_id(
                self._checkpointer,
                thread_id=thread_id,
                run_id=thread_id,
            ),
            run_config,
        )

        base_state = initial_state(
            workflow_inputs=dict(initial_state_override.get("inputs") or {})
        )
        state: dict[str, Any] = {
            **base_state,
            **{
                k: v
                for k, v in initial_state_override.items()
                if k in base_state and v is not None
            },
        }
        ctx_dict = dict(state.get("context") or {})
        ctx_dict["workflow_run_id"] = thread_id
        state["context"] = ctx_dict

        self._trace_adapter.emit_workflow_start(
            resolved_name,
            thread_id,
            {"fork": True, "inputs": state.get("inputs", {})},
        )

        stream_failed = False
        stream_error = ""

        try:
            with _tool_recording_session(
                thread_id, langgraph_config
            ) as effective_config:
                async for event in graph.astream(state, config=effective_config):
                    if not _is_loop_exit_event(event):
                        yield event
        except Exception as e:
            stream_failed = True
            stream_error = str(e)
            raise
        finally:
            self._trace_adapter.emit_workflow_end(
                resolved_name,
                thread_id,
                "failed" if stream_failed else "success",
                {"errors": [stream_error]} if stream_failed else {},
            )

    def list_workflows(self) -> list[str]:
        """List available workflow names."""
        return list_workflows(self._definitions_dir)

    def invalidate_compiled_workflow(self, workflow_name: str) -> int:
        """Drop every cached compiled graph for *workflow_name*.

        The compiled-graph cache is keyed by workflow name (plus the
        checkpointer/trace-adapter identities), so a workflow that is edited
        and saved would otherwise keep executing its stale compiled graph
        until the process restarts.  The editor save path
        (``PUT /api/workflows/{name}``) calls this right after clearing the
        YAML config cache so the next run recompiles from the new document.

        Returns:
            Number of cache entries removed (0 if nothing was cached).
        """
        # Snapshot the keys: sync routes run in FastAPI's threadpool, so
        # another request may insert into the cache mid-iteration. pop(),
        # not del: two concurrent invalidations of the same workflow must
        # not KeyError racing to delete the same entry.
        stale_keys = [key for key in list(self._graph_cache) if key[0] == workflow_name]
        for key in stale_keys:
            self._graph_cache.pop(key, None)
        return len(stale_keys)

    @staticmethod
    def extract_metadata(
        final_state: dict[str, Any],
    ) -> tuple[dict[str, dict], dict[str, str]]:
        """Extract token counts and models used from final workflow state.

        Delegates to :func:`.result_builder.extract_metadata`.
        """
        return extract_metadata(final_state)

    # -----------------------------------------------------------------
    # Internal
    # -----------------------------------------------------------------

    @staticmethod
    async def _run_with_updates(
        graph: Any,
        state: WorkflowState,
        langgraph_config: dict[str, Any],
        run_id: str,
        on_update: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> dict[str, Any]:
        """Execute once, observing tasks and retaining aggregate state values.

        Never merge task deltas ourselves: LangGraph applies reducers to
        parallel writes, appended messages/errors, and repeated loop nodes.
        Closing the stream on callback failure also closes graph execution.
        """
        final: dict[str, Any] = dict(state)
        active_tasks: dict[str, dict[str, Any]] = {}
        reported_failures: set[str] = set()
        try:
            async with aclosing(
                graph.astream(
                    state, config=langgraph_config, stream_mode=["tasks", "values"]
                )
            ) as events:
                async for mode, payload in events:
                    if mode == "values":
                        final = payload
                    elif mode == "tasks" and not is_loop_exit_node(payload["name"]):
                        if "input" in payload:
                            active_tasks[payload["id"]] = payload
                        else:
                            active_tasks.pop(payload["id"], None)
                        try:
                            await on_update(_task_progress_update(payload, run_id))
                        except Exception as error:
                            raise _ProgressCallbackError(error) from error
                        if payload.get("error") is not None:
                            reported_failures.add(payload["id"])
        except _ProgressCallbackError:
            raise
        except Exception as error:
            # LangGraph can raise before draining the failing task's result
            # event. Its exception notes identify that task. Only label a step
            # when that identity matches an observed start; reducer/scheduler
            # errors (or changed upstream notes) stay workflow-level failures.
            notes = getattr(error, "__notes__", ())
            # LangGraph 1.3+ does drain that result event before raising, so the
            # failure was already sent as a step_error. Sending it again would
            # show one failure twice.
            if any(
                f"id '{task_id}'" in note
                for task_id in reported_failures
                for note in notes
            ):
                raise
            failed_task = next(
                (
                    task
                    for task_id, task in active_tasks.items()
                    if any(f"id '{task_id}'" in note for note in notes)
                ),
                None,
            )
            event = (
                _task_progress_update(
                    {
                        "id": failed_task["id"],
                        "name": failed_task["name"],
                        "error": str(error),
                    },
                    run_id,
                )
                if failed_task is not None
                else {"type": "workflow_error", "run_id": run_id, "error": str(error)}
            )
            try:
                await on_update(event)
            except Exception as callback_error:
                raise _ProgressCallbackError(callback_error) from callback_error
            raise
        return final

    def _get_or_compile(self, config: WorkflowConfig, use_cache: bool) -> Any:
        """Compile a WorkflowConfig to a graph, with optional caching."""
        cache_key = (
            config.name,
            id(self._checkpointer) if self._checkpointer is not None else None,
            id(self._trace_adapter),
        )

        if use_cache and cache_key in self._graph_cache:
            return self._graph_cache[cache_key]

        compiled = compile_workflow(
            config,
            checkpointer=self._checkpointer,
            trace_adapter=self._trace_adapter,
        )
        if use_cache:
            self._graph_cache[cache_key] = compiled
        return compiled

    @staticmethod
    def _build_langgraph_config(
        thread_id: str | None,
        run_config: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Build LangGraph runtime config with optional thread checkpoint key."""
        config: dict[str, Any] = dict(run_config or {})

        if thread_id:
            configurable = dict(config.get("configurable", {}))
            configurable["thread_id"] = thread_id
            config["configurable"] = configurable

        return config

    def _validate_inputs(
        self,
        config: WorkflowConfig,
        supplied: dict[str, Any],
    ) -> dict[str, Any]:
        """Validate and apply defaults for workflow inputs.

        Uses the validator the native engine uses, so both engines accept and
        reject the same inputs.
        """
        return validate_workflow_inputs(config, supplied)

    @staticmethod
    def resolve_outputs(
        config: WorkflowConfig,
        final_state: dict[str, Any],
    ) -> dict[str, Any]:
        """Resolve declared outputs from final state."""
        outputs: dict[str, Any] = {}

        for name, output_cfg in config.outputs.items():
            value = resolve_expression(output_cfg.from_expr, final_state)
            if value is not None:
                outputs[name] = value
            elif not output_cfg.optional:
                logger.warning("Output '%s' could not be resolved", name)

        return outputs
