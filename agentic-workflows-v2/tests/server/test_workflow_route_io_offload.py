"""Regression tests verifying workflow route I/O offloads to the dedicated I/O pool.

Verifies:
* All blocking filesystem, YAML, JSON, settings, and dataset helpers called from
  ``async def`` routes in ``agentic_v2.server.routes.workflows`` run on
  ``agentic-io*`` worker threads via ``run_blocking_io`` (ADR-067).
* Event-loop-owned operations (``bind_run_tenant``, ``run_registry.submit``,
  ``load_workflow_config.cache_clear``, ``invalidate_compiled_workflow``) remain
  inline on the asyncio event loop thread.
* Simulated slow disk or dataset I/O inside ``run_workflow``,
  ``replay_workflow_step``, and workflow CRUD/editor routes does not stall
  concurrent ``GET /api/health`` requests on the same event loop.
* Workflow routes remain responsive even when the default ``asyncio.to_thread``
  executor is completely saturated.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from agentic_v2.langchain import config as workflow_config
from agentic_v2.langchain.config import (
    WorkflowConfig,
    load_workflow_config,
    validate_workflow_document,
)
from agentic_v2.server import io_pool, websocket
from agentic_v2.server.routes import workflows as workflows_route
from tests._server_test_helpers import make_configured_app


@pytest.fixture(autouse=True)
def _clean_io_pool() -> Any:
    """Ensure each test starts and ends with a clean I/O executor state."""
    io_pool.shutdown_io_executor(wait=True)
    yield
    io_pool.shutdown_io_executor(wait=True)


def _sample_workflow_doc(name: str = "demo_wf") -> dict[str, Any]:
    return {
        "name": name,
        "description": "Demo workflow for I/O offload tests",
        "version": "1.0",
        "inputs": {
            "prompt": {
                "type": "string",
                "description": "Input prompt",
                "required": False,
                "default": "hello",
            }
        },
        "steps": [
            {
                "name": "step_one",
                "agent": "tier0_echo",
                "description": "Echo input",
                "inputs": {"text": "${inputs.prompt}"},
                "outputs": {"result": "out"},
            }
        ],
        "outputs": {"result": {"from": "${steps.step_one.outputs.result}"}},
    }


def _sample_workflow_config(name: str = "demo_wf") -> WorkflowConfig:
    return validate_workflow_document(_sample_workflow_doc(name), expected_name=name)


async def _noop_audit(*_args: Any, **_kwargs: Any) -> None:
    return None


def _patch_run_submission_stubs(
    monkeypatch: pytest.MonkeyPatch,
    *,
    recorded_threads: dict[str, str] | None = None,
) -> list[str]:
    """Stub adapter lookup, audit, and background task submission for run tests."""
    submitted_run_ids: list[str] = []
    registry = SimpleNamespace(
        get_adapter=lambda _name: object(),
        list_adapters=lambda: ["native", "langchain"],
    )
    monkeypatch.setattr("agentic_v2.adapters.get_registry", lambda: registry)
    monkeypatch.setattr(workflows_route, "_require_langchain_runtime", lambda: None)
    monkeypatch.setattr(workflows_route, "audit_request_event", _noop_audit)

    orig_bind = websocket.manager.bind_run_tenant

    def _spy_bind(run_id: str, tenant_id: str) -> bool:
        if recorded_threads is not None:
            recorded_threads["bind_run_tenant"] = threading.current_thread().name
        return orig_bind(run_id, tenant_id)

    def _stub_submit(run_id: str, tenant_id: str, coro: Any) -> None:
        if recorded_threads is not None:
            recorded_threads["run_registry.submit"] = threading.current_thread().name
        submitted_run_ids.append(run_id)
        if asyncio.iscoroutine(coro):
            coro.close()

    monkeypatch.setattr(websocket.manager, "bind_run_tenant", _spy_bind)
    monkeypatch.setattr(workflows_route.run_registry, "submit", _stub_submit)
    monkeypatch.setattr(workflows_route.run_registry, "get", lambda _rid: None)
    return submitted_run_ids


async def _measure_concurrent_health_latencies(
    client: httpx.AsyncClient,
    slow_coro: Any,
    entered: threading.Event,
    *,
    probes: int = 3,
) -> tuple[httpx.Response, list[float], float, int]:
    """Run ``slow_coro`` concurrently with ``GET /api/health`` probes and a heartbeat.

    Returns ``(slow_response, health_latencies, max_tick_lag_s, in_flight_probes)``.
    If ``slow_coro`` blocks the event loop synchronously, the heartbeat observes a
    large tick lag and zero ``/api/health`` probes complete while ``slow_task`` is
    still running.
    """
    max_tick_lag_s = 0.0
    stop_heartbeat = asyncio.Event()

    async def _heartbeat() -> None:
        nonlocal max_tick_lag_s
        interval = 0.01
        while not stop_heartbeat.is_set():
            t0 = time.perf_counter()
            await asyncio.sleep(interval)
            lag = max(0.0, time.perf_counter() - t0 - interval)
            if lag > max_tick_lag_s:
                max_tick_lag_s = lag

    hb_task = asyncio.create_task(_heartbeat())
    slow_task = asyncio.create_task(slow_coro)
    try:
        # Yield until the slow blocking helper has actually started executing.
        for _ in range(200):
            if entered.is_set() or slow_task.done():
                break
            await asyncio.sleep(0.005)

        latencies: list[float] = []
        in_flight_probes = 0
        for _ in range(probes):
            t0 = time.perf_counter()
            health_resp = await client.get("/api/health")
            latencies.append(time.perf_counter() - t0)
            assert health_resp.status_code == 200
            if not slow_task.done():
                in_flight_probes += 1
            await asyncio.sleep(0.01)

        resp = await slow_task
    finally:
        stop_heartbeat.set()
        await hb_task

    return resp, latencies, max_tick_lag_s, in_flight_probes


class TestWorkflowRouteDedicatedIoPoolDispatch:
    async def test_crud_and_editor_routes_dispatch_to_agentic_io_pool(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """All six CRUD/editor routes offload disk/YAML I/O to agentic-io* threads."""
        event_loop_thread = threading.current_thread().name
        observed_offloaded: dict[str, list[str]] = {}
        observed_inline: dict[str, list[str]] = {}

        wf_doc = _sample_workflow_doc("io_test_wf")
        wf_cfg = _sample_workflow_config("io_test_wf")
        wf_path = tmp_path / "io_test_wf.yaml"
        wf_yaml = "name: io_test_wf\nsteps: []\n"

        def _rec(bucket: dict[str, list[str]], key: str) -> None:
            bucket.setdefault(key, []).append(threading.current_thread().name)

        def _list_workflows() -> list[str]:
            _rec(observed_offloaded, "lc_list_workflows")
            return ["io_test_wf"]

        def _get_workflow_path(name: str, *, must_exist: bool = True) -> Path:
            _rec(observed_offloaded, f"get_workflow_path(must_exist={must_exist})")
            if must_exist:
                raise FileNotFoundError(name)
            return wf_path

        def _save_workflow_document(
            name: str, document: dict[str, Any]
        ) -> tuple[Path, dict[str, Any], WorkflowConfig, str]:
            _rec(observed_offloaded, "save_workflow_document")
            return wf_path, document, wf_cfg, wf_yaml

        def _load_workflow_document(
            name: str,
        ) -> tuple[Path, dict[str, Any], str]:
            _rec(observed_offloaded, "load_workflow_document")
            return wf_path, wf_doc, wf_yaml

        class _LoadConfigSpy:
            def __call__(self, name: str) -> WorkflowConfig:
                _rec(observed_offloaded, "load_workflow_config")
                return wf_cfg

            def cache_clear(self) -> None:
                _rec(observed_inline, "load_workflow_config.cache_clear")

        def _invalidate_spy(name: str) -> None:
            _rec(observed_inline, "invalidate_compiled_workflow")

        monkeypatch.setattr(workflows_route, "lc_list_workflows", _list_workflows)
        monkeypatch.setattr(workflows_route, "get_workflow_path", _get_workflow_path)
        monkeypatch.setattr(
            workflows_route, "save_workflow_document", _save_workflow_document
        )
        monkeypatch.setattr(
            workflows_route, "load_workflow_document", _load_workflow_document
        )
        monkeypatch.setattr(workflows_route, "load_workflow_config", _LoadConfigSpy())
        monkeypatch.setattr(
            workflows_route, "invalidate_compiled_workflow", _invalidate_spy
        )

        app = make_configured_app()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            r_list = await client.get("/api/workflows")
            assert r_list.status_code == 200

            r_create = await client.post(
                "/api/workflows",
                json={"name": "io_test_wf", "document": wf_doc},
            )
            assert r_create.status_code == 201

            r_dag = await client.get("/api/workflows/io_test_wf/dag")
            assert r_dag.status_code == 200

            r_cap = await client.get("/api/workflows/io_test_wf/capabilities")
            assert r_cap.status_code == 200

            r_edit_get = await client.get("/api/workflows/io_test_wf/editor")
            assert r_edit_get.status_code == 200

            r_edit_put = await client.put(
                "/api/workflows/io_test_wf",
                json={"document": wf_doc},
            )
            assert r_edit_put.status_code == 200

        expected_offloaded = {
            "lc_list_workflows",
            "get_workflow_path(must_exist=False)",
            "get_workflow_path(must_exist=True)",
            "save_workflow_document",
            "load_workflow_config",
            "load_workflow_document",
        }
        assert expected_offloaded <= set(observed_offloaded.keys())
        for op_name, thread_names in observed_offloaded.items():
            for tname in thread_names:
                assert tname != event_loop_thread, f"{op_name} ran on event loop"
                assert tname.startswith(
                    "agentic-io"
                ), f"{op_name} ran on {tname!r}, expected agentic-io*"

        assert set(observed_inline.keys()) == {
            "load_workflow_config.cache_clear",
            "invalidate_compiled_workflow",
        }
        for op_name, thread_names in observed_inline.items():
            assert len(thread_names) == 2  # create_workflow + save_workflow_editor
            for tname in thread_names:
                assert (
                    tname == event_loop_thread
                ), f"{op_name} should stay inline on event loop, got {tname!r}"

    async def test_run_workflow_dispatches_blocking_helpers_to_agentic_io_pool(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """POST /api/run offloads config, model pack, and input prep to agentic-io*."""
        event_loop_thread = threading.current_thread().name
        observed_offloaded: dict[str, str] = {}
        observed_inline: dict[str, str] = {}
        wf_cfg = _sample_workflow_config("run_io_wf")

        submitted = _patch_run_submission_stubs(
            monkeypatch, recorded_threads=observed_inline
        )

        def _spy_load(name: str) -> WorkflowConfig:
            observed_offloaded["_load_run_workflow"] = threading.current_thread().name
            return wf_cfg

        def _spy_pack(*_args: Any, **_kwargs: Any) -> tuple[Any, str]:
            observed_offloaded["_resolve_run_model_pack"] = (
                threading.current_thread().name
            )
            return None, "default"

        def _spy_prepare(
            *_args: Any, **_kwargs: Any
        ) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
            observed_offloaded["_prepare_run_inputs"] = threading.current_thread().name
            return {"prompt": "hi"}, None, None

        monkeypatch.setattr(workflows_route, "_load_run_workflow", _spy_load)
        monkeypatch.setattr(workflows_route, "_resolve_run_model_pack", _spy_pack)
        monkeypatch.setattr(workflows_route, "_prepare_run_inputs", _spy_prepare)

        app = make_configured_app()
        transport = httpx.ASGITransport(app=app)
        run_id = "run-io-dispatch-1"
        try:
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                resp = await client.post(
                    "/api/run",
                    json={
                        "workflow": "run_io_wf",
                        "run_id": run_id,
                        "input_data": {"prompt": "hi"},
                        "adapter": "native",
                    },
                )
            assert resp.status_code == 200, resp.text
            assert submitted == [run_id]
        finally:
            websocket.manager._run_tenants.pop(run_id, None)

        assert set(observed_offloaded.keys()) == {
            "_load_run_workflow",
            "_resolve_run_model_pack",
            "_prepare_run_inputs",
        }
        for op_name, tname in observed_offloaded.items():
            assert tname != event_loop_thread, f"{op_name} ran on event loop"
            assert tname.startswith(
                "agentic-io"
            ), f"{op_name} ran on {tname!r}, expected agentic-io*"

        assert observed_inline["bind_run_tenant"] == event_loop_thread
        assert observed_inline["run_registry.submit"] == event_loop_thread

    async def test_replay_workflow_step_dispatches_blocking_helpers_to_agentic_io_pool(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Step replay offloads config, hydration, file check, and model pack."""
        event_loop_thread = threading.current_thread().name
        observed_offloaded: dict[str, str] = {}
        observed_inline: dict[str, str] = {}
        wf_cfg = _sample_workflow_config("replay_io_wf")

        submitted = _patch_run_submission_stubs(
            monkeypatch, recorded_threads=observed_inline
        )

        def _spy_load(name: str) -> WorkflowConfig:
            observed_offloaded["_load_run_workflow"] = threading.current_thread().name
            return wf_cfg

        def _spy_hydrate(
            *_args: Any, **_kwargs: Any
        ) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
            observed_offloaded["_hydrate_step_replay_seed"] = (
                threading.current_thread().name
            )
            return {"prompt": "hi"}, {}

        def _spy_reject(*_args: Any, **_kwargs: Any) -> None:
            observed_offloaded["_reject_files_outside_base"] = (
                threading.current_thread().name
            )

        def _spy_pack(*_args: Any, **_kwargs: Any) -> tuple[Any, str]:
            observed_offloaded["_resolve_run_model_pack"] = (
                threading.current_thread().name
            )
            return None, "default"

        monkeypatch.setattr(workflows_route, "_load_run_workflow", _spy_load)
        monkeypatch.setattr(workflows_route, "_hydrate_step_replay_seed", _spy_hydrate)
        monkeypatch.setattr(workflows_route, "_reject_files_outside_base", _spy_reject)
        monkeypatch.setattr(workflows_route, "_resolve_run_model_pack", _spy_pack)

        app = make_configured_app()
        transport = httpx.ASGITransport(app=app)
        run_id = "replay-io-dispatch-1"
        try:
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                resp = await client.post(
                    "/api/workflows/replay_io_wf/steps/step_one/replay",
                    json={"run_id": run_id, "workflow_inputs": {"prompt": "hi"}},
                )
            assert resp.status_code == 200, resp.text
            assert submitted == [run_id]
        finally:
            websocket.manager._run_tenants.pop(run_id, None)

        assert set(observed_offloaded.keys()) == {
            "_load_run_workflow",
            "_hydrate_step_replay_seed",
            "_reject_files_outside_base",
            "_resolve_run_model_pack",
        }
        for op_name, tname in observed_offloaded.items():
            assert tname != event_loop_thread, f"{op_name} ran on event loop"
            assert tname.startswith(
                "agentic-io"
            ), f"{op_name} ran on {tname!r}, expected agentic-io*"

        assert observed_inline["bind_run_tenant"] == event_loop_thread
        assert observed_inline["run_registry.submit"] == event_loop_thread


class TestWorkflowRouteEventLoopResponsiveness:
    async def test_run_workflow_slow_dataset_prep_does_not_block_health(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Slow dataset resolution in POST /api/run must not stall GET /api/health."""
        wf_cfg = _sample_workflow_config("slow_run_wf")
        _patch_run_submission_stubs(monkeypatch)
        monkeypatch.setattr(workflows_route, "_load_run_workflow", lambda _n: wf_cfg)
        monkeypatch.setattr(
            workflows_route,
            "_resolve_run_model_pack",
            lambda *_a, **_kw: (None, "default"),
        )
        monkeypatch.setattr(
            workflows_route, "tenant_dataset_dir", lambda _tid: tmp_path
        )

        entered = threading.Event()
        sleep_seconds = 0.35

        def _slow_resolve_eval(
            *_args: Any, **_kwargs: Any
        ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
            entered.set()
            time.sleep(sleep_seconds)
            return {"prompt": "from-dataset"}, {"prompt": "from-dataset"}, {"id": "ds"}

        monkeypatch.setattr(
            workflows_route, "_resolve_evaluation_inputs", _slow_resolve_eval
        )

        app = make_configured_app()
        transport = httpx.ASGITransport(app=app)
        run_id = "run-slow-eval-1"
        try:
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                # Warm up the ASGI stack and I/O pool before measuring latency.
                await client.get("/api/health")
                resp, latencies, max_tick_lag_s, in_flight_probes = (
                    await _measure_concurrent_health_latencies(
                        client,
                        client.post(
                            "/api/run",
                            json={
                                "workflow": "slow_run_wf",
                                "run_id": run_id,
                                "input_data": {},
                                "adapter": "native",
                                "evaluation": {
                                    "enabled": True,
                                    "dataset_source": "repository",
                                    "dataset_id": "ds",
                                },
                            },
                        ),
                        entered,
                    )
                )
            assert resp.status_code == 200, resp.text
        finally:
            websocket.manager._run_tenants.pop(run_id, None)

        assert entered.is_set()
        assert (
            in_flight_probes >= 1
        ), "/api/health never ran concurrently with POST /api/run"
        assert (
            max_tick_lag_s < 0.18
        ), f"Event loop stalled during POST /api/run: {max_tick_lag_s:.3f}s"
        assert (
            max(latencies) < 0.18
        ), f"/api/health stalled during POST /api/run: {latencies}"

    async def test_replay_workflow_step_slow_hydration_does_not_block_health(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Slow historical run hydration in step replay must not stall GET /api/health."""
        wf_cfg = _sample_workflow_config("slow_replay_wf")
        _patch_run_submission_stubs(monkeypatch)
        monkeypatch.setattr(workflows_route, "_load_run_workflow", lambda _n: wf_cfg)
        monkeypatch.setattr(
            workflows_route, "_reject_files_outside_base", lambda *_a, **_kw: None
        )
        monkeypatch.setattr(
            workflows_route,
            "_resolve_run_model_pack",
            lambda *_a, **_kw: (None, "default"),
        )

        entered = threading.Event()
        sleep_seconds = 0.35

        def _slow_hydrate(
            *_args: Any, **_kwargs: Any
        ) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
            entered.set()
            time.sleep(sleep_seconds)
            return {"prompt": "hydrated"}, {}

        monkeypatch.setattr(workflows_route, "_hydrate_step_replay_seed", _slow_hydrate)

        app = make_configured_app()
        transport = httpx.ASGITransport(app=app)
        run_id = "replay-slow-hydrate-1"
        try:
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                await client.get("/api/health")
                resp, latencies, max_tick_lag_s, in_flight_probes = (
                    await _measure_concurrent_health_latencies(
                        client,
                        client.post(
                            "/api/workflows/slow_replay_wf/steps/step_one/replay",
                            json={"run_id": run_id, "source_run_id": "hist-1"},
                        ),
                        entered,
                    )
                )
            assert resp.status_code == 200, resp.text
        finally:
            websocket.manager._run_tenants.pop(run_id, None)

        assert entered.is_set()
        assert (
            in_flight_probes >= 1
        ), "/api/health never ran concurrently with step replay"
        assert (
            max_tick_lag_s < 0.18
        ), f"Event loop stalled during step replay: {max_tick_lag_s:.3f}s"
        assert (
            max(latencies) < 0.18
        ), f"/api/health stalled during step replay: {latencies}"

    @pytest.mark.parametrize(
        "route_case",
        [
            "list_workflows",
            "create_workflow",
            "get_workflow_dag",
            "get_workflow_capabilities",
            "get_workflow_editor",
            "save_workflow_editor",
        ],
    )
    async def test_crud_and_editor_slow_disk_io_does_not_block_health(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        route_case: str,
    ) -> None:
        """Slow disk/YAML I/O in CRUD and editor routes must not stall GET /api/health."""
        wf_doc = _sample_workflow_doc("slow_editor_wf")
        wf_cfg = _sample_workflow_config("slow_editor_wf")
        wf_path = tmp_path / "slow_editor_wf.yaml"
        wf_yaml = "name: slow_editor_wf\nsteps: []\n"

        entered = threading.Event()
        sleep_seconds = 0.35

        def _slow_list() -> list[str]:
            entered.set()
            time.sleep(sleep_seconds)
            return ["slow_editor_wf"]

        def _slow_load_cfg(_name: str) -> WorkflowConfig:
            entered.set()
            time.sleep(sleep_seconds)
            return wf_cfg

        def _slow_load_doc(_name: str) -> tuple[Path, dict[str, Any], str]:
            entered.set()
            time.sleep(sleep_seconds)
            return wf_path, wf_doc, wf_yaml

        def _slow_save_doc(
            _name: str, document: dict[str, Any]
        ) -> tuple[Path, dict[str, Any], WorkflowConfig, str]:
            entered.set()
            time.sleep(sleep_seconds)
            return wf_path, document, wf_cfg, wf_yaml

        def _get_path(name: str, *, must_exist: bool = True) -> Path:
            if must_exist:
                raise FileNotFoundError(name)
            return wf_path

        monkeypatch.setattr(workflows_route, "lc_list_workflows", _slow_list)
        monkeypatch.setattr(workflows_route, "get_workflow_path", _get_path)
        monkeypatch.setattr(workflows_route, "save_workflow_document", _slow_save_doc)
        monkeypatch.setattr(workflows_route, "load_workflow_document", _slow_load_doc)
        if route_case in ("get_workflow_dag", "get_workflow_capabilities"):
            monkeypatch.setattr(workflows_route, "load_workflow_config", _slow_load_cfg)
        else:
            monkeypatch.setattr(
                workflows_route, "load_workflow_config", load_workflow_config
            )
        monkeypatch.setattr(
            workflows_route, "invalidate_compiled_workflow", lambda _name: None
        )

        app = make_configured_app()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            await client.get("/api/health")
            if route_case == "list_workflows":
                coro = client.get("/api/workflows")
                expected_status = 200
            elif route_case == "create_workflow":
                coro = client.post(
                    "/api/workflows",
                    json={"name": "slow_editor_wf", "document": wf_doc},
                )
                expected_status = 201
            elif route_case == "get_workflow_dag":
                coro = client.get("/api/workflows/slow_editor_wf/dag")
                expected_status = 200
            elif route_case == "get_workflow_capabilities":
                coro = client.get("/api/workflows/slow_editor_wf/capabilities")
                expected_status = 200
            elif route_case == "get_workflow_editor":
                coro = client.get("/api/workflows/slow_editor_wf/editor")
                expected_status = 200
            else:
                coro = client.put(
                    "/api/workflows/slow_editor_wf",
                    json={"document": wf_doc},
                )
                expected_status = 200

            resp, latencies, max_tick_lag_s, in_flight_probes = (
                await _measure_concurrent_health_latencies(client, coro, entered)
            )

        assert resp.status_code == expected_status, resp.text
        assert entered.is_set()
        assert (
            in_flight_probes >= 1
        ), f"/api/health never ran concurrently with {route_case}"
        assert (
            max_tick_lag_s < 0.18
        ), f"Event loop stalled during {route_case}: {max_tick_lag_s:.3f}s"
        assert (
            max(latencies) < 0.18
        ), f"/api/health stalled during {route_case}: {latencies}"


class TestWorkflowRoutesAdr067DefaultPoolSaturation:
    async def test_workflow_routes_succeed_when_default_pool_saturated(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Workflow routes must stay responsive when asyncio.to_thread is saturated."""
        wf_doc = _sample_workflow_doc("sat_wf")
        wf_cfg = _sample_workflow_config("sat_wf")
        wf_path = tmp_path / "sat_wf.yaml"
        wf_yaml = "name: sat_wf\nsteps: []\n"

        _patch_run_submission_stubs(monkeypatch)
        monkeypatch.setattr(workflows_route, "lc_list_workflows", lambda: ["sat_wf"])
        monkeypatch.setattr(workflows_route, "load_workflow_config", lambda _n: wf_cfg)
        monkeypatch.setattr(
            workflows_route,
            "load_workflow_document",
            lambda _n: (wf_path, wf_doc, wf_yaml),
        )
        monkeypatch.setattr(workflows_route, "_load_run_workflow", lambda _n: wf_cfg)
        monkeypatch.setattr(
            workflows_route,
            "_resolve_run_model_pack",
            lambda *_a, **_kw: (None, "default"),
        )
        monkeypatch.setattr(
            workflows_route,
            "_prepare_run_inputs",
            lambda *_a, **_kw: ({"prompt": "hi"}, None, None),
        )

        loop = asyncio.get_running_loop()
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

        app = make_configured_app()
        run_id = "run-sat-wf-1"
        try:
            for _ in range(100):
                if all_entered.is_set():
                    break
                await asyncio.sleep(0.01)
            assert all_entered.is_set(), "default pool workers did not saturate"

            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(
                    asyncio.to_thread(lambda: "blocked"), timeout=0.05
                )

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                r_list, r_dag, r_editor, r_run = await asyncio.wait_for(
                    asyncio.gather(
                        client.get("/api/workflows"),
                        client.get("/api/workflows/sat_wf/dag"),
                        client.get("/api/workflows/sat_wf/editor"),
                        client.post(
                            "/api/run",
                            json={
                                "workflow": "sat_wf",
                                "run_id": run_id,
                                "input_data": {"prompt": "hi"},
                                "adapter": "native",
                            },
                        ),
                    ),
                    timeout=2.0,
                )
            assert r_list.status_code == 200
            assert r_dag.status_code == 200
            assert r_editor.status_code == 200
            assert r_run.status_code == 200
        finally:
            release_default.set()
            await asyncio.gather(*hogs, return_exceptions=True)
            websocket.manager._run_tenants.pop(run_id, None)
            small_default_pool.shutdown(wait=True)
            loop._default_executor = prev_default_executor  # type: ignore[attr-defined]


class TestConcurrentDefinitionRequests:
    """Overlapping requests stay correct once their file I/O runs on pool threads."""

    @pytest.fixture(autouse=True)
    def _temporary_definitions_dir(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(workflow_config, "_DEFAULT_DEFINITIONS_DIR", tmp_path)

    async def test_concurrent_creates_for_one_name_write_only_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real_save = workflows_route.save_workflow_document

        def _slow_save(name: str, document: dict[str, Any]) -> Any:
            time.sleep(0.1)
            return real_save(name, document)

        monkeypatch.setattr(workflows_route, "save_workflow_document", _slow_save)

        transport = httpx.ASGITransport(app=make_configured_app())
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            responses = await asyncio.gather(
                *(
                    client.post(
                        "/api/workflows",
                        json={
                            "name": "twice",
                            "description": f"attempt {attempt}",
                            "document": _sample_workflow_doc("twice"),
                        },
                    )
                    for attempt in range(2)
                )
            )
            stored = await client.get("/api/workflows/twice/editor")

        assert sorted(r.status_code for r in responses) == [201, 409]
        winner = next(r for r in responses if r.status_code == 201)
        assert stored.json()["document"] == winner.json()["document"]

    async def test_read_that_overlaps_a_save_does_not_leave_a_stale_config(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        document = _sample_workflow_doc("edited")
        workflow_config.save_workflow_document("edited", document)
        parsed_old_file = threading.Event()
        real_parse = workflow_config._parse_file

        def _slow_parse(path: Path) -> WorkflowConfig:
            config = real_parse(path)
            if not parsed_old_file.is_set():
                parsed_old_file.set()
                time.sleep(0.2)
            return config

        monkeypatch.setattr(workflow_config, "_parse_file", _slow_parse)
        edited = {**document, "description": "edited while being read"}

        transport = httpx.ASGITransport(app=make_configured_app())
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            read = asyncio.create_task(client.get("/api/workflows/edited/dag"))
            while not parsed_old_file.is_set():
                await asyncio.sleep(0.005)
            saved = await client.put("/api/workflows/edited", json={"document": edited})
            assert (await read).status_code == 200
            assert saved.status_code == 200
            after = await client.get("/api/workflows/edited/dag")

        assert after.json()["description"] == "edited while being read"

    async def test_concurrent_replays_with_one_run_id_start_only_one_run(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        submitted = _patch_run_submission_stubs(monkeypatch)
        monkeypatch.setattr(
            workflows_route.run_registry,
            "get",
            lambda run_id: object() if run_id in submitted else None,
        )
        monkeypatch.setattr(
            workflows_route,
            "_load_run_workflow",
            lambda _name: _sample_workflow_config("replayed"),
        )
        monkeypatch.setattr(
            workflows_route,
            "_hydrate_step_replay_seed",
            lambda *_args, **_kwargs: ({"prompt": "hi"}, {}),
        )

        def _slow_pack(*_args: Any, **_kwargs: Any) -> tuple[Any, str]:
            time.sleep(0.1)
            return None, "default"

        monkeypatch.setattr(workflows_route, "_resolve_run_model_pack", _slow_pack)

        run_id = "replay-same-id"
        transport = httpx.ASGITransport(app=make_configured_app())
        try:
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                responses = await asyncio.gather(
                    *(
                        client.post(
                            "/api/workflows/replayed/steps/step_one/replay",
                            json={"run_id": run_id},
                        )
                        for _ in range(2)
                    )
                )
        finally:
            websocket.manager._run_tenants.pop(run_id, None)

        assert sorted(r.status_code for r in responses) == [200, 409]
        assert submitted == [run_id]
