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
    """GET /api/runs rejects limit values outside 1..500."""
    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))
    client = TestClient(make_configured_app())

    assert client.get("/api/runs?limit=0").status_code == 422
    assert client.get("/api/runs?limit=-1").status_code == 422
    assert client.get("/api/runs?limit=501").status_code == 422
    assert client.get("/api/runs?limit=1").status_code == 200
    assert client.get("/api/runs?limit=500").status_code == 200


def test_list_runs_serves_unchanged_runs_from_cache_across_requests(
    monkeypatch, tmp_path
):
    """Warm GET /api/runs polls skip json.loads across fresh RunLogger.for_tenant()."""
    from agentic_v2.workflows import run_logger as rl_mod

    rl_mod.clear_metadata_cache()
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


def test_list_runs_cursor_pagination_and_filters(monkeypatch, tmp_path):
    """GET /api/runs returns X-Next-Cursor/X-Total-Matched and filters past 50 runs."""
    from agentic_v2.workflows import run_logger as rl_mod

    rl_mod.clear_metadata_cache()
    tenant_dir = tmp_path / "default"
    tenant_dir.mkdir(parents=True, exist_ok=True)

    # 60 newer success runs + 2 older cancelled runs (both spellings).
    for idx in range(60):
        ts = f"20260520T00{idx:02d}00Z"
        payload = {
            "run_id": f"succ-{idx:02d}",
            "workflow_name": "code_review",
            "status": "success",
            "start_time": f"2026-05-20T00:{idx:02d}:00+00:00",
            "steps": [],
        }
        (tenant_dir / f"{ts}_code_review_succ-{idx:02d}_success.json").write_text(
            json.dumps(payload), encoding="utf-8"
        )

    for fname, rid, st, start in [
        (
            "20260501T080000Z_doc_audit_can-1_cancelled.json",
            "can-1",
            "cancelled",
            "2026-05-01T08:00:00+00:00",
        ),
        (
            "20260502T080000Z_doc_audit_can-2_canceled.json",
            "can-2",
            "canceled",
            "2026-05-02T08:00:00+00:00",
        ),
    ]:
        (tenant_dir / fname).write_text(
            json.dumps(
                {
                    "run_id": rid,
                    "workflow_name": "doc_audit",
                    "status": st,
                    "start_time": start,
                    "steps": [],
                }
            ),
            encoding="utf-8",
        )

    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))
    client = TestClient(make_configured_app())

    r1 = client.get("/api/runs", params={"limit": 50})
    assert r1.status_code == 200
    assert r1.headers["X-Total-Matched"] == "62"
    cursor1 = r1.headers.get("X-Next-Cursor")
    assert cursor1
    page1_ids = [item["run_id"] for item in r1.json()]
    assert len(page1_ids) == 50

    r2 = client.get("/api/runs", params={"limit": 50, "cursor": cursor1})
    assert r2.status_code == 200
    assert r2.headers["X-Total-Matched"] == "62"
    assert "X-Next-Cursor" not in r2.headers
    page2_ids = [item["run_id"] for item in r2.json()]
    assert len(page2_ids) == 12
    assert len(set(page1_ids) | set(page2_ids)) == 62

    # Status=cancelled finds both older runs past the 50-run boundary.
    rc = client.get(
        "/api/runs",
        params={
            "status": "cancelled",
            "q": "can-",
            "since": "2026-05-01T00:00:00Z",
            "until": "2026-05-03T00:00:00Z",
        },
    )
    assert rc.status_code == 200
    assert rc.headers["X-Total-Matched"] == "2"
    assert {item["run_id"] for item in rc.json()} == {"can-1", "can-2"}

    # Invalid cursor or date returns 422.
    assert client.get("/api/runs", params={"cursor": "bad!!!cursor"}).status_code == 422
    assert client.get("/api/runs", params={"since": "not-a-date"}).status_code == 422


def test_export_runs_json_csv_formula_escaping_truncation_and_audit(
    monkeypatch, tmp_path
):
    """GET /api/runs/export exports JSON/CSV, escapes formulas, caps rows, and audits."""
    import csv
    import io

    from agentic_v2.workflows import run_logger as rl_mod

    rl_mod.clear_metadata_cache()
    tenant_dir = tmp_path / "default"
    tenant_dir.mkdir(parents=True, exist_ok=True)
    audit_path = tmp_path / "audit.jsonl"

    records_to_write = [
        (
            "20260520T010000Z_wf_a_run1_failed.json",
            {
                "run_id": "=CMD|'/C calc'!A0",
                "workflow_name": "+dangerous_wf",
                "status": "failed",
                "start_time": "2026-05-20T01:00:00+00:00",
                "total_duration_ms": 1200.0,
                "steps": [],
            },
        ),
        (
            "20260520T020000Z_wf_b_run2_failed.json",
            {
                "run_id": "-negative-id",
                "workflow_name": "@at_wf",
                "status": "failed",
                "start_time": "2026-05-20T02:00:00+00:00",
                "total_duration_ms": 800.0,
                "steps": [],
            },
        ),
        (
            "20260520T030000Z_wf_c_run3_success.json",
            {
                "run_id": "safe-run",
                "workflow_name": "safe_wf",
                "status": "success",
                "start_time": "2026-05-20T03:00:00+00:00",
                "total_duration_ms": 500.0,
                "steps": [],
            },
        ),
    ]
    for fname, payload in records_to_write:
        (tenant_dir / fname).write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))
    app = make_configured_app()
    app.state.audit_logger = AuditLogger(FileAuditStore(audit_path), enabled=True)
    client = TestClient(app)

    # Filtered CSV export escapes formula prefixes.
    csv_resp = client.get(
        "/api/runs/export", params={"format": "csv", "status": "failed"}
    )
    assert csv_resp.status_code == 200
    assert "attachment" in csv_resp.headers["Content-Disposition"]
    assert csv_resp.headers["X-Total-Matched"] == "2"
    assert csv_resp.headers["X-Export-Truncated"] == "false"

    rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
    assert len(rows) == 2
    by_wf = {row["workflow_name"]: row for row in rows}
    assert "'+dangerous_wf" in by_wf
    assert by_wf["'+dangerous_wf"]["run_id"] == "'=CMD|'/C calc'!A0"
    assert "'@at_wf" in by_wf
    assert by_wf["'@at_wf"]["run_id"] == "'-negative-id"

    # Truncation header when matched rows exceed cap.
    monkeypatch.setattr(runs_routes, "_MAX_EXPORT_ROWS", 2)
    json_resp = client.get("/api/runs/export", params={"format": "json"})
    assert json_resp.status_code == 200
    assert "attachment" in json_resp.headers["Content-Disposition"]
    assert json_resp.headers["X-Total-Matched"] == "3"
    assert json_resp.headers["X-Export-Truncated"] == "true"
    assert len(json.loads(json_resp.text)) == 2

    audit_events = [
        json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()
    ]
    assert [e["target"]["type"] for e in audit_events] == ["run.export", "run.export"]
    assert audit_events[1]["metadata"]["truncated"] is True


def test_export_single_run_trace_json_csv_and_tenant_isolation(monkeypatch, tmp_path):
    """GET /api/runs/{filename}/export downloads JSON/CSV trace with tenant isolation."""
    import csv
    import io

    from agentic_v2.workflows import run_logger as rl_mod

    rl_mod.clear_metadata_cache()
    tenant_a = tmp_path / "tenant-a"
    tenant_b = tmp_path / "tenant-b"
    tenant_a.mkdir(parents=True, exist_ok=True)
    tenant_b.mkdir(parents=True, exist_ok=True)

    run_filename = "20260520T040000Z_code_review_trace-1_failed.json"
    payload = {
        "run_id": "trace-1",
        "workflow_name": "code_review",
        "status": "failed",
        "start_time": "2026-05-20T04:00:00+00:00",
        "steps": [
            {
                "step_name": "fetch_diff",
                "status": "success",
                "duration_ms": 320.0,
                "tokens_used": 150,
                "model_used": "gpt-4o",
                "tier": 1,
                "error": None,
            },
            {
                "step_name": "verify",
                "status": "failed",
                "duration_ms": 890.0,
                "tokens_used": 420,
                "model_used": "claude-sonnet",
                "tier": 2,
                "error": '=HYPERLINK("http://evil","click")',
            },
        ],
    }
    (tenant_a / run_filename).write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))
    app = make_configured_app()
    app.dependency_overrides.pop(get_tenant_context, None)
    client = TestClient(app)

    # Tenant A can export JSON and CSV traces.
    json_resp = client.get(
        f"/api/runs/{run_filename}/export",
        params={"format": "json"},
        headers={"X-Tenant-ID": "tenant-a"},
    )
    assert json_resp.status_code == 200
    assert 'filename="trace-1.json"' in json_resp.headers["Content-Disposition"]
    parsed = json.loads(json_resp.text)
    assert parsed["run_id"] == "trace-1"
    assert len(parsed["steps"]) == 2

    csv_resp = client.get(
        f"/api/runs/{run_filename}/export",
        params={"format": "csv"},
        headers={"X-Tenant-ID": "tenant-a"},
    )
    assert csv_resp.status_code == 200
    assert 'filename="trace-1-steps.csv"' in csv_resp.headers["Content-Disposition"]
    rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
    assert len(rows) == 2
    assert rows[0]["step_name"] == "fetch_diff"
    assert rows[0]["tokens_used"] == "150"
    assert rows[1]["step_name"] == "verify"
    assert rows[1]["error"].startswith("'=")

    # Tenant B cannot see or export Tenant A's run (list export or single trace export).
    b_list = client.get(
        "/api/runs/export",
        params={"format": "json"},
        headers={"X-Tenant-ID": "tenant-b"},
    )
    assert b_list.status_code == 200
    assert json.loads(b_list.text) == []

    b_trace = client.get(
        f"/api/runs/{run_filename}/export",
        params={"format": "json"},
        headers={"X-Tenant-ID": "tenant-b"},
    )
    assert b_trace.status_code == 404


def test_runs_summary_supports_scoped_filters_and_status_facets(monkeypatch, tmp_path):
    """GET /api/runs/summary filters by workflow, q, since, until and returns all status buckets."""
    from agentic_v2.workflows import run_logger as rl_mod

    rl_mod.clear_metadata_cache()
    tenant_dir = tmp_path / "default"
    tenant_dir.mkdir(parents=True, exist_ok=True)
    fixtures = [
        (
            "20260510T100000Z_code_review_s1_completed.json",
            {
                "run_id": "s1-match",
                "workflow_name": "code_review",
                "status": "completed",
                "start_time": "2026-05-10T10:00:00+00:00",
                "steps": [],
            },
        ),
        (
            "20260511T100000Z_code_review_f1_error.json",
            {
                "run_id": "f1-match",
                "workflow_name": "code_review",
                "status": "error",
                "start_time": "2026-05-11T10:00:00+00:00",
                "steps": [],
            },
        ),
        (
            "20260512T100000Z_code_review_r1_in_progress.json",
            {
                "run_id": "r1-match",
                "workflow_name": "code_review",
                "status": "in_progress",
                "start_time": "2026-05-12T10:00:00+00:00",
                "steps": [],
            },
        ),
        (
            "20260513T100000Z_code_review_c1_canceled.json",
            {
                "run_id": "c1-match",
                "workflow_name": "code_review",
                "status": "canceled",
                "start_time": "2026-05-13T10:00:00+00:00",
                "steps": [],
            },
        ),
        (
            "20260501T100000Z_doc_audit_old_success.json",
            {
                "run_id": "old-other",
                "workflow_name": "doc_audit",
                "status": "success",
                "start_time": "2026-05-01T10:00:00+00:00",
                "steps": [],
            },
        ),
    ]
    for fname, payload in fixtures:
        (tenant_dir / fname).write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))
    client = TestClient(make_configured_app())

    resp = client.get(
        "/api/runs/summary",
        params={
            "workflow": "code_review",
            "q": "match",
            "since": "2026-05-10T00:00:00Z",
            "until": "2026-05-14T00:00:00Z",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["total_runs"] == 4
    assert body["success"] == 1
    assert body["failed"] == 1
    assert body["running"] == 1
    assert body["cancelled"] == 1

    # Zero-match response still returns defaulted zero fields for wire compatibility.
    empty_resp = client.get("/api/runs/summary", params={"q": "no-such-run"})
    assert empty_resp.status_code == 200
    empty_body = empty_resp.json()
    assert empty_body["total_runs"] == 0
    assert empty_body["success"] == 0
    assert empty_body["failed"] == 0
    assert empty_body["running"] == 0
    assert empty_body["cancelled"] == 0

    # Invalid since/until timestamps return 422.
    bad_resp = client.get("/api/runs/summary", params={"since": "bad-ts"})
    assert bad_resp.status_code == 422


def test_list_runs_include_total_false_omits_total_header_and_bounds_parses(
    monkeypatch, tmp_path
):
    """GET /api/runs?include_total=false omits X-Total-Matched and stops at limit+1."""
    from agentic_v2.workflows import run_logger as rl_mod

    rl_mod.clear_metadata_cache()
    tenant_dir = tmp_path / "default"
    tenant_dir.mkdir(parents=True, exist_ok=True)

    for idx in range(25):
        ts = f"20260520T00{idx:02d}00Z"
        _write_run_file(
            tenant_dir,
            f"{ts}_code_review_run-{idx:02d}_completed.json",
            f"run-{idx:02d}",
        )

    monkeypatch.setattr(runs_routes, "run_logger", RunLogger(runs_dir=tmp_path))
    client = TestClient(make_configured_app())

    loads_calls = 0
    real_loads = json.loads

    def _counting_loads(*args, **kwargs):
        nonlocal loads_calls
        loads_calls += 1
        return real_loads(*args, **kwargs)

    monkeypatch.setattr(rl_mod.json, "loads", _counting_loads)

    r1 = client.get("/api/runs", params={"limit": 5, "include_total": "false"})
    assert loads_calls == 6
    assert r1.status_code == 200
    assert "X-Total-Matched" not in r1.headers
    cursor1 = r1.headers.get("X-Next-Cursor")
    assert cursor1
    assert [item["run_id"] for item in r1.json()] == [
        f"run-{idx:02d}" for idx in range(24, 19, -1)
    ]

    # Cold cursor fetch also stops at limit + 1 and omits X-Total-Matched.
    rl_mod.clear_metadata_cache()
    loads_calls = 0
    r2 = client.get(
        "/api/runs",
        params={"limit": 5, "cursor": cursor1, "include_total": "false"},
    )
    assert loads_calls == 6
    assert r2.status_code == 200
    assert "X-Total-Matched" not in r2.headers
    assert r2.headers.get("X-Next-Cursor")
    assert [item["run_id"] for item in r2.json()] == [
        f"run-{idx:02d}" for idx in range(19, 14, -1)
    ]

    # Default GET /api/runs preserves exact X-Total-Matched.
    r_default = client.get("/api/runs", params={"limit": 5})
    assert r_default.status_code == 200
    assert r_default.headers["X-Total-Matched"] == "25"
    assert r_default.headers.get("X-Next-Cursor")
