"""Tests for DELETE /api/runs/{filename}, POST /api/runs/bulk-cancel, and POST /api/runs/bulk-delete."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agentic_v2.contracts import StepResult, StepStatus, WorkflowResult
from agentic_v2.core.tenant import TenantContext, get_tenant_context
from agentic_v2.server.app import create_app
from agentic_v2.server.approval_queue import ApprovalQueue
from agentic_v2.server.routes import runs as runs_routes
from agentic_v2.server.run_registry import ActiveRunEntry, run_registry
from agentic_v2.workflows.run_logger import (
    _DIR_FILES_INDEX,
    _METADATA_CACHE,
    _RUN_ID_INDEX,
    RunLogger,
    clear_metadata_cache,
)


class _DummyTask:
    def __init__(self) -> None:
        self.cancelled_called = False

    def done(self) -> bool:
        return False

    def cancel(self) -> bool:
        self.cancelled_called = True
        return True


def _persist_run(
    runs_dir: Path,
    *,
    run_id: str,
    status: StepStatus,
    workflow_name: str = "demo_wf",
) -> Path:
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
    return logger.log(wf_result)


def _setup_app(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> tuple[Any, dict[str, Path], dict[str, str], list[tuple[str, dict[str, Any]]]]:
    monkeypatch.setenv("AGENTIC_API_KEY", "")
    monkeypatch.setenv("AGENTIC_DEV_MODE", "true")
    clear_metadata_cache()

    tenant_dirs: dict[str, Path] = {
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

    active_tenant = {"id": "tenant-a"}
    app = create_app()
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        tenant_id=active_tenant["id"], source="test"
    )
    return app, tenant_dirs, active_tenant, audit_events


def test_run_logger_delete_run_evicts_metadata_caches(tmp_path: Path) -> None:
    """Deleting a run removes the JSON file and evicts all metadata cache indexes."""
    clear_metadata_cache()
    runs_dir = tmp_path / "runs"
    path = _persist_run(runs_dir, run_id="run-cache-1", status=StepStatus.FAILED)

    logger = RunLogger(runs_dir=runs_dir)
    # Populate cache & secondary indexes.
    assert len(logger.list_run_summaries()) == 1
    assert logger.resolve_run_path("run-cache-1") == path

    resolved_key = str(path.resolve())
    dir_key = str(path.resolve().parent)
    assert resolved_key in _METADATA_CACHE
    assert resolved_key in _DIR_FILES_INDEX.get(dir_key, set())
    assert resolved_key in _RUN_ID_INDEX.get(dir_key, {}).get("run-cache-1", set())

    assert logger.delete_run(path) is True
    assert not path.exists()
    assert resolved_key not in _METADATA_CACHE
    assert resolved_key not in _DIR_FILES_INDEX.get(dir_key, set())
    assert "run-cache-1" not in _RUN_ID_INDEX.get(dir_key, {})
    assert logger.list_run_summaries() == []
    assert logger.resolve_run_path("run-cache-1") is None

    # Deleting an already removed file returns False without raising.
    assert logger.delete_run(path) is False


def test_run_logger_delete_run_rejects_path_outside_base(tmp_path: Path) -> None:
    """RunLogger.delete_run rejects paths outside base_runs_dir."""
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir(parents=True)
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")

    logger = RunLogger(runs_dir=runs_dir)
    with pytest.raises(ValueError, match="outside base runs directory"):
        logger.delete_run(outside)
    assert outside.exists()


def test_delete_single_run_success_active_conflict_and_tenant_isolation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """DELETE /api/runs/{filename} enforces tenant isolation, active protection, and cache eviction."""
    app, tenant_dirs, active_tenant, audit_events = _setup_app(monkeypatch, tmp_path)

    failed_path = _persist_run(
        tenant_dirs["tenant-a"], run_id="run-del-1", status=StepStatus.FAILED
    )
    active_path = _persist_run(
        tenant_dirs["tenant-a"], run_id="run-active-1", status=StepStatus.RUNNING
    )
    other_path = _persist_run(
        tenant_dirs["tenant-b"], run_id="run-other-1", status=StepStatus.FAILED
    )

    with TestClient(app) as client:
        dummy_task = _DummyTask()
        run_registry._active["run-active-1"] = ActiveRunEntry(
            run_id="run-active-1",
            tenant_id="tenant-a",
            task=dummy_task,  # type: ignore[arg-type]
        )
        try:
            # Verify both runs appear before delete.
            before_list = client.get("/api/runs")
            assert before_list.status_code == 200
            assert len(before_list.json()) == 2

            # Cross-tenant delete fails closed as 404 without deleting file.
            resp_cross = client.delete(f"/api/runs/{other_path.name}")
            assert resp_cross.status_code == 404
            assert other_path.exists()

            # Path traversal fails closed (404 without SPA catch-all, 405 with SPA catch-all).
            resp_trav = client.delete("/api/runs/..%2Ftenant-b%2Fother.json")
            assert resp_trav.status_code in {404, 405}

            # Active run cannot be deleted by filename or by run_id -> 409.
            resp_active_file = client.delete(f"/api/runs/{active_path.name}")
            assert resp_active_file.status_code == 409
            assert active_path.exists()

            resp_active_id = client.delete("/api/runs/run-active-1")
            assert resp_active_id.status_code == 409

            # Cross-tenant active run fails closed as 404 (not 409).
            active_tenant["id"] = "tenant-b"
            resp_cross_active = client.delete("/api/runs/run-active-1")
            assert resp_cross_active.status_code == 404
            active_tenant["id"] = "tenant-a"

            # Terminal run owned by tenant-a deletes cleanly.
            resp_ok = client.delete(f"/api/runs/{failed_path.name}")
            assert resp_ok.status_code == 200
            body = resp_ok.json()
            assert body["filename"] == failed_path.name
            assert body["run_id"] == "run-del-1"
            assert body["deleted"] is True
            assert not failed_path.exists()

            # Cache evicted: list & summary reflect deletion immediately.
            after_list = client.get("/api/runs")
            assert after_list.status_code == 200
            assert len(after_list.json()) == 1
            after_summary = client.get("/api/runs/summary")
            assert after_summary.status_code == 200
            assert after_summary.json()["total_runs"] == 1

            # Second delete returns 404.
            assert client.delete(f"/api/runs/{failed_path.name}").status_code == 404
        finally:
            run_registry._active.pop("run-active-1", None)

    deleted_audits = [e for e in audit_events if e[0] == "workflow.run_deleted"]
    assert any(
        e[1]["run_id"] == "run-del-1" and e[1]["tenant_id"] == "tenant-a"
        for e in deleted_audits
    )


def test_bulk_cancel_runs_outcomes_approvals_tenant_isolation_and_cap(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """POST /api/runs/bulk-cancel cancels active runs, denies approvals, skips terminal, and isolates tenants."""
    app, tenant_dirs, _active_tenant, audit_events = _setup_app(monkeypatch, tmp_path)

    _persist_run(tenant_dirs["tenant-a"], run_id="done-run", status=StepStatus.SUCCESS)
    _persist_run(
        tenant_dirs["tenant-a"], run_id="cancelled-run", status=StepStatus.CANCELLED
    )
    _persist_run(
        tenant_dirs["tenant-b"], run_id="other-tenant-done", status=StepStatus.SUCCESS
    )

    task_a1 = _DummyTask()
    task_a2 = _DummyTask()
    task_b = _DummyTask()
    entry_a1 = ActiveRunEntry(
        run_id="live-a1", tenant_id="tenant-a", task=task_a1  # type: ignore[arg-type]
    )
    entry_a2 = ActiveRunEntry(
        run_id="live-a2", tenant_id="tenant-a", task=task_a2  # type: ignore[arg-type]
    )
    entry_a2.stop_event.set()  # already cancelling
    entry_b = ActiveRunEntry(
        run_id="live-b1", tenant_id="tenant-b", task=task_b  # type: ignore[arg-type]
    )

    denied_runs: list[str] = []
    queue = ApprovalQueue()
    monkeypatch.setattr(queue, "deny_run", lambda rid: denied_runs.append(rid) or 0)

    with TestClient(app) as client:
        app.state.approval_queue = queue
        run_registry._active["live-a1"] = entry_a1
        run_registry._active["live-a2"] = entry_a2
        run_registry._active["live-b1"] = entry_b
        try:
            # Validation: empty list -> 422
            assert (
                client.post("/api/runs/bulk-cancel", json={"run_ids": []}).status_code
                == 422
            )
            # Validation: >200 cap -> 422
            too_many = [f"run-{i}" for i in range(201)]
            assert (
                client.post(
                    "/api/runs/bulk-cancel", json={"run_ids": too_many}
                ).status_code
                == 422
            )

            resp = client.post(
                "/api/runs/bulk-cancel",
                json={
                    "run_ids": [
                        "live-a1",
                        "live-a2",
                        "done-run",
                        "cancelled-run",
                        "live-b1",
                        "other-tenant-done",
                        "missing-run",
                        "live-a1",  # duplicate should be deduplicated
                    ]
                },
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["total"] == 7
            assert data["succeeded_count"] == 1
            assert data["skipped_count"] == 3
            assert data["failed_count"] == 3

            assert [item["id"] for item in data["succeeded"]] == ["live-a1"]
            assert [item["id"] for item in data["skipped"]] == [
                "live-a2",
                "done-run",
                "cancelled-run",
            ]
            # Cross-tenant active, cross-tenant persisted, and unknown all fail closed identically.
            assert [item["id"] for item in data["failed"]] == [
                "live-b1",
                "other-tenant-done",
                "missing-run",
            ]
            assert all(item["reason"] == "Run not found" for item in data["failed"])

            assert task_a1.cancelled_called is True
            assert task_b.cancelled_called is False
            assert denied_runs == ["live-a1"]
        finally:
            for rid in ("live-a1", "live-a2", "live-b1"):
                run_registry._active.pop(rid, None)

    cancelled_audits = [e for e in audit_events if e[0] == "workflow.run_cancelled"]
    assert any(
        e[1]["run_id"] == "live-a1" and e[1]["metadata"].get("bulk") is True
        for e in cancelled_audits
    )


def test_bulk_delete_runs_outcomes_active_protection_tenant_isolation_and_cap(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """POST /api/runs/bulk-delete deletes terminal runs, skips active runs, evicts cache, and isolates tenants."""
    app, tenant_dirs, _active_tenant, audit_events = _setup_app(monkeypatch, tmp_path)

    f1 = _persist_run(
        tenant_dirs["tenant-a"], run_id="fail-1", status=StepStatus.FAILED
    )
    f2 = _persist_run(
        tenant_dirs["tenant-a"], run_id="fail-2", status=StepStatus.FAILED
    )
    active_file = _persist_run(
        tenant_dirs["tenant-a"], run_id="active-a", status=StepStatus.RUNNING
    )
    other_file = _persist_run(
        tenant_dirs["tenant-b"], run_id="other-b", status=StepStatus.FAILED
    )

    task_a = _DummyTask()
    task_b = _DummyTask()
    with TestClient(app) as client:
        run_registry._active["active-a"] = ActiveRunEntry(
            run_id="active-a", tenant_id="tenant-a", task=task_a  # type: ignore[arg-type]
        )
        run_registry._active["active-b"] = ActiveRunEntry(
            run_id="active-b", tenant_id="tenant-b", task=task_b  # type: ignore[arg-type]
        )
        try:
            # Validation: empty list -> 422
            assert (
                client.post("/api/runs/bulk-delete", json={"filenames": []}).status_code
                == 422
            )
            # Validation: >200 cap -> 422
            too_many = [f"run-{i}.json" for i in range(201)]
            assert (
                client.post(
                    "/api/runs/bulk-delete", json={"filenames": too_many}
                ).status_code
                == 422
            )

            # Warm metadata cache
            assert len(client.get("/api/runs").json()) == 3

            traversal_id = f"../tenant-b/{other_file.name}"
            resp = client.post(
                "/api/runs/bulk-delete",
                json={
                    "filenames": [
                        f1.name,
                        f2.name,
                        active_file.name,
                        "active-a",
                        other_file.name,
                        traversal_id,
                        "active-b",
                        "does-not-exist.json",
                    ]
                },
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["total"] == 8
            assert data["succeeded_count"] == 2
            assert data["skipped_count"] == 2
            assert data["failed_count"] == 4

            assert [item["id"] for item in data["succeeded"]] == [f1.name, f2.name]
            assert [item["id"] for item in data["skipped"]] == [
                active_file.name,
                "active-a",
            ]
            assert all(
                "active" in (item["reason"] or "").lower() for item in data["skipped"]
            )
            assert [item["id"] for item in data["failed"]] == [
                other_file.name,
                traversal_id,
                "active-b",
                "does-not-exist.json",
            ]
            assert all(item["reason"] == "Run not found" for item in data["failed"])

            assert not f1.exists()
            assert not f2.exists()
            assert active_file.exists()
            assert other_file.exists()

            # Cache evicted: only active_file remains in tenant-a list & summary.
            remaining = client.get("/api/runs").json()
            assert len(remaining) == 1
            assert remaining[0]["filename"] == active_file.name
            assert client.get("/api/runs/summary").json()["total_runs"] == 1
        finally:
            for rid in ("active-a", "active-b"):
                run_registry._active.pop(rid, None)

    deleted_audits = [e for e in audit_events if e[0] == "workflow.run_deleted"]
    assert len(deleted_audits) == 2
    assert all(e[1]["metadata"].get("bulk") is True for e in deleted_audits)


def test_bulk_cancel_and_delete_single_fsync_and_single_scan_for_50_missing_ids(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """bulk_cancel_runs and bulk_delete_runs fsync <=1 time and scan <=1 time for 50 missing IDs."""
    import json
    import os

    from agentic_v2.server import audit_log as audit_log_mod
    from agentic_v2.server.audit_log import (
        AuditLogger,
        FileAuditStore,
        verify_audit_chain,
    )

    monkeypatch.setenv("AGENTIC_API_KEY", "")
    monkeypatch.setenv("AGENTIC_DEV_MODE", "true")
    clear_metadata_cache()

    tenant_dir = tmp_path / "tenant-a"
    monkeypatch.setattr(
        runs_routes,
        "_tenant_run_logger",
        lambda _tenant: RunLogger(runs_dir=tenant_dir),
    )

    # Persist 20 runs on disk.
    persisted_paths = [
        _persist_run(tenant_dir, run_id=f"persisted-{i:03d}", status=StepStatus.FAILED)
        for i in range(20)
    ]

    audit_path = tmp_path / "bulk_audit.jsonl"
    app = create_app()
    app.dependency_overrides[get_tenant_context] = lambda: TenantContext(
        tenant_id="tenant-a", source="test"
    )

    fsync_calls = 0
    real_fsync = os.fsync

    def spy_fsync(fd: int) -> None:
        nonlocal fsync_calls
        fsync_calls += 1
        real_fsync(fd)

    scan_calls = 0
    real_scan = RunLogger._scan_dir_json_entries

    def spy_scan(self_rl: RunLogger, directory: Path, **kwargs: Any) -> Any:
        nonlocal scan_calls
        scan_calls += 1
        return real_scan(self_rl, directory, **kwargs)

    monkeypatch.setattr(audit_log_mod.os, "fsync", spy_fsync)
    monkeypatch.setattr(RunLogger, "_scan_dir_json_entries", spy_scan)

    missing_ids = [f"missing-{i:03d}" for i in range(50)]
    active_ids = [f"active-{i:02d}" for i in range(10)]

    with TestClient(app) as client:
        app.state.audit_logger = AuditLogger(FileAuditStore(audit_path), enabled=True)
        for rid in active_ids:
            run_registry._active[rid] = ActiveRunEntry(
                run_id=rid,
                tenant_id="tenant-a",
                task=_DummyTask(),  # type: ignore[arg-type]
            )
        try:
            fsync_calls = 0
            scan_calls = 0
            cancel_resp = client.post(
                "/api/runs/bulk-cancel",
                json={
                    "run_ids": [
                        *active_ids,
                        *[f"persisted-{i:03d}" for i in range(10)],
                        *missing_ids,
                    ]
                },
            )
            assert cancel_resp.status_code == 200
            cancel_data = cancel_resp.json()
            assert cancel_data["succeeded_count"] == 10
            assert cancel_data["skipped_count"] == 10
            assert cancel_data["failed_count"] == 50
            assert fsync_calls == 1
            assert scan_calls == 1

            fsync_calls = 0
            scan_calls = 0
            delete_resp = client.post(
                "/api/runs/bulk-delete",
                json={
                    "filenames": [
                        *[p.name for p in persisted_paths[:10]],
                        *missing_ids,
                    ]
                },
            )
            assert delete_resp.status_code == 200
            delete_data = delete_resp.json()
            assert delete_data["succeeded_count"] == 10
            assert delete_data["failed_count"] == 50
            assert fsync_calls == 1
            assert scan_calls == 1
        finally:
            for rid in active_ids:
                run_registry._active.pop(rid, None)

    records = [
        json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()
    ]
    assert len(records) == 20
    assert verify_audit_chain(records) is True
    assert sum(1 for r in records if r["event_type"] == "workflow.run_cancelled") == 10
    assert sum(1 for r in records if r["event_type"] == "workflow.run_deleted") == 10
    assert all(r["metadata"].get("bulk") is True for r in records)


def test_bulk_cancel_and_delete_do_not_call_load_run_when_metadata_cache_warm(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Warm _METADATA_CACHE avoids RunLogger.load_run in bulk_cancel_runs and bulk_delete_runs."""
    app, tenant_dirs, _active_tenant, _audit_events = _setup_app(monkeypatch, tmp_path)

    p_done = _persist_run(
        tenant_dirs["tenant-a"], run_id="warm-done-1", status=StepStatus.SUCCESS
    )
    p_cancelled = _persist_run(
        tenant_dirs["tenant-a"], run_id="warm-cancelled-1", status=StepStatus.CANCELLED
    )
    p_failed = _persist_run(
        tenant_dirs["tenant-a"], run_id="warm-failed-1", status=StepStatus.FAILED
    )

    with TestClient(app) as client:
        # Warm _METADATA_CACHE and _RUN_ID_INDEX.
        assert len(client.get("/api/runs").json()) == 3

        def _forbid_load_run(_self: RunLogger, path: Path) -> dict[str, Any]:
            raise AssertionError(
                f"RunLogger.load_run must not be called when cache is warm: {path}"
            )

        monkeypatch.setattr(RunLogger, "load_run", _forbid_load_run)

        cancel_resp = client.post(
            "/api/runs/bulk-cancel",
            json={"run_ids": ["warm-done-1", p_cancelled.name]},
        )
        assert cancel_resp.status_code == 200
        cancel_data = cancel_resp.json()
        assert cancel_data["skipped_count"] == 2
        assert cancel_data["failed_count"] == 0

        delete_resp = client.post(
            "/api/runs/bulk-delete",
            json={"filenames": [p_done.name, "warm-failed-1"]},
        )
        assert delete_resp.status_code == 200
        delete_data = delete_resp.json()
        assert delete_data["succeeded_count"] == 2
        assert delete_data["failed_count"] == 0
        assert not p_done.exists()
        assert not p_failed.exists()


def test_bulk_cancel_audits_accepted_runs_when_disk_scan_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An accepted cancellation is audited even if resolving the other IDs fails."""
    app, _tenant_dirs, _active_tenant, audit_events = _setup_app(monkeypatch, tmp_path)

    def _fail_scan(_self: RunLogger, _ids: Any) -> Any:
        raise OSError("disk unavailable")

    monkeypatch.setattr(RunLogger, "resolve_run_paths_batch", _fail_scan)
    with TestClient(app, raise_server_exceptions=False) as client:
        run_registry._active["live-1"] = ActiveRunEntry(
            run_id="live-1",
            tenant_id="tenant-a",
            task=_DummyTask(),  # type: ignore[arg-type]
        )
        try:
            resp = client.post(
                "/api/runs/bulk-cancel", json={"run_ids": ["live-1", "other"]}
            )
        finally:
            run_registry._active.pop("live-1", None)

    assert resp.status_code == 500
    assert [e[0] for e in audit_events] == ["workflow.run_cancelled"]


def test_bulk_delete_audits_finished_deletes_when_a_later_one_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Deletes that finished are audited even if a later file cannot be removed."""
    app, tenant_dirs, _active_tenant, audit_events = _setup_app(monkeypatch, tmp_path)
    first = _persist_run(
        tenant_dirs["tenant-a"], run_id="gone-1", status=StepStatus.FAILED
    )
    locked = _persist_run(
        tenant_dirs["tenant-a"], run_id="locked-1", status=StepStatus.FAILED
    )
    real_delete = RunLogger.delete_run

    def _delete_or_fail(self_rl: RunLogger, path: Path) -> bool:
        if path.name == locked.name:
            raise PermissionError("file is locked")
        return real_delete(self_rl, path)

    monkeypatch.setattr(RunLogger, "delete_run", _delete_or_fail)
    with TestClient(app, raise_server_exceptions=False) as client:
        resp = client.post(
            "/api/runs/bulk-delete",
            json={"filenames": [first.name, locked.name]},
        )

    assert resp.status_code == 500
    assert not first.exists()
    assert locked.exists()
    assert [e[1]["run_id"] for e in audit_events] == ["gone-1"]
