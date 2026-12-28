"""Unit tests for checkpoint-backed failed-step resume endpoints and execution."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agentic_v2.contracts import StepResult, StepStatus, WorkflowResult
from agentic_v2.governance.approval import get_approval_context
from agentic_v2.server import execution as server_execution
from agentic_v2.server import websocket as server_websocket
from agentic_v2.server.routes import runs as runs_routes
from agentic_v2.server.run_registry import run_registry
from agentic_v2.workflows.run_logger import RunLogger
from tests._server_test_helpers import make_configured_app


@pytest.fixture
def live_client():
    """A client whose event loop stays open, so a resumed run can finish."""
    with TestClient(make_configured_app()) as client:
        yield client


def _wait_until_idle(timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while run_registry.active_run_ids():
        assert time.monotonic() < deadline, "the resumed run did not finish"
        time.sleep(0.02)


def _write_failed_run(
    runs_dir: Path,
    *,
    run_id: str = "code_review-7f2a19c4",
    workflow_name: str = "code_review_pipeline",
    tenant_id: str | None = None,
    status: str = "failed",
) -> Path:
    target_dir = runs_dir / tenant_id if tenant_id else runs_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    steps = [
        {
            "step_name": "fetch_diff",
            "status": "success",
            "duration_ms": 1400.0,
            "tier": 0,
            "model_used": None,
            "input": {"pr": 42},
            "output": {"fetch_diff_output": "diff --git a/x.py b/x.py"},
            "error": None,
        },
        {
            "step_name": "analyze_changes",
            "status": "success",
            "duration_ms": 11200.0,
            "tier": 2,
            "model_used": "anthropic:claude-sonnet",
            "input": {},
            "output": {"analyze_changes_output": "looks mostly good"},
            "error": None,
        },
        {
            "step_name": "synthesize_report",
            "status": "failed" if status == "failed" else "success",
            "duration_ms": 30200.0,
            "tier": 2,
            "model_used": "anthropic:claude-sonnet",
            "input": {},
            "output": {},
            "error": (
                "ModelTimeoutError: anthropic:claude-sonnet exceeded 30000ms"
                if status == "failed"
                else None
            ),
        },
        {
            "step_name": "publish_summary",
            "status": "skipped" if status == "failed" else "success",
            "duration_ms": 0.0,
            "tier": 1,
            "model_used": None,
            "input": {},
            "output": {},
            "error": None,
        },
    ]
    payload = {
        "run_id": run_id,
        "workflow_name": workflow_name,
        "status": status,
        "inputs": {"pr_number": 42},
        "steps": steps,
    }
    path = target_dir / f"20261228T120000Z_{workflow_name}_{run_id}_{status}.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


class _FakeLangGraphRunner:
    def __init__(
        self,
        *,
        snapshot: dict[str, Any] | None = None,
        stream_events: list[dict[str, Any]] | None = None,
    ) -> None:
        self.snapshot = snapshot
        self.stream_events = stream_events or []
        self.resume_calls: list[dict[str, Any]] = []

    def get_resume_point(
        self, workflow_name: str, *, thread_id: str, failed_step: str | None = None
    ) -> dict[str, Any] | None:
        return self.snapshot

    async def astream_resume(
        self,
        workflow_name: str,
        *,
        thread_id: str,
        checkpoint_id: str | None = None,
        use_cache: bool = True,
        run_config: dict[str, Any] | None = None,
        model_override: str | None = None,
    ):
        self.resume_calls.append(
            {
                "workflow_name": workflow_name,
                "thread_id": thread_id,
                "model_override": model_override,
                "use_cache": use_cache,
            }
        )
        for event in self.stream_events:
            yield event

    def resolve_outputs(
        self, workflow_cfg: Any, state: dict[str, Any]
    ) -> dict[str, Any]:
        return dict(state.get("outputs") or {})

    def extract_metadata(
        self, state: dict[str, Any]
    ) -> tuple[dict[str, int], dict[str, str]]:
        return {}, {}


class _FakeNativeEngine:
    def __init__(self, checkpoint_state: dict[str, Any] | None = None) -> None:
        self.checkpoint_state = checkpoint_state
        self.resume_calls: list[dict[str, Any]] = []

    def get_checkpoint_state(
        self, workflow: Any, *, thread_id: str, **kwargs: Any
    ) -> dict[str, Any] | None:
        return self.checkpoint_state

    def load_workflow(self, workflow_name: str, **kwargs: Any) -> Any:
        return SimpleNamespace(name=workflow_name)

    async def resume(
        self,
        workflow: Any,
        *,
        thread_id: str,
        ctx: Any = None,
        on_update: Any = None,
        workflow_inputs: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> WorkflowResult:
        self.resume_calls.append(
            {
                "workflow": getattr(workflow, "name", str(workflow)),
                "thread_id": thread_id,
                "workflow_inputs": workflow_inputs,
            }
        )
        if on_update is not None:
            rid = ctx.run_id if ctx else thread_id
            await on_update(
                {
                    "type": "step_start",
                    "run_id": rid,
                    "step": "synthesize_report",
                    "timestamp": "2026-12-28T12:05:00Z",
                }
            )
            await on_update(
                {
                    "type": "step_end",
                    "run_id": rid,
                    "step": "synthesize_report",
                    "status": "success",
                    "duration_ms": 120.0,
                    "output": {"report": "fixed"},
                    "timestamp": "2026-12-28T12:05:02Z",
                }
            )
        return WorkflowResult(
            workflow_id=ctx.run_id if ctx else thread_id,
            workflow_name=getattr(workflow, "name", "code_review_pipeline"),
            overall_status=StepStatus.SUCCESS,
            steps=[
                StepResult(
                    step_name="synthesize_report",
                    status=StepStatus.SUCCESS,
                    output_data={"report": "fixed"},
                ),
                StepResult(
                    step_name="publish_summary",
                    status=StepStatus.SUCCESS,
                    output_data={"published": True},
                ),
            ],
            final_output={"published": True},
        )


class _FakeRegistry:
    def __init__(self, native_engine: _FakeNativeEngine) -> None:
        self._native = native_engine

    def validate_selected(self, name: str) -> None:
        return None

    def get_adapter(self, name: str) -> Any:
        if name == "native":
            return self._native
        raise KeyError(name)


def _patch_fake_registry(monkeypatch: Any, native_engine: _FakeNativeEngine) -> None:
    fake_registry = _FakeRegistry(native_engine)
    # Patch the importer first: importing it after the registry is patched would
    # bind the fake for the rest of the test session.
    for target in ("adapters.workflows", "adapters.registry"):
        monkeypatch.setattr(f"agentic_v2.{target}.get_registry", lambda: fake_registry)


def _patch_fake_workflow_config(monkeypatch: Any) -> None:
    fake_cfg = SimpleNamespace(
        name="code_review_pipeline",
        steps=[
            SimpleNamespace(name="fetch_diff", tier=0, observers=None),
            SimpleNamespace(name="analyze_changes", tier=2, observers=None),
            SimpleNamespace(name="synthesize_report", tier=2, observers=None),
            SimpleNamespace(name="publish_summary", tier=1, observers=None),
        ],
    )
    monkeypatch.setattr(runs_routes, "load_workflow_config", lambda _name: fake_cfg)
    monkeypatch.setattr(
        server_execution, "load_workflow_config", lambda _name: fake_cfg
    )


def _patch_tier_routes(monkeypatch: Any) -> None:
    fake_registry = SimpleNamespace(
        tiers={
            1: ("openai:gpt-4o-mini", "ollama:llama3.2"),
            2: ("anthropic:claude-sonnet", "openai:gpt-4o"),
        }
    )
    fake_settings = SimpleNamespace(tier_overrides={})

    def _fake_load_registry() -> Any:
        return fake_registry

    _fake_load_registry.cache_clear = lambda: None  # type: ignore[attr-defined]
    monkeypatch.setattr(
        "agentic_v2.models.model_registry.load_registry", _fake_load_registry
    )
    monkeypatch.setattr(
        "agentic_v2.ui_settings.load_ui_settings", lambda: fake_settings
    )


def test_resume_plan_langchain_checkpoint_available(monkeypatch, tmp_path):
    """GET /api/runs/{run_id}/resume-plan reports LangGraph checkpoint + fallback model."""
    _write_failed_run(tmp_path)
    logger = RunLogger(runs_dir=tmp_path)
    monkeypatch.setattr(runs_routes, "run_logger", logger)
    _patch_fake_workflow_config(monkeypatch)
    _patch_tier_routes(monkeypatch)

    fake_runner = _FakeLangGraphRunner(
        snapshot={
            "values": {
                "steps": {
                    "fetch_diff": {
                        "status": "success",
                        "outputs": {"fetch_diff_output": "diff"},
                    },
                    "analyze_changes": {
                        "status": "success",
                        "outputs": {"analyze_changes_output": "analysis"},
                    },
                }
            },
            "next": ["synthesize_report"],
            "checkpoint_id": None,
        }
    )
    monkeypatch.setattr(server_execution, "_get_lc_runner", lambda: fake_runner)
    _patch_fake_registry(monkeypatch, _FakeNativeEngine(None))

    client = TestClient(make_configured_app())
    resp = client.get("/api/runs/code_review-7f2a19c4/resume-plan")

    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is True
    assert body["adapter"] == "langchain"
    assert body["failed_step"] == "synthesize_report"
    assert body["failed_model"] == "anthropic:claude-sonnet"
    assert body["suggested_model_override"] == "openai:gpt-4o"
    assert body["reused_artifacts"] == ["fetch_diff_output", "analyze_changes_output"]
    assert [s["step_name"] for s in body["downstream_steps"]] == [
        "synthesize_report",
        "publish_summary",
    ]
    assert [s["tier"] for s in body["downstream_steps"]] == [2, 1]
    assert any(
        r["tier"] == 2 and r["model"] == "anthropic:claude-sonnet"
        for r in body["tier_routes"]
    )


def test_resume_plan_native_checkpoint_available(monkeypatch, tmp_path):
    """GET /api/runs/{run_id}/resume-plan detects SQLite NativeEngine checkpoints."""
    _write_failed_run(tmp_path)
    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))
    _patch_fake_workflow_config(monkeypatch)
    _patch_tier_routes(monkeypatch)

    # LangGraph has no checkpoint; NativeEngine has completed upstream steps.
    monkeypatch.setattr(
        server_execution,
        "_get_lc_runner",
        lambda: _FakeLangGraphRunner(snapshot=None),
    )
    native_engine = _FakeNativeEngine(
        checkpoint_state={
            "fetch_diff": {
                "status": "success",
                "output_data": {"fetch_diff_output": "diff"},
            },
            "analyze_changes": {
                "status": "success",
                "output_data": {"analyze_changes_output": "ok"},
            },
        }
    )
    _patch_fake_registry(monkeypatch, native_engine)

    client = TestClient(make_configured_app())
    resp = client.get("/api/runs/code_review-7f2a19c4/resume-plan")

    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is True
    assert body["adapter"] == "native"
    assert body["failed_step"] == "synthesize_report"
    assert body["reused_artifacts"] == ["fetch_diff_output", "analyze_changes_output"]


def test_resume_plan_missing_checkpoint_returns_disabled_reason(monkeypatch, tmp_path):
    """Missing checkpoint returns available=False with a plain-text explanation."""
    _write_failed_run(tmp_path)
    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))
    _patch_fake_workflow_config(monkeypatch)
    _patch_tier_routes(monkeypatch)

    monkeypatch.setattr(
        server_execution,
        "_get_lc_runner",
        lambda: _FakeLangGraphRunner(snapshot=None),
    )
    _patch_fake_registry(monkeypatch, _FakeNativeEngine(None))

    client = TestClient(make_configured_app())
    resp = client.get("/api/runs/code_review-7f2a19c4/resume-plan")

    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is False
    assert body["adapter"] is None
    assert "checkpoint" in (body["reason"] or "").lower()


def test_resume_langchain_streams_only_remaining_steps_and_preserves_original_log(
    monkeypatch, tmp_path, live_client
):
    """POST /api/runs/{run_id}/resume streams LangGraph resume and logs parent_run_id."""
    original_path = _write_failed_run(tmp_path)
    original_bytes = original_path.read_text(encoding="utf-8")

    logger = RunLogger(runs_dir=tmp_path)
    monkeypatch.setattr(runs_routes, "run_logger", logger)
    monkeypatch.setattr(server_execution, "run_logger", logger)
    _patch_fake_workflow_config(monkeypatch)
    _patch_tier_routes(monkeypatch)

    fake_runner = _FakeLangGraphRunner(
        snapshot={
            "values": {
                "context": {"fetch_diff_output": "diff"},
                "steps": {
                    "fetch_diff": {
                        "status": "success",
                        "outputs": {"fetch_diff_output": "diff"},
                    },
                    "analyze_changes": {
                        "status": "success",
                        "outputs": {"analyze_changes_output": "analysis"},
                    },
                },
                "outputs": {},
            },
            "next": ["synthesize_report"],
            "checkpoint_id": None,
        },
        stream_events=[
            {
                "synthesize_report": {
                    "steps": {
                        "synthesize_report": {
                            "status": "success",
                            "outputs": {"report": "summary"},
                            "model_used": "openai:gpt-4o",
                        }
                    }
                }
            },
            {
                "publish_summary": {
                    "steps": {
                        "publish_summary": {
                            "status": "success",
                            "outputs": {"published": True},
                        }
                    },
                    "outputs": {"published": True},
                }
            },
        ],
    )
    monkeypatch.setattr(server_execution, "_get_lc_runner", lambda: fake_runner)
    _patch_fake_registry(monkeypatch, _FakeNativeEngine(None))

    broadcast_events: list[tuple[str, dict[str, Any]]] = []

    async def _capture_broadcast(run_id: str, event: dict[str, Any]) -> None:
        broadcast_events.append((run_id, event))

    monkeypatch.setattr(server_websocket.manager, "broadcast", _capture_broadcast)

    client = live_client
    resp = client.post(
        "/api/runs/code_review-7f2a19c4/resume",
        json={"model_override": "openai:gpt-4o"},
    )

    assert resp.status_code == 200
    body = resp.json()
    resumed_run_id = body["run_id"]
    assert body["parent_run_id"] == "code_review-7f2a19c4"
    assert resumed_run_id != "code_review-7f2a19c4"

    _wait_until_idle()

    # Runner resumed with parent thread_id and model_override.
    assert len(fake_runner.resume_calls) == 1
    assert fake_runner.resume_calls[0]["thread_id"] == "code_review-7f2a19c4"
    assert fake_runner.resume_calls[0]["model_override"] == "openai:gpt-4o"

    # Only failed + downstream steps were streamed over WebSocket (upstream skipped).
    step_events = [
        ev["step"]
        for rid, ev in broadcast_events
        if rid == resumed_run_id and ev.get("type") in {"step_start", "step_end"}
    ]
    assert "fetch_diff" not in step_events
    assert "analyze_changes" not in step_events
    assert "synthesize_report" in step_events
    assert "publish_summary" in step_events

    # Original failed run file on disk is completely unmodified.
    assert original_path.read_text(encoding="utf-8") == original_bytes

    # A new run record was saved with parent_run_id metadata.
    resumed_path = logger.for_tenant("default").resolve_run_path(resumed_run_id)
    assert resumed_path is not None
    resumed_record = json.loads(resumed_path.read_text(encoding="utf-8"))
    assert resumed_record["run_id"] == resumed_run_id
    assert resumed_record["extra"]["parent_run_id"] == "code_review-7f2a19c4"
    assert resumed_record["extra"]["resumed_from_step"] == "synthesize_report"


def test_resume_native_checkpoint_executes_and_saves_parent_run_id(
    monkeypatch, tmp_path, live_client
):
    """POST /api/runs/{run_id}/resume supports NativeEngine checkpoints."""
    original_path = _write_failed_run(tmp_path)
    original_bytes = original_path.read_text(encoding="utf-8")

    logger = RunLogger(runs_dir=tmp_path)
    monkeypatch.setattr(runs_routes, "run_logger", logger)
    monkeypatch.setattr(server_execution, "run_logger", logger)
    _patch_fake_workflow_config(monkeypatch)
    _patch_tier_routes(monkeypatch)

    monkeypatch.setattr(
        server_execution,
        "_get_lc_runner",
        lambda: _FakeLangGraphRunner(snapshot=None),
    )
    native_engine = _FakeNativeEngine(
        checkpoint_state={
            "fetch_diff": {
                "status": "success",
                "output_data": {"fetch_diff_output": "diff"},
            }
        }
    )
    _patch_fake_registry(monkeypatch, native_engine)

    client = live_client

    # Rejects model_override for native adapter (matches POST /api/run).
    bad_resp = client.post(
        "/api/runs/code_review-7f2a19c4/resume",
        json={"model_override": "openai:gpt-4o"},
    )
    assert bad_resp.status_code == 422

    # Succeeds without model_override.
    resp = client.post("/api/runs/code_review-7f2a19c4/resume", json={})
    assert resp.status_code == 200
    resumed_run_id = resp.json()["run_id"]
    _wait_until_idle()
    assert len(native_engine.resume_calls) == 1
    assert native_engine.resume_calls[0]["thread_id"] == "code_review-7f2a19c4"
    assert original_path.read_text(encoding="utf-8") == original_bytes

    resumed_path = logger.for_tenant("default").resolve_run_path(resumed_run_id)
    assert resumed_path is not None
    resumed_record = json.loads(resumed_path.read_text(encoding="utf-8"))
    assert resumed_record["extra"]["parent_run_id"] == "code_review-7f2a19c4"


def test_resume_missing_checkpoint_returns_409(monkeypatch, tmp_path):
    """POST /api/runs/{run_id}/resume returns 409 when no active checkpoint exists."""
    _write_failed_run(tmp_path)
    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))
    _patch_fake_workflow_config(monkeypatch)
    _patch_tier_routes(monkeypatch)
    monkeypatch.setattr(
        server_execution,
        "_get_lc_runner",
        lambda: _FakeLangGraphRunner(snapshot=None),
    )
    _patch_fake_registry(monkeypatch, _FakeNativeEngine(None))

    client = TestClient(make_configured_app())
    resp = client.post("/api/runs/code_review-7f2a19c4/resume", json={})

    assert resp.status_code == 409
    assert "checkpoint" in resp.json()["detail"].lower()


def test_resume_enforces_tenant_isolation(monkeypatch, tmp_path):
    """Another tenant cannot inspect or resume a run owned by tenant-a."""
    _write_failed_run(tmp_path, tenant_id="tenant-a")
    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))
    monkeypatch.setenv("AGENTIC_TENANT_HEADER_TRUSTED", "1")

    client = TestClient(make_configured_app())
    plan_resp = client.get(
        "/api/runs/code_review-7f2a19c4/resume-plan",
        headers={"X-Tenant-ID": "tenant-b"},
    )
    resume_resp = client.post(
        "/api/runs/code_review-7f2a19c4/resume",
        headers={"X-Tenant-ID": "tenant-b"},
        json={},
    )
    assert plan_resp.status_code == 404
    assert resume_resp.status_code == 404


def test_resume_enforces_input_sanitization(monkeypatch, tmp_path):
    """POST /api/runs/{run_id}/resume enforces fail-closed sanitization like POST /api/run."""
    _write_failed_run(tmp_path)
    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))
    _patch_fake_workflow_config(monkeypatch)
    _patch_tier_routes(monkeypatch)

    app = make_configured_app()
    # Fail-closed when sanitization is explicitly None.
    app.state.sanitization = None
    client = TestClient(app)
    resp_503 = client.post("/api/runs/code_review-7f2a19c4/resume", json={})
    assert resp_503.status_code == 503

    # Blocked when sanitization flags unsafe payload.
    class _BlockingSanitizer:
        async def process(self, text: str, meta: dict[str, Any]) -> Any:
            return SimpleNamespace(
                is_safe=False,
                classification=SimpleNamespace(value="prompt_injection"),
                findings=["blocked"],
            )

    app.state.sanitization = _BlockingSanitizer()
    resp_400 = client.post("/api/runs/code_review-7f2a19c4/resume", json={})
    assert resp_400.status_code == 400
    assert "prompt_injection" in resp_400.json()["detail"]


_TWO_AGENT_WORKFLOW = """
name: resume_after_failure
description: the second step fails once
version: "1.0"
inputs:
  input_text: {type: string, description: text, required: true}
outputs:
  count:
    from: ${steps.count.outputs.count}
steps:
  - name: prepare
    agent: tier0_process
    description: prepare
    inputs: {text: "${inputs.input_text}"}
    outputs: {result: processed_text}
  - name: review
    agent: tier2_reviewer
    description: review
    depends_on: [prepare]
    inputs: {text: "${steps.prepare.outputs.result}"}
    outputs: {review: review}
  - name: count
    agent: tier0_counter
    description: count
    depends_on: [review]
    inputs: {text: "${steps.review.outputs.review}"}
    outputs: {count: count_value}
"""


def _failing_once(monkeypatch: Any) -> dict[str, int]:
    """Make the first model call fail as it does when every attempt is refused."""
    from agentic_v2.langchain import graph_wiring

    call_model = graph_wiring._invoke_with_failover
    calls = {"model": 0}

    def fail_first(*args: Any, **kwargs: Any) -> dict[str, Any]:
        calls["model"] += 1
        if calls["model"] == 1:
            return {
                "agent_result": None,
                "attempt_errors": [{"model": "openai:gpt-4o", "error": "429"}],
                "attempted_models": ["openai:gpt-4o"],
                "lane_crossings": [],
                "response_text": "",
                "metadata": {},
            }
        return call_model(*args, **kwargs)

    monkeypatch.setattr(graph_wiring, "_invoke_with_failover", fail_first)
    return calls


def _fail_a_real_run(monkeypatch: Any, tmp_path: Path) -> tuple[dict, RunLogger]:
    """Run the workflow with the real runner until its second step fails."""
    from agentic_v2.langchain.runner import WorkflowRunner

    definitions = tmp_path / "definitions"
    definitions.mkdir()
    (definitions / "resume_after_failure.yaml").write_text(
        _TWO_AGENT_WORKFLOW, encoding="utf-8"
    )
    monkeypatch.setenv("AGENTIC_NO_LLM", "1")
    calls = _failing_once(monkeypatch)
    runner = WorkflowRunner(definitions_dir=definitions)
    logger = RunLogger(runs_dir=tmp_path / "runs")
    monkeypatch.setattr(runs_routes, "run_logger", logger)
    monkeypatch.setattr(server_execution, "run_logger", logger)
    monkeypatch.setattr(server_execution, "_get_lc_runner", lambda: runner)
    load = server_execution.load_workflow_config
    monkeypatch.setattr(
        server_execution, "load_workflow_config", lambda name: load(name, definitions)
    )

    asyncio.run(
        server_execution._run_and_evaluate(
            "resume_after_failure",
            "failed-run",
            {"input_text": "hi"},
            None,
            None,
            None,
            None,
            model_override="openai:gpt-4o",
        )
    )
    return calls, logger


def test_failed_run_resumes_from_the_failed_step_with_the_real_runner(
    monkeypatch, tmp_path, live_client
):
    """A failed step doesn't stop the graph, so resume must go back to it."""
    calls, logger = _fail_a_real_run(monkeypatch, tmp_path)
    client = live_client
    plan = client.get("/api/runs/failed-run/resume-plan").json()

    assert plan["available"] is True
    assert plan["failed_step"] == "review"
    assert "review" not in plan["reused_artifacts"]
    assert [step["step_name"] for step in plan["downstream_steps"]] == [
        "review",
        "count",
    ]

    calls_before = calls["model"]
    response = client.post("/api/runs/failed-run/resume", json={})
    assert response.status_code == 200
    _wait_until_idle()
    assert calls["model"] == calls_before + 1

    path = logger.for_tenant("default").resolve_run_path(response.json()["run_id"])
    assert path is not None
    record = json.loads(path.read_text(encoding="utf-8"))
    statuses = {step["step_name"]: step["status"] for step in record["steps"]}
    assert statuses == {"prepare": "success", "review": "success", "count": "success"}
    # The original run's model choice carries over.
    routing = record["extra"]["routing"]
    assert routing["requested_model_override"] == "openai:gpt-4o"

    # The claim on the original run is released, so it can be resumed again.
    assert server_execution.claim_resume("failed-run") is True
    second = client.post("/api/runs/failed-run/resume", json={})
    server_execution.release_resume("failed-run")
    assert second.status_code == 409
    assert "already being resumed" in second.json()["detail"]


def test_a_resumed_run_can_be_stopped(monkeypatch, tmp_path, live_client):
    """Stop works on a resumed run, and the original can then resume again."""
    from agentic_v2.langchain import graph_wiring

    _, logger = _fail_a_real_run(monkeypatch, tmp_path)
    step_started = threading.Event()
    let_step_end = threading.Event()
    call_model = graph_wiring._invoke_with_failover

    approval_run_ids: list[str | None] = []

    def wait_in_step(*args: Any, **kwargs: Any) -> dict[str, Any]:
        context = get_approval_context()
        approval_run_ids.append(context.run_id if context else None)
        step_started.set()
        let_step_end.wait(timeout=5)
        return call_model(*args, **kwargs)

    monkeypatch.setattr(graph_wiring, "_invoke_with_failover", wait_in_step)
    run_id = live_client.post("/api/runs/failed-run/resume", json={}).json()["run_id"]
    assert step_started.wait(timeout=5)
    response = live_client.post(f"/api/runs/{run_id}/cancel")
    let_step_end.set()
    _wait_until_idle()

    assert response.status_code == 202
    # Its tool approvals show on its own page, not on the original run's.
    assert approval_run_ids == [run_id]
    path = logger.for_tenant("default").resolve_run_path(run_id)
    assert path is not None
    record = json.loads(path.read_text(encoding="utf-8"))
    assert record["status"] == "cancelled"
    assert record["steps"][0]["status"] == "success"
    assert server_execution.claim_resume("failed-run") is True
    server_execution.release_resume("failed-run")
