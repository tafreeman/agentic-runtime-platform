"""Route-level tests for run history endpoints."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from agentic_v2.core.tenant import get_tenant_context
from agentic_v2.server.audit_log import AuditLogger, FileAuditStore, verify_audit_chain
from agentic_v2.server.routes import runs as runs_routes
from agentic_v2.workflows.run_logger import RunLogger
from tests._server_test_helpers import make_configured_app


def test_get_run_accepts_run_id_json_alias(monkeypatch, tmp_path):
    """Serve run details when clients request /api/runs/{run_id}.json."""
    payload = {
        "run_id": "code_review-abc123",
        "workflow_name": "code_review",
        "status": "failed",
        "steps": [],
    }
    run_path = tmp_path / "20260502T181725Z_code_review_failed.json"
    run_path.write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))

    client = TestClient(make_configured_app())
    response = client.get("/api/runs/code_review-abc123.json")

    assert response.status_code == 200
    assert response.json()["run_id"] == payload["run_id"]


def test_get_run_returns_404_for_unknown_run_identifier(monkeypatch, tmp_path):
    """Return 404 when a run filename or run_id cannot be resolved."""
    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))

    client = TestClient(make_configured_app())
    response = client.get("/api/runs/missing-run.json")

    assert response.status_code == 404


def test_stream_route_requires_tenant_auth_dependency():
    """The SSE stream route is wired to the same tenant/auth dependency as its siblings.

    Regression guard for C-07: ``stream_run_events`` previously took only
    ``run_id`` and resolved no ``TenantContext``, so it had no per-tenant
    authorization context while every other run-history handler did. This
    inspects the resolved FastAPI dependant rather than HTTP behaviour, so it
    fails on the un-gated handler even though the API-key middleware also
    fronts the route.
    """
    stream_route = next(
        route
        for route in runs_routes.router.routes
        if getattr(route, "path", "") == "/runs/{run_id}/stream"
    )
    dependency_callables = [
        dependency.call for dependency in stream_route.dependant.dependencies
    ]
    assert get_tenant_context in dependency_callables


def test_stream_endpoint_rejects_unauthenticated_request(monkeypatch):
    """Reject an unauthenticated SSE stream request once an API key is configured.

    The ``GET /api/runs/{run_id}/stream`` route must be gated like every other
    run-history route: with ``AGENTIC_API_KEY`` set, a caller who supplies no
    credential (even one who guesses a valid ``run_id``) gets 401 and never
    reaches the live execution feed.
    """
    monkeypatch.setenv("AGENTIC_API_KEY", "stream-secret-key")

    client = TestClient(make_configured_app())
    response = client.get("/api/runs/code_review-abc123/stream")

    assert response.status_code in (401, 403)


def test_stream_endpoint_rejects_wrong_api_key(monkeypatch):
    """Reject an SSE stream request that presents the wrong bearer token."""
    monkeypatch.setenv("AGENTIC_API_KEY", "stream-secret-key")

    client = TestClient(make_configured_app())
    response = client.get(
        "/api/runs/code_review-abc123/stream",
        headers={"Authorization": "Bearer not-the-right-key"},
    )

    assert response.status_code in (401, 403)


def test_list_runs_returns_exact_summary_fields_without_load_run_on_warm_reads(
    monkeypatch, tmp_path
):
    """GET /api/runs projects RunSummaryModel fields from the index without load_run()."""
    base_logger = RunLogger(runs_dir=tmp_path)
    tenant_logger = base_logger.for_tenant("default")
    run_file = (
        tenant_logger.runs_dir / "20260505T120000Z_code_review_run-1_success.json"
    )
    run_file.write_text(
        json.dumps(
            {
                "run_id": "run-1",
                "workflow_name": "code_review",
                "status": "success",
                "success_rate": 1.0,
                "total_duration_ms": 1234.5,
                "step_count": 3,
                "failed_step_count": 0,
                "start_time": "2026-05-05T12:00:00+00:00",
                "end_time": "2026-05-05T12:00:01+00:00",
                "steps": [{"step_name": "s1", "tokens_used": 100}],
                "extra": {"evaluation": {"weighted_score": 91.5, "grade": "A"}},
            }
        ),
        encoding="utf-8",
    )
    # Warm the index once.
    assert len(tenant_logger.list_run_summaries()) == 1

    def _forbid_load_run(self, path):
        raise AssertionError(f"load_run should not be called on warm read: {path}")

    monkeypatch.setattr(RunLogger, "load_run", _forbid_load_run)
    monkeypatch.setattr(runs_routes, "run_logger", base_logger)

    client = TestClient(make_configured_app())
    response = client.get("/api/runs")

    assert response.status_code == 200
    assert response.json() == [
        {
            "filename": run_file.name,
            "run_id": "run-1",
            "workflow_name": "code_review",
            "status": "success",
            "success_rate": 1.0,
            "total_duration_ms": 1234.5,
            "step_count": 3,
            "failed_step_count": 0,
            "start_time": "2026-05-05T12:00:00+00:00",
            "end_time": "2026-05-05T12:00:01+00:00",
            "evaluation_score": 91.5,
            "evaluation_grade": "A",
        }
    ]


def _write_run_file(
    runs_dir,
    filename: str,
    run_id: str,
    workflow_name: str = "code_review",
    status: str = "completed",
) -> None:
    payload = {
        "run_id": run_id,
        "workflow_name": workflow_name,
        "status": status,
        "steps": [],
    }
    (runs_dir / filename).write_text(json.dumps(payload), encoding="utf-8")


def test_list_runs_emits_single_summary_audit_event(monkeypatch, tmp_path):
    """GET /api/runs emits one summary data.accessed event with count and run_ids."""
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    audit_path = tmp_path / "audit.jsonl"

    _write_run_file(runs_dir, "20260502T180001Z_code_review_completed.json", "run-1")
    _write_run_file(runs_dir, "20260502T180002Z_code_review_completed.json", "run-2")
    _write_run_file(runs_dir, "20260502T180003Z_code_review_completed.json", "run-3")

    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=runs_dir))

    app = make_configured_app()
    app.state.audit_logger = AuditLogger(FileAuditStore(audit_path), enabled=True)
    client = TestClient(app)

    response = client.get("/api/runs", params={"limit": 10, "workflow": "code_review"})
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 3

    records = [
        json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()
    ]
    assert len(records) == 1
    assert verify_audit_chain(records) is True

    event = records[0]
    assert event["event_type"] == "data.accessed"
    assert event["outcome"] == "success"
    assert event["target"] == {"type": "run.list"}
    assert event["run_id"] is None
    assert event["metadata"]["count"] == 3
    assert event["metadata"]["run_ids"] == [item["run_id"] for item in body]
    assert event["metadata"]["limit"] == 10
    assert event["metadata"]["workflow"] == "code_review"
    assert event["metadata"]["tenant_source"] == "default"


def test_list_runs_empty_emits_single_summary_audit_event(monkeypatch, tmp_path):
    """Empty GET /api/runs emits one run.list summary event with count 0."""
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    audit_path = tmp_path / "audit.jsonl"

    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=runs_dir))

    app = make_configured_app()
    app.state.audit_logger = AuditLogger(FileAuditStore(audit_path), enabled=True)
    client = TestClient(app)

    response = client.get("/api/runs")
    assert response.status_code == 200
    assert response.json() == []

    records = [
        json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()
    ]
    assert len(records) == 1
    event = records[0]
    assert event["event_type"] == "data.accessed"
    assert event["target"] == {"type": "run.list"}
    assert event["metadata"]["count"] == 0
    assert event["metadata"]["run_ids"] == []
    assert event["metadata"]["limit"] == 50
    assert event["metadata"]["workflow"] is None


def test_get_run_still_emits_single_run_detail_audit_event(monkeypatch, tmp_path):
    """Single-run detail route preserves its per-run data.accessed event."""
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    audit_path = tmp_path / "audit.jsonl"
    _write_run_file(
        runs_dir, "20260502T181725Z_code_review_completed.json", "code_review-xyz"
    )

    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=runs_dir))

    app = make_configured_app()
    app.state.audit_logger = AuditLogger(FileAuditStore(audit_path), enabled=True)
    client = TestClient(app)

    response = client.get("/api/runs/code_review-xyz.json")
    assert response.status_code == 200

    records = [
        json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()
    ]
    assert len(records) == 1
    assert records[0]["target"] == {"type": "run.detail"}
    assert records[0]["run_id"] == "code_review-xyz"


def test_list_runs_enforces_limit_bounds(monkeypatch, tmp_path):
    """GET /api/runs rejects limit values outside [1, 500] with HTTP 422."""
    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))
    client = TestClient(make_configured_app())

    for invalid_limit in (0, -1, 501, 10000):
        resp = client.get(f"/api/runs?limit={invalid_limit}")
        assert resp.status_code == 422, f"Expected 422 for limit={invalid_limit}"

    for valid_limit in (1, 50, 500):
        resp = client.get(f"/api/runs?limit={valid_limit}")
        assert resp.status_code == 200, f"Expected 200 for limit={valid_limit}"


def test_list_runs_serves_unchanged_runs_from_index_across_requests(
    monkeypatch, tmp_path
):
    """Warm GET /api/runs polls skip json.loads across fresh RunLogger.for_tenant()."""
    from agentic_v2.workflows import run_logger as rl_mod

    tenant_dir = tmp_path / "default"
    tenant_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "run_id": "cached-run-1",
        "workflow_name": "code_review",
        "status": "success",
        "success_rate": 1.0,
        "total_duration_ms": 250.0,
        "step_count": 2,
        "failed_step_count": 0,
        "start_time": "2026-05-18T00:00:00+00:00",
        "end_time": "2026-05-18T00:00:01+00:00",
        "steps": [{"step_name": "s1", "tokens_used": 100}],
        "extra": {"evaluation": {"weighted_score": 88.5, "grade": "B"}},
    }
    run_path = tenant_dir / "20260518T000000Z_code_review_cached-run-1_success.json"
    run_path.write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))
    client = TestClient(make_configured_app())

    first = client.get("/api/runs")
    assert first.status_code == 200
    first_body = first.json()
    assert len(first_body) == 1
    assert first_body[0]["run_id"] == "cached-run-1"
    assert first_body[0]["evaluation_score"] == 88.5
    assert first_body[0]["evaluation_grade"] == "B"

    loads_calls = 0
    real_loads = json.loads

    def _counting_loads(*args, **kwargs):
        nonlocal loads_calls
        loads_calls += 1
        return real_loads(*args, **kwargs)

    monkeypatch.setattr(rl_mod.json, "loads", _counting_loads)

    second = client.get("/api/runs")
    assert second.status_code == 200
    assert loads_calls == 0
    assert second.json() == first_body
