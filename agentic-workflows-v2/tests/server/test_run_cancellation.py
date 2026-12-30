"""Tests for in-process task cancellation, RunRegistry, and POST /api/runs/{run_id}/cancel."""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agentic_v2.contracts import StepResult, StepStatus, WorkflowResult
from agentic_v2.core.tenant import TenantContext, get_tenant_context
from agentic_v2.engine.dag import DAG
from agentic_v2.engine.dag_executor import DAGExecutor
from agentic_v2.engine.step import StepDefinition
from agentic_v2.governance.approval import (
    ApprovalDecision,
    CallbackApprovalProvider,
    evaluate_tool_approval,
    get_approval_provider,
    run_stop_event,
    set_approval_provider,
)
from agentic_v2.server import execution
from agentic_v2.server.app import create_app
from agentic_v2.server.lifespan import lifespan
from agentic_v2.server.routes import runs as runs_routes
from agentic_v2.server.run_registry import RunRegistry, run_registry
from agentic_v2.workflows.run_logger import RunLogger

# ---------------------------------------------------------------------------
# RunRegistry unit tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_registry_submit_auto_cleans_on_success_error_and_cancel() -> None:
    registry = RunRegistry()

    async def ok() -> str:
        return "done"

    t_ok = registry.submit("run-ok", "tenant-a", ok())
    assert registry.get("run-ok") is not None
    assert await t_ok == "done"
    await asyncio.sleep(0)
    assert registry.get("run-ok") is None

    async def boom() -> None:
        raise RuntimeError("expected failure")

    t_err = registry.submit("run-err", "tenant-a", boom())
    with pytest.raises(RuntimeError, match="expected failure"):
        await t_err
    await asyncio.sleep(0)
    assert registry.get("run-err") is None

    started = asyncio.Event()

    async def hang() -> None:
        started.set()
        await asyncio.Event().wait()

    t_cancel = registry.submit("run-cancel", "tenant-a", hang())
    await started.wait()
    assert registry.cancel("run-cancel", "tenant-a") == "accepted"
    assert registry.cancel("run-cancel", "tenant-a") == "already_cancelled"
    with pytest.raises(asyncio.CancelledError):
        await t_cancel
    await asyncio.sleep(0)
    assert registry.get("run-cancel") is None


@pytest.mark.asyncio
async def test_run_registry_duplicate_and_cross_tenant_fail_closed() -> None:
    registry = RunRegistry()
    started = asyncio.Event()

    async def hang() -> None:
        started.set()
        await asyncio.Event().wait()

    task = registry.submit("run-1", "tenant-a", hang())
    await started.wait()

    async def duplicate() -> None:
        return None

    with pytest.raises(ValueError, match="already active"):
        registry.submit("run-1", "tenant-a", duplicate())

    # Cross-tenant lookup fails closed without cancelling the task.
    assert registry.cancel("run-1", "tenant-b") == "not_found"
    assert not task.cancelled()
    assert registry.get("run-1") is not None

    # Unknown run fails closed.
    assert registry.cancel("does-not-exist", "tenant-a") == "not_found"

    # Cleanup
    assert registry.cancel("run-1", "tenant-a") == "accepted"
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_run_registry_cancel_all_drains_and_reports_abandoned() -> None:
    registry = RunRegistry()
    started_good = asyncio.Event()
    started_stubborn = asyncio.Event()
    release_stubborn = asyncio.Event()

    async def cooperative() -> None:
        started_good.set()
        await asyncio.Event().wait()

    async def stubborn() -> None:
        started_stubborn.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            # Deliberately refuse to finish within the tiny shutdown timeout.
            await release_stubborn.wait()

    registry.submit("run-good", "t1", cooperative())
    stubborn_task = registry.submit("run-stubborn", "t1", stubborn())
    await started_good.wait()
    await started_stubborn.wait()

    abandoned = await registry.cancel_all(timeout=0.05)
    assert abandoned == ["run-stubborn"]
    assert registry.active_run_ids() == []

    # Release the stubborn task cleanly so no pending task warning fires.
    release_stubborn.set()
    await stubborn_task


# ---------------------------------------------------------------------------
# POST /api/runs/{run_id}/cancel route tests
# ---------------------------------------------------------------------------


def _persist_run(
    runs_dir,
    *,
    run_id: str,
    status: StepStatus,
    workflow_name: str = "demo_wf",
) -> None:
    logger = RunLogger(runs_dir=runs_dir)
    now = datetime.now(UTC)
    wf_result = WorkflowResult(
        workflow_name=workflow_name,
        workflow_id=run_id,
        overall_status=status,
        steps=[
            StepResult(
                step_name="step1",
                status=status,
                start_time=now,
                end_time=now,
            )
        ],
        start_time=now,
        end_time=now,
    )
    logger.log(wf_result)


def test_cancel_route_active_idempotent_conflict_and_cross_tenant(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Verify 202, 200 idempotent, 409 conflict, 404 unknown/cross-tenant, and audit log."""
    monkeypatch.setenv("AGENTIC_API_KEY", "")
    monkeypatch.setenv("AGENTIC_DEV_MODE", "true")

    tenant_dirs = {
        "tenant-a": tmp_path / "tenant-a",
        "tenant-b": tmp_path / "tenant-b",
    }

    def fake_tenant_logger(tenant: TenantContext) -> RunLogger:
        d = tenant_dirs.setdefault(tenant.tenant_id, tmp_path / tenant.tenant_id)
        return RunLogger(runs_dir=d)

    monkeypatch.setattr(runs_routes, "_tenant_run_logger", fake_tenant_logger)

    audit_events: list[tuple[str, dict[str, Any]]] = []

    async def capture_audit(_request: Any, event_type: str, **kwargs: Any) -> None:
        audit_events.append((event_type, kwargs))

    monkeypatch.setattr(
        "agentic_v2.server.audit_log.audit_request_event", capture_audit
    )

    # Pre-persist terminal runs for tenant-a and tenant-b.
    _persist_run(tenant_dirs["tenant-a"], run_id="done-run", status=StepStatus.SUCCESS)
    _persist_run(tenant_dirs["tenant-a"], run_id="failed-run", status=StepStatus.FAILED)
    _persist_run(
        tenant_dirs["tenant-a"], run_id="already-cancelled", status=StepStatus.CANCELLED
    )
    _persist_run(
        tenant_dirs["tenant-b"], run_id="other-tenant-run", status=StepStatus.SUCCESS
    )

    active_tenant = {"id": "tenant-a"}

    app = create_app()
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        tenant_id=active_tenant["id"], source="test"
    )

    with TestClient(app) as client:
        # 1. Unknown run -> 404
        resp = client.post("/api/runs/no-such-run/cancel")
        assert resp.status_code == 404

        # 2. Persisted completed run -> 409
        resp = client.post("/api/runs/done-run/cancel")
        assert resp.status_code == 409

        # 3. Persisted failed run -> 409
        resp = client.post("/api/runs/failed-run/cancel")
        assert resp.status_code == 409

        # 4. Persisted cancelled run -> 200 idempotent
        resp = client.post("/api/runs/already-cancelled/cancel")
        assert resp.status_code == 200
        assert resp.json()["status"] == "cancelled"
        assert resp.json()["run_id"] == "already-cancelled"

        # 5. Cross-tenant persisted run -> 404 (fail closed)
        resp = client.post("/api/runs/other-tenant-run/cancel")
        assert resp.status_code == 404

        # 6. Active run: cross-tenant -> 404, owning tenant -> 202, repeat -> 200
        class _DummyTask:
            def __init__(self) -> None:
                self.cancelled_called = False

            def done(self) -> bool:
                return False

            def cancel(self) -> bool:
                self.cancelled_called = True
                return True

        dummy_task = _DummyTask()
        from agentic_v2.server.run_registry import ActiveRunEntry

        run_registry._active["live-run-1"] = ActiveRunEntry(
            run_id="live-run-1",
            tenant_id="tenant-a",
            task=dummy_task,  # type: ignore[arg-type]
        )
        try:
            active_tenant["id"] = "tenant-b"
            resp_cross = client.post("/api/runs/live-run-1/cancel")
            assert resp_cross.status_code == 404
            assert dummy_task.cancelled_called is False

            active_tenant["id"] = "tenant-a"
            resp_first = client.post("/api/runs/live-run-1/cancel")
            assert resp_first.status_code == 202
            assert resp_first.json()["status"] == "cancelled"
            assert dummy_task.cancelled_called is True

            resp_second = client.post("/api/runs/live-run-1/cancel")
            assert resp_second.status_code == 200
            assert resp_second.json()["status"] == "cancelled"
        finally:
            run_registry._active.pop("live-run-1", None)

    cancelled_audits = [e for e in audit_events if e[0] == "workflow.run_cancelled"]
    assert any(
        e[1]["run_id"] == "live-run-1" and e[1]["tenant_id"] == "tenant-a"
        for e in cancelled_audits
    )


# ---------------------------------------------------------------------------
# Cooperative cancellation integration tests (LangChain + Native DAG)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_stopped_run_denies_tool_calls_still_running_on_a_worker_thread() -> None:
    """A LangGraph step keeps its thread after a stop, so the gate must block it."""
    registry = RunRegistry()
    stopped = threading.Event()
    thread_running = asyncio.Event()
    loop = asyncio.get_running_loop()
    allowed: list[bool] = []
    denials: list[str | None] = []

    def step_on_worker_thread() -> None:
        async def ask() -> bool:
            tool = SimpleNamespace(requires_approval=False)
            outcome = await evaluate_tool_approval(tool, "file_read", {}, "c1", None)
            denials.append(outcome.error_message)
            return outcome.allowed

        allowed.append(asyncio.run(ask()))
        loop.call_soon_threadsafe(thread_running.set)
        stopped.wait(timeout=5)
        allowed.append(asyncio.run(ask()))

    worker: list[asyncio.Future[None]] = []

    async def run() -> None:
        worker.append(asyncio.ensure_future(asyncio.to_thread(step_on_worker_thread)))
        await asyncio.shield(worker[0])

    task = registry.submit("run-1", "tenant-a", run())
    await asyncio.wait_for(thread_running.wait(), timeout=2.0)
    assert registry.cancel("run-1", "tenant-a") == "accepted"
    with pytest.raises(asyncio.CancelledError):
        await task
    stopped.set()
    await asyncio.wait_for(worker[0], timeout=5.0)

    assert allowed == [True, False]
    assert "the run was stopped" in (denials[1] or "")


@pytest.mark.asyncio
async def test_approval_that_arrives_after_a_stop_does_not_run_the_tool() -> None:
    """A person can approve a call whose run was stopped while it waited."""
    event = threading.Event()

    async def approve_after_stop(_request: Any) -> ApprovalDecision:
        event.set()
        return ApprovalDecision.APPROVED

    token = run_stop_event.set(event)
    previous = get_approval_provider()
    set_approval_provider(CallbackApprovalProvider(approve_after_stop))
    try:
        tool = SimpleNamespace(requires_approval=True)
        outcome = await evaluate_tool_approval(tool, "shell", {}, "c1", None)
    finally:
        set_approval_provider(previous)
        run_stop_event.reset(token)

    assert outcome.allowed is False


@pytest.mark.asyncio
async def test_stop_during_evaluation_keeps_the_finished_run_record(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """The workflow already finished, so stopping its evaluation must not lose it."""
    evaluating = asyncio.Event()
    events: list[dict[str, Any]] = []
    now = datetime.now(UTC)
    finished = WorkflowResult(
        workflow_id="eval-stop",
        workflow_name="one_step",
        steps=[
            StepResult(
                step_name="step1",
                status=StepStatus.SUCCESS,
                start_time=now,
                end_time=now,
            )
        ],
        overall_status=StepStatus.SUCCESS,
        start_time=now,
        end_time=now,
    )

    async def execute_run(*_args: Any, **_kwargs: Any) -> tuple[WorkflowResult, list]:
        return finished, []

    async def hang_in_evaluation(*_args: Any, **_kwargs: Any) -> None:
        evaluating.set()
        await asyncio.Event().wait()

    async def capture_broadcast(_run_id: str, event: dict[str, Any]) -> None:
        events.append(event)

    test_logger = RunLogger(runs_dir=tmp_path / "runs")
    monkeypatch.setattr(execution, "_execute_run", execute_run)
    monkeypatch.setattr(execution, "_evaluate_and_score", hang_in_evaluation)
    monkeypatch.setattr(execution, "run_logger", test_logger)
    monkeypatch.setattr(execution.websocket.manager, "broadcast", capture_broadcast)

    task = run_registry.submit(
        "eval-stop",
        "tenant-a",
        execution._run_and_evaluate(
            "one_step",
            "eval-stop",
            {},
            None,
            SimpleNamespace(enabled=True),
            None,
            None,
            tenant_id="tenant-a",
        ),
    )
    await asyncio.wait_for(evaluating.wait(), timeout=2.0)
    assert run_registry.cancel("eval-stop", "tenant-a") == "accepted"
    await asyncio.wait_for(task, timeout=2.0)

    tenant_logger = test_logger.for_tenant("tenant-a")
    saved_path = tenant_logger.resolve_run_path("eval-stop")
    assert saved_path is not None
    saved = tenant_logger.load_run(saved_path)
    assert saved["status"] == "success"
    assert events[-1]["type"] == "error"


@pytest.mark.asyncio
async def test_langchain_stream_cooperative_cancellation_persists_partial_and_skips_eval(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Cancelling a LangChain stream stops downstream steps, broadcasts cancelled, skips eval, and persists partial run."""
    step2_entered = asyncio.Event()
    step3_ran = False
    events: list[dict[str, Any]] = []

    class _CancellingLCRunner:
        async def astream(self, *_args: Any, **_kwargs: Any):
            nonlocal step3_ran
            yield {
                "step1": {
                    "steps": {
                        "step1": {
                            "status": "running",
                            "inputs": {"prompt": "hello"},
                        }
                    }
                }
            }
            yield {
                "step1": {
                    "steps": {
                        "step1": {
                            "status": "success",
                            "outputs": {"answer": "partial-result"},
                        }
                    }
                }
            }
            yield {
                "step2": {
                    "steps": {
                        "step2": {
                            "status": "running",
                            "inputs": {"prev": "partial-result"},
                        }
                    }
                }
            }
            step2_entered.set()
            await asyncio.Event().wait()
            step3_ran = True
            yield {"step3": {"steps": {"step3": {"status": "success"}}}}

        def resolve_outputs(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            return {}

        def extract_metadata(self, *_args: Any, **_kwargs: Any) -> tuple[dict, dict]:
            return {}, {}

    async def capture_broadcast(_run_id: str, event: dict[str, Any]) -> None:
        events.append(event)

    eval_called = False

    async def fail_if_eval_called(*_args: Any, **_kwargs: Any) -> None:
        nonlocal eval_called
        eval_called = True

    runs_dir = tmp_path / "runs"
    test_logger = RunLogger(runs_dir=runs_dir)

    wf_config = SimpleNamespace(
        name="three_step_lc",
        steps=[
            SimpleNamespace(name="step1", observers=None),
            SimpleNamespace(name="step2", observers=None),
            SimpleNamespace(name="step3", observers=None),
        ],
    )

    monkeypatch.setattr(execution, "_get_lc_runner", lambda: _CancellingLCRunner())
    monkeypatch.setattr(execution, "run_logger", test_logger)
    monkeypatch.setattr(execution, "load_workflow_config", lambda _name: wf_config)
    monkeypatch.setattr(execution.websocket.manager, "broadcast", capture_broadcast)
    monkeypatch.setattr(execution, "_evaluate_and_score", fail_if_eval_called)

    eval_req = SimpleNamespace(enabled=True)
    task = run_registry.submit(
        "lc-cancel-run",
        "tenant-a",
        execution._run_and_evaluate(
            "three_step_lc",
            "lc-cancel-run",
            {"prompt": "hello"},
            wf_config,
            eval_req,
            None,
            None,
            adapter_name="langchain",
            tenant_id="tenant-a",
        ),
    )

    await asyncio.wait_for(step2_entered.wait(), timeout=2.0)
    assert run_registry.cancel("lc-cancel-run", "tenant-a") == "accepted"
    await asyncio.wait_for(task, timeout=2.0)
    await asyncio.sleep(0)

    assert run_registry.get("lc-cancel-run") is None
    assert step3_ran is False
    assert eval_called is False

    # Verify broadcast events
    step2_ends = [
        e for e in events if e.get("type") == "step_end" and e.get("step") == "step2"
    ]
    assert len(step2_ends) == 1
    assert step2_ends[0]["status"] == "cancelled"

    wf_ends = [e for e in events if e.get("type") == "workflow_end"]
    assert len(wf_ends) == 1
    assert wf_ends[0]["status"] == "cancelled"
    assert wf_ends[0]["evaluation_enabled"] is False
    assert runs_routes._is_terminal_stream_event(wf_ends[0]) is True

    # Verify persisted run record preserves step1 outputs and marks step2 cancelled / step3 skipped
    tenant_logger = test_logger.for_tenant("tenant-a")
    summaries = tenant_logger.list_run_summaries()
    assert len(summaries) == 1
    assert summaries[0]["run_id"] == "lc-cancel-run"
    assert summaries[0]["status"] == "cancelled"

    saved_path = tenant_logger.resolve_run_path("lc-cancel-run")
    assert saved_path is not None
    saved = tenant_logger.load_run(saved_path)
    steps_by_name = {s["step_name"]: s for s in saved["steps"]}
    assert steps_by_name["step1"]["status"] == "success"
    assert steps_by_name["step1"]["output"]["answer"] == "partial-result"
    assert steps_by_name["step2"]["status"] == "cancelled"
    assert steps_by_name["step3"]["status"] == "skipped"


@pytest.mark.asyncio
async def test_native_dag_cooperative_cancellation_persists_partial_and_skips_eval(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Cancelling a native DAG run stops in-flight steps, skips downstream steps, skips eval, and persists partial run."""
    step2_entered = asyncio.Event()
    step3_ran = False
    events: list[dict[str, Any]] = []

    async def run_step1(_ctx: Any) -> dict[str, Any]:
        return {"answer": "native-partial"}

    async def run_step2(_ctx: Any) -> dict[str, Any]:
        step2_entered.set()
        await asyncio.Event().wait()
        return {"never": True}

    async def run_step3(_ctx: Any) -> dict[str, Any]:
        nonlocal step3_ran
        step3_ran = True
        return {"done": True}

    dag = DAG(name="three_step_native")
    dag.add(StepDefinition(name="step1", func=run_step1))
    dag.add(StepDefinition(name="step2", func=run_step2, depends_on=["step1"]))
    dag.add(StepDefinition(name="step3", func=run_step3, depends_on=["step2"]))

    async def capture_broadcast(_run_id: str, event: dict[str, Any]) -> None:
        events.append(event)

    eval_called = False

    async def fail_if_eval_called(*_args: Any, **_kwargs: Any) -> None:
        nonlocal eval_called
        eval_called = True

    runs_dir = tmp_path / "runs"
    test_logger = RunLogger(runs_dir=runs_dir)

    monkeypatch.setattr(execution, "run_logger", test_logger)
    monkeypatch.setattr(execution.websocket.manager, "broadcast", capture_broadcast)
    monkeypatch.setattr(execution, "_evaluate_and_score", fail_if_eval_called)

    # Patch WorkflowLoader.load inside _run_native_stream to return our real DAG.
    from agentic_v2.workflows import loader as wf_loader_mod

    monkeypatch.setattr(
        wf_loader_mod.WorkflowLoader,
        "load",
        lambda _self, _name: dag,
    )
    # Ensure real DAGExecutor is used.
    assert DAGExecutor is not None

    eval_req = SimpleNamespace(enabled=True)
    task = run_registry.submit(
        "native-cancel-run",
        "tenant-a",
        execution._run_and_evaluate(
            "three_step_native",
            "native-cancel-run",
            {},
            None,
            eval_req,
            None,
            None,
            adapter_name="native",
            tenant_id="tenant-a",
        ),
    )

    await asyncio.wait_for(step2_entered.wait(), timeout=2.0)
    assert run_registry.cancel("native-cancel-run", "tenant-a") == "accepted"
    await asyncio.wait_for(task, timeout=2.0)
    await asyncio.sleep(0)

    assert run_registry.get("native-cancel-run") is None
    assert step3_ran is False
    assert eval_called is False

    step2_ends = [
        e for e in events if e.get("type") == "step_end" and e.get("step") == "step2"
    ]
    assert len(step2_ends) == 1
    assert step2_ends[0]["status"] == "cancelled"

    wf_ends = [e for e in events if e.get("type") == "workflow_end"]
    assert len(wf_ends) == 1
    assert wf_ends[0]["status"] == "cancelled"
    assert wf_ends[0]["evaluation_enabled"] is False

    tenant_logger = test_logger.for_tenant("tenant-a")
    saved_path = tenant_logger.resolve_run_path("native-cancel-run")
    assert saved_path is not None
    saved = tenant_logger.load_run(saved_path)
    assert saved["status"] == "cancelled"
    steps_by_name = {s["step_name"]: s for s in saved["steps"]}
    assert steps_by_name["step1"]["status"] == "success"
    assert steps_by_name["step1"]["output"]["answer"] == "native-partial"
    assert steps_by_name["step2"]["status"] == "cancelled"
    assert steps_by_name["step3"]["status"] == "skipped"


@pytest.mark.asyncio
async def test_langchain_stream_cancellation_broadcasts_step_end_despite_observer_filters(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Per-step observer filters must not suppress terminal cancellation step_end broadcasts."""
    step2_entered = asyncio.Event()
    events: list[dict[str, Any]] = []

    class _CancellingLCRunner:
        async def astream(self, *_args: Any, **_kwargs: Any):
            yield {"step1": {"steps": {"step1": {"status": "success"}}}}
            yield {"step2": {"steps": {"step2": {"status": "running"}}}}
            step2_entered.set()
            await asyncio.Event().wait()

        def resolve_outputs(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            return {}

        def extract_metadata(self, *_args: Any, **_kwargs: Any) -> tuple[dict, dict]:
            return {}, {}

    async def capture_broadcast(_run_id: str, event: dict[str, Any]) -> None:
        events.append(event)

    wf_config = SimpleNamespace(
        name="observer_filtered_wf",
        steps=[
            SimpleNamespace(name="step1", observers=["scoring"]),
            SimpleNamespace(name="step2", observers=["scoring"]),
            SimpleNamespace(name="step3", observers=[]),
        ],
    )

    test_logger = RunLogger(runs_dir=tmp_path / "runs")
    monkeypatch.setattr(execution, "_get_lc_runner", lambda: _CancellingLCRunner())
    monkeypatch.setattr(execution, "run_logger", test_logger)
    monkeypatch.setattr(execution, "load_workflow_config", lambda _name: wf_config)
    monkeypatch.setattr(execution.websocket.manager, "broadcast", capture_broadcast)

    task = run_registry.submit(
        "obs-cancel-run",
        "tenant-a",
        execution._run_and_evaluate(
            "observer_filtered_wf",
            "obs-cancel-run",
            {},
            wf_config,
            None,
            None,
            None,
            adapter_name="langchain",
            tenant_id="tenant-a",
        ),
    )

    await asyncio.wait_for(step2_entered.wait(), timeout=2.0)
    assert run_registry.cancel("obs-cancel-run", "tenant-a") == "accepted"
    await asyncio.wait_for(task, timeout=2.0)

    wf_end_idx = next(
        i for i, e in enumerate(events) if e.get("type") == "workflow_end"
    )
    assert events[wf_end_idx]["status"] == "cancelled"

    step_ends_before_wf_end = [
        e for e in events[:wf_end_idx] if e.get("type") == "step_end"
    ]
    statuses_by_step = {e["step"]: e["status"] for e in step_ends_before_wf_end}
    assert statuses_by_step["step2"] == "cancelled"
    assert statuses_by_step["step3"] == "skipped"


@pytest.mark.asyncio
async def test_execute_run_reconciles_non_terminal_and_missing_steps_before_workflow_end_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_execute_run reconciles active/unstarted steps and emits step_end before workflow_end(cancelled)."""
    events: list[dict[str, Any]] = []
    now = datetime.now(UTC)

    partial_cancelled = WorkflowResult(
        workflow_id="reconcile-run",
        workflow_name="four_step_wf",
        steps=[
            StepResult(
                step_name="step1",
                status=StepStatus.SUCCESS,
                start_time=now,
                end_time=now,
            ),
            StepResult(
                step_name="step2",
                status=StepStatus.RUNNING,
                start_time=now,
            ),
            StepResult(
                step_name="step3",
                status=StepStatus.PENDING,
            ),
        ],
        overall_status=StepStatus.CANCELLED,
        start_time=now,
        end_time=now,
        metadata={"cancelled": True},
    )

    wf_config = SimpleNamespace(
        name="four_step_wf",
        steps=[
            SimpleNamespace(name="step1"),
            SimpleNamespace(name="step2"),
            SimpleNamespace(name="step3"),
            SimpleNamespace(name="step4"),
        ],
    )

    async def fake_stream_and_run(*_args: Any, **_kwargs: Any) -> WorkflowResult:
        return partial_cancelled

    async def capture_broadcast(_run_id: str, event: dict[str, Any]) -> None:
        events.append(event)

    monkeypatch.setattr(execution, "_stream_and_run", fake_stream_and_run)
    monkeypatch.setattr(execution, "load_workflow_config", lambda _name: wf_config)
    monkeypatch.setattr(execution.websocket.manager, "broadcast", capture_broadcast)

    result, degraded = await execution._execute_run(
        "four_step_wf",
        "reconcile-run",
        {},
        None,
        "langchain",
        "tenant-a",
        None,
        None,
    )

    assert degraded == []
    by_name = {s.step_name: s for s in result.steps}
    assert by_name["step1"].status == StepStatus.SUCCESS
    assert by_name["step2"].status == StepStatus.CANCELLED
    assert by_name["step3"].status == StepStatus.SKIPPED
    assert by_name["step4"].status == StepStatus.SKIPPED

    wf_end_idx = next(
        i for i, e in enumerate(events) if e.get("type") == "workflow_end"
    )
    assert events[wf_end_idx]["status"] == "cancelled"

    step_ends = [e for e in events[:wf_end_idx] if e.get("type") == "step_end"]
    assert [(e["step"], e["status"]) for e in step_ends] == [
        ("step2", "cancelled"),
        ("step3", "skipped"),
        ("step4", "skipped"),
    ]


# ---------------------------------------------------------------------------
# Lifespan shutdown draining test
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_lifespan_shutdown_cancels_active_runs() -> None:
    """Exiting FastAPI lifespan cancels and drains tracked run_registry tasks."""
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def long_run() -> None:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    app = create_app()
    async with lifespan(app):
        run_registry.submit("shutdown-run", "tenant-a", long_run())
        await asyncio.wait_for(started.wait(), timeout=2.0)
        assert "shutdown-run" in run_registry.active_run_ids()

    assert cancelled.is_set()
    assert run_registry.active_run_ids() == []
