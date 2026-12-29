"""Tests for dedicated server disk I/O thread pool and ADR-067 compliance."""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import json
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from agentic_v2.contracts import StepResult, StepStatus, WorkflowResult
from agentic_v2.core.tenant import TenantContext
from agentic_v2.governance.approval import (
    approval_context,
    evaluate_tool_approval,
    set_approval_provider,
)
from agentic_v2.server import _step_events, execution, io_pool, websocket
from agentic_v2.server.approval_queue import ApprovalQueue
from agentic_v2.server.routes import runs as runs_routes
from agentic_v2.workflows.run_logger import RunLogger
from tests._server_test_helpers import make_configured_app


@pytest.fixture(autouse=True)
def _clean_io_pool():
    """Ensure each test starts and ends with a clean I/O executor state."""
    io_pool.shutdown_io_executor(wait=True)
    yield
    io_pool.shutdown_io_executor(wait=True)


def _write_run_json(
    runs_dir: Path,
    filename: str,
    run_id: str,
    *,
    workflow_name: str = "code_review",
    status: str = "success",
    steps: list[dict[str, Any]] | None = None,
) -> Path:
    payload = {
        "run_id": run_id,
        "workflow_name": workflow_name,
        "status": status,
        "steps": steps or [],
        "extra": {},
    }
    path = runs_dir / filename
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class TestIoPoolLifecycleAndConfig:
    def test_lazy_init_and_shutdown_drains_tasks(self, monkeypatch) -> None:
        monkeypatch.setenv("AGENTIC_IO_POOL_MAX_WORKERS", "2")
        assert io_pool.is_io_executor_running() is False

        completed = threading.Event()
        started = threading.Event()
        release = threading.Event()
        worker_threads: list[threading.Thread] = []

        def _slow_io() -> str:
            worker_threads.append(threading.current_thread())
            started.set()
            release.wait(timeout=2.0)
            completed.set()
            return "done"

        executor = io_pool.get_io_executor()
        assert io_pool.is_io_executor_running() is True
        future = executor.submit(_slow_io)
        assert started.wait(timeout=1.0)

        # Shutdown in another thread with wait=True must wait for in-flight I/O.
        shutdown_done = threading.Event()

        def _do_shutdown() -> None:
            io_pool.shutdown_io_executor(wait=True)
            shutdown_done.set()

        t = threading.Thread(target=_do_shutdown, daemon=True)
        t.start()
        time.sleep(0.05)
        assert not shutdown_done.is_set()

        release.set()
        t.join(timeout=2.0)
        assert shutdown_done.is_set()
        assert completed.is_set()
        assert future.result(timeout=1.0) == "done"
        assert io_pool.is_io_executor_running() is False
        assert worker_threads[0].name.startswith("agentic-io")
        assert worker_threads[0].is_alive() is False

        # Subsequent call lazily recreates a fresh executor.
        fresh = io_pool.get_io_executor()
        assert fresh is not executor
        assert io_pool.is_io_executor_running() is True

    async def test_lifespan_shuts_down_io_executor_after_cancel_all(
        self, monkeypatch
    ) -> None:
        from agentic_v2.server import lifespan as lifespan_mod

        call_order: list[str] = []
        orig_cancel_all = lifespan_mod.run_registry.cancel_all
        orig_shutdown = io_pool.shutdown_io_executor

        async def _spy_cancel_all() -> None:
            call_order.append("cancel_all")
            await orig_cancel_all()

        def _spy_shutdown(*, wait: bool = True) -> None:
            call_order.append(f"shutdown_io_executor(wait={wait})")
            orig_shutdown(wait=wait)

        monkeypatch.setattr(lifespan_mod.run_registry, "cancel_all", _spy_cancel_all)
        monkeypatch.setattr(lifespan_mod, "shutdown_io_executor", _spy_shutdown)
        monkeypatch.setenv("AGENTIC_DEFAULT_ADAPTER", "native")

        app = make_configured_app()
        async with lifespan_mod.lifespan(app):
            await io_pool.run_blocking_io(lambda: "ok")
            assert io_pool.is_io_executor_running() is True

        assert io_pool.is_io_executor_running() is False
        assert call_order == ["cancel_all", "shutdown_io_executor(wait=True)"]

    @pytest.mark.parametrize(
        ("env_val", "expected"),
        [
            ("6", 6),
            ("1", 1),
            ("999", 32),
        ],
    )
    def test_resolve_max_workers_valid_and_clamped(
        self, monkeypatch, env_val: str, expected: int
    ) -> None:
        monkeypatch.setenv("AGENTIC_IO_POOL_MAX_WORKERS", env_val)
        assert io_pool.resolve_io_pool_max_workers() == expected

    @pytest.mark.parametrize("bad_val", ["0", "-4", "not-an-int"])
    def test_resolve_max_workers_invalid_falls_back(
        self, monkeypatch, bad_val: str
    ) -> None:
        monkeypatch.setenv("AGENTIC_IO_POOL_MAX_WORKERS", bad_val)
        resolved = io_pool.resolve_io_pool_max_workers()
        assert 4 <= resolved <= 8

    async def test_run_blocking_io_preserves_contextvars(self) -> None:
        marker: contextvars.ContextVar[str] = contextvars.ContextVar(
            "io_pool_test_marker", default="unset"
        )
        token = marker.set("tenant-xyz")
        try:
            seen_val, thread_name = await io_pool.run_blocking_io(
                lambda: (marker.get(), threading.current_thread().name)
            )
        finally:
            marker.reset(token)

        assert seen_val == "tenant-xyz"
        assert thread_name.startswith("agentic-io")

    def test_testclient_without_lifespan_works_lazily(
        self, monkeypatch, tmp_path
    ) -> None:
        _write_run_json(tmp_path, "run_lazy.json", "run-lazy-1")
        monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))

        assert io_pool.is_io_executor_running() is False
        # Plain TestClient(app) without context manager (no lifespan entry).
        client = TestClient(make_configured_app())
        resp = client.get("/api/runs")
        assert resp.status_code == 200
        assert len(resp.json()) == 1
        assert io_pool.is_io_executor_running() is True


class TestDedicatedExecutorDispatch:
    async def test_run_routes_dispatch_disk_io_to_dedicated_pool(
        self, monkeypatch, tmp_path
    ) -> None:
        _write_run_json(tmp_path, "20261228T100000Z_code_review_success.json", "run-1")
        base_logger = RunLogger(runs_dir=tmp_path)
        observed_threads: dict[str, str] = {}

        orig_list = base_logger.list_run_summaries
        orig_summary = base_logger.summary
        orig_load = base_logger.load_run
        orig_resolve = base_logger.resolve_run_path

        def _wrap_list(*args: Any, **kwargs: Any) -> Any:
            observed_threads["list_run_summaries"] = threading.current_thread().name
            return orig_list(*args, **kwargs)

        def _wrap_summary(*args: Any, **kwargs: Any) -> Any:
            observed_threads["summary"] = threading.current_thread().name
            return orig_summary(*args, **kwargs)

        def _wrap_load(*args: Any, **kwargs: Any) -> Any:
            observed_threads["load_run"] = threading.current_thread().name
            return orig_load(*args, **kwargs)

        def _wrap_resolve(*args: Any, **kwargs: Any) -> Any:
            observed_threads["resolve_run_path"] = threading.current_thread().name
            return orig_resolve(*args, **kwargs)

        monkeypatch.setattr(base_logger, "list_run_summaries", _wrap_list)
        monkeypatch.setattr(base_logger, "summary", _wrap_summary)
        monkeypatch.setattr(base_logger, "load_run", _wrap_load)
        monkeypatch.setattr(base_logger, "resolve_run_path", _wrap_resolve)
        monkeypatch.setattr(runs_routes, "_tenant_run_logger", lambda _t: base_logger)

        app = make_configured_app()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            r_list = await client.get("/api/runs")
            assert r_list.status_code == 200

            r_sum = await client.get("/api/runs/summary")
            assert r_sum.status_code == 200

            r_get = await client.get("/api/runs/run-1")
            assert r_get.status_code == 200

            r_eval = await client.get("/api/runs/run-1/evaluation")
            assert r_eval.status_code == 200

            r_cancel = await client.post("/api/runs/run-1/cancel")
            assert r_cancel.status_code == 409

        event_loop_thread = threading.current_thread().name
        for op_name, thread_name in observed_threads.items():
            assert thread_name != event_loop_thread, f"{op_name} ran on event loop"
            assert thread_name.startswith(
                "agentic-io"
            ), f"{op_name} ran on {thread_name!r}, expected agentic-io*"

    async def test_ensure_run_accessible_fast_path_and_persisted_offload(
        self, monkeypatch, tmp_path
    ) -> None:
        _write_run_json(tmp_path, "run_persisted.json", "run-persisted-1")
        base_logger = RunLogger(runs_dir=tmp_path)
        resolve_threads: list[str] = []
        orig_resolve = base_logger.resolve_run_path

        def _spy_resolve(identifier: str) -> Path | None:
            resolve_threads.append(threading.current_thread().name)
            return orig_resolve(identifier)

        monkeypatch.setattr(base_logger, "resolve_run_path", _spy_resolve)
        monkeypatch.setattr(runs_routes, "_tenant_run_logger", lambda _t: base_logger)

        tenant = TenantContext(tenant_id="default", source="default")

        # 1. Active in-memory run: returns immediately without touching I/O pool.
        websocket.manager._run_tenants["run-live-fast"] = "default"
        try:
            assert io_pool.is_io_executor_running() is False
            await runs_routes._ensure_run_accessible_no_pool("run-live-fast", tenant)
            assert resolve_threads == []
            assert io_pool.is_io_executor_running() is False
        finally:
            websocket.manager._run_tenants.pop("run-live-fast", None)

        # 2. Persisted run: offloads resolve_run_path to dedicated agentic-io pool.
        await runs_routes._ensure_run_accessible_no_pool("run-persisted-1", tenant)
        assert len(resolve_threads) == 1
        assert resolve_threads[0].startswith("agentic-io")

    async def test_step_event_materialization_offloads_and_preserves_order(
        self, monkeypatch, tmp_path
    ) -> None:
        monkeypatch.setattr(execution, "run_logger", RunLogger(runs_dir=tmp_path))
        materialize_threads: list[str] = []
        orig_materialize = execution._materialize_stream_payload

        def _spy_materialize(*args: Any, **kwargs: Any) -> Any:
            materialize_threads.append(threading.current_thread().name)
            return orig_materialize(*args, **kwargs)

        monkeypatch.setattr(execution, "_materialize_stream_payload", _spy_materialize)

        broadcasts: list[dict[str, Any]] = []

        async def _capture(run_id: str, event: dict[str, Any]) -> None:
            broadcasts.append(event)

        monkeypatch.setattr(websocket.manager, "broadcast", _capture)

        large_code = "def hello():\n" + ("    x = 1\n" * 600)
        common: dict[str, Any] = {
            "aggregated_state": {"steps": {}},
            "run_id": "run-stream-io",
            "tenant_id": "default",
            "now": datetime.now(UTC).isoformat(),
            "step_start_times": {},
            "last_status_by_step": {},
            "scoring_listener": None,
        }

        await _step_events._process_streamed_step(
            "generate_code",
            {"status": "running", "inputs": {"code": large_code}},
            **common,
        )
        await _step_events._process_streamed_step(
            "generate_code",
            {"status": "success", "outputs": {"code": large_code}, "duration_ms": 12},
            **common,
        )

        assert [e["type"] for e in broadcasts] == ["step_start", "step_end"]
        assert materialize_threads, "expected _materialize_stream_payload to be called"
        for tname in materialize_threads:
            assert tname.startswith("agentic-io")
        # Verify the artifact file was actually materialized on disk.
        artifact_info = broadcasts[1]["output"]["code"]
        assert isinstance(artifact_info, dict)
        assert Path(artifact_info["artifact_path"]).exists()

    async def test_execution_run_logger_log_offloads_to_dedicated_pool(
        self, monkeypatch, tmp_path
    ) -> None:
        base_logger = RunLogger(runs_dir=tmp_path)
        log_threads: list[str] = []
        orig_log = base_logger.log

        def _spy_log(*args: Any, **kwargs: Any) -> Any:
            log_threads.append(threading.current_thread().name)
            return orig_log(*args, **kwargs)

        monkeypatch.setattr(base_logger, "log", _spy_log)
        monkeypatch.setattr(base_logger, "for_tenant", lambda _tid: base_logger)
        monkeypatch.setattr(execution, "run_logger", base_logger)
        monkeypatch.setattr(websocket.manager, "broadcast", AsyncMock())

        wf_result = WorkflowResult(
            workflow_id="wf-io-test",
            workflow_name="wf_io_test",
            overall_status=StepStatus.SUCCESS,
            steps=[
                StepResult(
                    step_name="step_1",
                    status=StepStatus.SUCCESS,
                    output_data={"ok": True},
                )
            ],
        )

        async def _fake_run_via_native(*args: Any, **kwargs: Any) -> WorkflowResult:
            return wf_result

        monkeypatch.setattr(execution, "_run_via_native_adapter", _fake_run_via_native)

        await execution._run_and_evaluate(
            adapter_name="native",
            workflow_name="wf_io_test",
            run_id="run-log-offload",
            workflow_inputs={"k": "v"},
            workflow_def=None,
            evaluation=None,
            dataset_meta=None,
            dataset_sample=None,
            tenant_id="default",
        )

        assert len(log_threads) == 1
        assert log_threads[0].startswith("agentic-io")


class TestAdr067DefaultPoolSaturation:
    async def test_runs_and_approval_routes_succeed_when_default_pool_saturated(
        self, monkeypatch, tmp_path
    ) -> None:
        """Saturate the default asyncio.to_thread pool and verify ADR-067 compliance."""
        _write_run_json(
            tmp_path,
            "20261228T100000Z_code_review_success.json",
            "run-persisted-sat",
        )
        monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))

        loop = asyncio.get_running_loop()
        # Install a small bounded default executor so we can saturate 100% of it
        # deterministically without spawning dozens of threads.
        small_default_pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=2, thread_name_prefix="default-test-pool"
        )
        prev_default_executor = getattr(loop, "_default_executor", None)
        loop.set_default_executor(small_default_pool)

        release_default = threading.Event()
        entered_count = 0
        all_entered = threading.Event()
        count_lock = threading.Lock()

        def _hog_default_worker() -> None:
            nonlocal entered_count
            with count_lock:
                entered_count += 1
                if entered_count == 2:
                    all_entered.set()
            release_default.wait(timeout=10.0)

        hogs = [
            asyncio.create_task(asyncio.to_thread(_hog_default_worker))
            for _ in range(2)
        ]

        # Set up an active ApprovalQueue with a pending approval on an active run.
        app = make_configured_app()
        approval_queue = ApprovalQueue(
            loop=loop,
            max_pending=4,
            broadcast_fn=AsyncMock(),
        )
        app.state.approval_queue = approval_queue
        set_approval_provider(approval_queue)
        websocket.manager._run_tenants["run-live-approval"] = "default"

        class _GatedTool:
            name = "file_write"
            requires_approval = True

        async def _wait_for_approval() -> Any:
            with approval_context(
                run_id="run-live-approval", step_name="edit", tenant_id="default"
            ):
                return await evaluate_tool_approval(
                    tool=_GatedTool(),
                    tool_name="file_write",
                    tool_args={"path": "a.py"},
                    call_id="c1",
                    agent_or_step=None,
                )

        gate_task = asyncio.create_task(_wait_for_approval())

        try:
            # Wait until both workers in the default pool are occupied.
            for _ in range(100):
                if all_entered.is_set() and approval_queue.list_pending(
                    "run-live-approval"
                ):
                    break
                await asyncio.sleep(0.01)
            assert all_entered.is_set(), "default pool workers did not saturate"

            pending = approval_queue.list_pending("run-live-approval")
            assert len(pending) == 1
            approval_id = pending[0]["approval_id"]

            # Confirm default asyncio.to_thread is truly blocked right now.
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(
                    asyncio.to_thread(lambda: "blocked"), timeout=0.05
                )

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                r_list, r_summary, r_get, r_approvals_live, r_approvals_persisted = (
                    await asyncio.wait_for(
                        asyncio.gather(
                            client.get("/api/runs"),
                            client.get("/api/runs/summary"),
                            client.get("/api/runs/run-persisted-sat"),
                            client.get("/api/runs/run-live-approval/approvals"),
                            client.get("/api/runs/run-persisted-sat/approvals"),
                        ),
                        timeout=2.0,
                    )
                )
                assert r_list.status_code == 200
                assert r_summary.status_code == 200
                assert r_get.status_code == 200
                assert r_approvals_live.status_code == 200
                assert len(r_approvals_live.json()["approvals"]) == 1
                assert r_approvals_persisted.status_code == 200

                r_decide = await asyncio.wait_for(
                    client.post(
                        f"/api/runs/run-live-approval/approvals/{approval_id}",
                        json={"decision": "approved"},
                    ),
                    timeout=2.0,
                )
                assert r_decide.status_code == 200
                assert r_decide.json()["decision"] == "approved"

            outcome = await asyncio.wait_for(gate_task, timeout=2.0)
            assert outcome.allowed is True
        finally:
            release_default.set()
            await asyncio.gather(*hogs, return_exceptions=True)
            if not gate_task.done():
                gate_task.cancel()
                await asyncio.gather(gate_task, return_exceptions=True)
            websocket.manager._run_tenants.pop("run-live-approval", None)
            set_approval_provider(None)
            app.state.approval_queue = None
            small_default_pool.shutdown(wait=True)
            loop._default_executor = prev_default_executor  # type: ignore[attr-defined]


class TestEventLoopResponsiveness:
    async def test_event_loop_tick_lag_stays_low_during_disk_io(
        self, monkeypatch, tmp_path
    ) -> None:
        """Verify event-loop heartbeat ticks are not stalled by slow run disk I/O."""
        for idx in range(15):
            _write_run_json(
                tmp_path,
                f"20261228T10{idx:04d}Z_code_review_success.json",
                f"run-bench-{idx}",
            )

        base_logger = RunLogger(runs_dir=tmp_path)
        orig_list = base_logger.list_run_summaries
        orig_load = base_logger.load_run
        orig_log = base_logger.log

        # Inject 80ms simulated slow disk I/O to amplify any event-loop stall.
        def _slow_list(*args: Any, **kwargs: Any) -> Any:
            time.sleep(0.08)
            return orig_list(*args, **kwargs)

        def _slow_load(*args: Any, **kwargs: Any) -> Any:
            time.sleep(0.08)
            return orig_load(*args, **kwargs)

        def _slow_log(*args: Any, **kwargs: Any) -> Any:
            time.sleep(0.08)
            return orig_log(*args, **kwargs)

        monkeypatch.setattr(base_logger, "list_run_summaries", _slow_list)
        monkeypatch.setattr(base_logger, "load_run", _slow_load)
        monkeypatch.setattr(base_logger, "log", _slow_log)
        monkeypatch.setattr(runs_routes, "_tenant_run_logger", lambda _t: base_logger)
        monkeypatch.setattr(execution, "run_logger", base_logger)
        monkeypatch.setattr(websocket.manager, "broadcast", AsyncMock())

        app = make_configured_app()
        transport = httpx.ASGITransport(app=app)
        large_code = "def f():\n" + ("    return 1\n" * 500)
        wf_result = WorkflowResult(
            workflow_id="wf-bench",
            workflow_name="wf_bench",
            overall_status=StepStatus.SUCCESS,
            steps=[],
        )

        # Warm up the I/O executor and ASGI middleware stack before measuring lag.
        await io_pool.run_blocking_io(lambda: None)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            await client.get("/api/runs/summary")

            max_lag_ms = 0.0
            stop_heartbeat = asyncio.Event()

            async def _heartbeat() -> None:
                nonlocal max_lag_ms
                interval = 0.005
                while not stop_heartbeat.is_set():
                    t0 = time.perf_counter()
                    await asyncio.sleep(interval)
                    lag_ms = max(0.0, (time.perf_counter() - t0 - interval) * 1000.0)
                    if lag_ms > max_lag_ms:
                        max_lag_ms = lag_ms

            hb_task = asyncio.create_task(_heartbeat())
            try:
                await asyncio.gather(
                    client.get("/api/runs"),
                    client.get("/api/runs/run-bench-0"),
                    _step_events._process_streamed_step(
                        "code_gen",
                        {
                            "status": "success",
                            "outputs": {"code": large_code},
                            "duration_ms": 5,
                        },
                        aggregated_state={"steps": {}},
                        run_id="run-bench-stream",
                        tenant_id="default",
                        now=datetime.now(UTC).isoformat(),
                        step_start_times={},
                        last_status_by_step={},
                        scoring_listener=None,
                    ),
                    io_pool.run_blocking_io(base_logger.log, wf_result),
                )
            finally:
                stop_heartbeat.set()
                await hb_task

        # Each slow operation slept 80ms (240ms+ combined if synchronous).
        # Offloaded onto the dedicated I/O pool, event-loop lag stays well below 40ms.
        assert max_lag_ms < 40.0, f"Event loop stalled for {max_lag_ms:.1f}ms"
