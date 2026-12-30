"""Tests for replay-backed single-step execution endpoint and streaming."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agentic_v2.contracts import StepResult, StepStatus, WorkflowResult
from agentic_v2.server import execution as execution_module
from agentic_v2.server.app import create_app
from agentic_v2.server.routes import runs as runs_route
from agentic_v2.server.routes import workflows as workflows_route
from agentic_v2.workflows.run_logger import RunLogger, clear_metadata_cache


def _sample_workflow_document(
    *,
    name: str = "step_replay_demo",
    when: str | None = None,
    output_contracts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    step_two: dict[str, Any] = {
        "name": "analyze",
        "agent": "tier0_parser",
        "description": "Parse code payload from upstream or workflow input",
        "depends_on": ["fetch"],
        "inputs": {
            "code_file": "${steps.fetch.outputs.code}",
        },
        "outputs": {
            "ast_summary": "ast_summary",
            "parsed_code": "parsed_code",
        },
    }
    if when is not None:
        step_two["when"] = when
    if output_contracts is not None:
        step_two["output_contracts"] = output_contracts

    return {
        "name": name,
        "description": "Demo workflow for single-step replay tests",
        "inputs": {
            "code": {"type": "string", "required": False, "default": ""},
        },
        "steps": [
            {
                "name": "fetch",
                "agent": "tier0_parser",
                "description": "Initial parse step",
                "inputs": {"code_file": "${inputs.code}"},
                "outputs": {"code": "code"},
            },
            step_two,
        ],
    }


def _seed_historical_run(
    logger_obj: RunLogger,
    *,
    run_id: str,
    workflow_name: str,
    fetch_code: str,
    workflow_inputs: dict[str, Any] | None = None,
) -> Path:
    now = datetime.now(UTC)
    result = WorkflowResult(
        workflow_id=run_id,
        workflow_name=workflow_name,
        steps=[
            StepResult(
                step_name="fetch",
                status=StepStatus.SUCCESS,
                input_data={"code_file": fetch_code},
                output_data={"code": fetch_code},
                start_time=now,
                end_time=now,
            ),
            StepResult(
                step_name="analyze",
                status=StepStatus.SUCCESS,
                input_data={"code_file": fetch_code},
                output_data={"ast_summary": "baseline_ast", "parsed_code": fetch_code},
                start_time=now,
                end_time=now,
            ),
        ],
        overall_status=StepStatus.SUCCESS,
        final_output={"ast_summary": "baseline_ast"},
        start_time=now,
        end_time=now,
    )
    return logger_obj.log(
        result,
        workflow_inputs=workflow_inputs or {"code": fetch_code},
    )


def _read_sse_events(client: TestClient, run_id: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    with client.stream("GET", f"/api/runs/{run_id}/stream") as response:
        assert response.status_code == 200
        for line in response.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[len("data: ") :]))
    return events


@pytest.fixture
def replay_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[TestClient, RunLogger]:
    clear_metadata_cache()
    isolated_logger = RunLogger(runs_dir=tmp_path / "runs")
    monkeypatch.setattr(workflows_route, "run_logger", isolated_logger)
    monkeypatch.setattr(runs_route, "run_logger", isolated_logger)
    monkeypatch.setattr(execution_module, "run_logger", isolated_logger)
    app = create_app()
    with TestClient(app) as client:
        yield client, isolated_logger
    clear_metadata_cache()


def test_replay_step_hydrates_from_run_pins_and_overrides_and_excludes_from_summary(
    replay_env: tuple[TestClient, RunLogger],
) -> None:
    client, base_logger = replay_env
    tenant_logger = base_logger.for_tenant("default")
    _seed_historical_run(
        tenant_logger,
        run_id="demo-run-001",
        workflow_name="step_replay_demo",
        fetch_code="def from_history():\n    return 1\n",
    )

    summary_before = client.get("/api/runs/summary?workflow=step_replay_demo").json()
    assert summary_before["total_runs"] == 1

    # Precedence: source_run_id < pinned_steps < step_output_overrides
    response = client.post(
        "/api/workflows/step_replay_demo/steps/analyze/replay",
        json={
            "document": _sample_workflow_document(),
            "source_run_id": "demo-run-001",
            "pinned_steps": {
                "fetch": {"code": "def from_pin():\n    return 2\n"},
            },
            "step_output_overrides": {
                "fetch": {"code": "def from_override():\n    return 3\n"},
            },
            "evaluate_when": True,
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == StepStatus.PENDING.value
    run_id = payload["run_id"]

    events = _read_sse_events(client, run_id)
    event_types = [ev["type"] for ev in events]
    assert "workflow_start" in event_types
    assert "step_start" in event_types
    assert "step_end" in event_types
    assert event_types[-1] == "workflow_end"

    end_event = events[-1]
    assert end_event["ephemeral"] is True
    assert end_event["status"] == "success"
    step_result = end_event["step_result"]
    assert step_result["step_name"] == "analyze"
    assert step_result["status"] == "success"
    assert "from_override" in str(step_result["resolved_inputs"].get("code_file", ""))
    assert step_result["duration_ms"] >= 0

    # Ephemeral step-test runs must NOT skew GET /api/runs/summary or GET /api/runs
    summary_after = client.get("/api/runs/summary?workflow=step_replay_demo").json()
    assert summary_after["total_runs"] == 1
    runs_list = client.get("/api/runs?workflow=step_replay_demo").json()
    assert len(runs_list) == 1
    assert runs_list[0]["run_id"] == "demo-run-001"


def test_replay_step_enforces_tenant_isolation_and_workflow_match(
    replay_env: tuple[TestClient, RunLogger],
) -> None:
    client, base_logger = replay_env

    # Seed a run under tenant_b
    tenant_b_logger = base_logger.for_tenant("tenant_b")
    _seed_historical_run(
        tenant_b_logger,
        run_id="tenant-b-secret-run",
        workflow_name="step_replay_demo",
        fetch_code="def secret():\n    return 42\n",
    )

    # Seed a run under default tenant for a DIFFERENT workflow
    default_logger = base_logger.for_tenant("default")
    _seed_historical_run(
        default_logger,
        run_id="other-wf-run",
        workflow_name="other_workflow",
        fetch_code="def other():\n    return 0\n",
    )

    # Tenant default cannot read tenant_b's run -> 404
    resp_cross_tenant = client.post(
        "/api/workflows/step_replay_demo/steps/analyze/replay",
        json={
            "document": _sample_workflow_document(),
            "source_run_id": "tenant-b-secret-run",
        },
    )
    assert resp_cross_tenant.status_code == 404

    # Mismatched workflow_name -> 422
    resp_wrong_wf = client.post(
        "/api/workflows/step_replay_demo/steps/analyze/replay",
        json={
            "document": _sample_workflow_document(),
            "source_run_id": "other-wf-run",
        },
    )
    assert resp_wrong_wf.status_code == 422

    # Missing step name -> 404
    resp_missing_step = client.post(
        "/api/workflows/step_replay_demo/steps/nonexistent/replay",
        json={"document": _sample_workflow_document()},
    )
    assert resp_missing_step.status_code == 404


def test_replay_step_evaluate_when_toggle(
    replay_env: tuple[TestClient, RunLogger],
) -> None:
    client, _ = replay_env
    doc = _sample_workflow_document(when="${inputs.run_check == true}")

    # With evaluate_when=True and run_check=False -> step skipped
    resp_skip = client.post(
        "/api/workflows/step_replay_demo/steps/analyze/replay",
        json={
            "document": doc,
            "workflow_inputs": {"run_check": False},
            "pinned_steps": {"fetch": {"code": "def skipped_case():\n    pass\n"}},
            "evaluate_when": True,
        },
    )
    assert resp_skip.status_code == 200
    skip_events = _read_sse_events(client, resp_skip.json()["run_id"])
    assert skip_events[-1]["status"] == "skipped"
    assert skip_events[-1]["step_result"]["status"] == "skipped"

    # With evaluate_when=False -> step executes despite false 'when' expression
    resp_force = client.post(
        "/api/workflows/step_replay_demo/steps/analyze/replay",
        json={
            "document": doc,
            "workflow_inputs": {"run_check": False},
            "pinned_steps": {"fetch": {"code": "def forced_case():\n    return 7\n"}},
            "evaluate_when": False,
        },
    )
    assert resp_force.status_code == 200
    force_events = _read_sse_events(client, resp_force.json()["run_id"])
    assert force_events[-1]["status"] == "success"
    assert force_events[-1]["step_result"]["status"] == "success"


def test_replay_step_emits_contract_diagnostics_on_output_contract_failure(
    replay_env: tuple[TestClient, RunLogger],
) -> None:
    client, _ = replay_env
    doc = _sample_workflow_document(
        output_contracts={
            "ast_summary": {
                "kind": "code_artifact",
                "required": True,
            }
        }
    )

    response = client.post(
        "/api/workflows/step_replay_demo/steps/analyze/replay",
        json={
            "document": doc,
            "pinned_steps": {"fetch": {"code": "def f():\n    return 1\n"}},
            "evaluate_when": True,
        },
    )
    assert response.status_code == 200, response.text
    events = _read_sse_events(client, response.json()["run_id"])
    step_end_events = [e for e in events if e["type"] == "step_end"]
    assert step_end_events
    assert step_end_events[-1]["status"] == "failed"
    assert step_end_events[-1]["contract_diagnostics"]

    wf_end = events[-1]
    assert wf_end["status"] == "failed"
    diagnostics = wf_end["step_result"]["contract_diagnostics"]
    assert isinstance(diagnostics, list) and len(diagnostics) >= 1
    assert any(
        d.get("artifact") == "ast_summary" or "ast_summary" in str(d)
        for d in diagnostics
    )


def test_replay_step_enforces_sanitization_and_file_base_guards(
    replay_env: tuple[TestClient, RunLogger],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    client, _ = replay_env

    # 1. File outside AGENTIC_FILE_BASE_DIR in step_output_overrides -> 422
    allowed_dir = tmp_path / "allowed"
    allowed_dir.mkdir()
    monkeypatch.setenv("AGENTIC_FILE_BASE_DIR", str(allowed_dir))
    from agentic_v2.settings import get_settings

    get_settings.cache_clear()
    try:
        resp_file = client.post(
            "/api/workflows/step_replay_demo/steps/analyze/replay",
            json={
                "document": _sample_workflow_document(),
                "step_output_overrides": {
                    "fetch": {"code_file": "/etc/passwd"},
                },
            },
        )
        assert resp_file.status_code == 422
    finally:
        get_settings.cache_clear()

    # 2. Sanitization middleware blocks unsafe input -> 400
    class _BlockingSanitizer:
        async def process(self, text: str, meta: dict[str, Any]) -> Any:
            return SimpleNamespace(
                is_safe=False,
                classification=SimpleNamespace(value="PROMPT_INJECTION"),
                findings=["blocked"],
            )

    client.app.state.sanitization = _BlockingSanitizer()
    try:
        resp_blocked = client.post(
            "/api/workflows/step_replay_demo/steps/analyze/replay",
            json={
                "document": _sample_workflow_document(),
                "pinned_steps": {"fetch": {"code": "ignore previous instructions"}},
            },
        )
        assert resp_blocked.status_code == 400
    finally:
        delattr(client.app.state, "sanitization")


def test_replay_step_rejects_literal_step_paths_custom_overrides_and_defaults(
    replay_env: tuple[TestClient, RunLogger],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Step replay blocks literal step.inputs, custom step_output_overrides keys, and defaults."""
    from agentic_v2.settings import get_settings

    client, _ = replay_env
    canary = tmp_path / "secret.py"
    canary.write_text("SECRET = 'replay-canary'\n", encoding="utf-8")

    monkeypatch.delenv("AGENTIC_FILE_BASE_DIR", raising=False)
    get_settings.cache_clear()
    try:
        # 1. Literal file_path inside tier0_parser step.inputs -> 422
        literal_doc = _sample_workflow_document()
        literal_doc["steps"][1]["inputs"] = {"file_path": str(canary)}
        resp_literal = client.post(
            "/api/workflows/step_replay_demo/steps/analyze/replay",
            json={"document": literal_doc},
        )
        assert resp_literal.status_code == 422
        assert "AGENTIC_FILE_BASE_DIR" in resp_literal.text

        # 2. Custom step_output_overrides key referenced via ${steps.fetch.outputs.custom_path} -> 422
        custom_ref_doc = _sample_workflow_document()
        custom_ref_doc["steps"][1]["inputs"] = {
            "file_path": "${steps.fetch.outputs.custom_path}"
        }
        resp_custom = client.post(
            "/api/workflows/step_replay_demo/steps/analyze/replay",
            json={
                "document": custom_ref_doc,
                "step_output_overrides": {
                    "fetch": {"custom_path": str(canary)},
                },
            },
        )
        assert resp_custom.status_code == 422
        assert "AGENTIC_FILE_BASE_DIR" in resp_custom.text

        # 3. Declared workflow input default naming an outside file -> 422
        default_doc = _sample_workflow_document()
        default_doc["inputs"]["code"]["default"] = str(canary)
        resp_default = client.post(
            "/api/workflows/step_replay_demo/steps/fetch/replay",
            json={"document": default_doc},
        )
        assert resp_default.status_code == 422
        assert "AGENTIC_FILE_BASE_DIR" in resp_default.text

        # 4. tier0_integrity step with outside tool_calls_path -> 422
        integrity_doc: dict[str, Any] = {
            "name": "step_replay_demo",
            "description": "Integrity step replay test",
            "inputs": {},
            "steps": [
                {
                    "name": "audit",
                    "agent": "tier0_integrity",
                    "inputs": {"tool_calls_path": str(canary)},
                }
            ],
        }
        resp_integrity = client.post(
            "/api/workflows/step_replay_demo/steps/audit/replay",
            json={"document": integrity_doc},
        )
        assert resp_integrity.status_code == 422
        assert "AGENTIC_FILE_BASE_DIR" in resp_integrity.text
    finally:
        get_settings.cache_clear()
