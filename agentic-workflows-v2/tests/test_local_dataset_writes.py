"""Tests for tenant-scoped local dataset creation and sample append endpoints."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agentic_v2.core import tenant as tenant_mod
from agentic_v2.langchain.config import InputConfig, OutputConfig, WorkflowConfig
from agentic_v2.server import datasets as datasets_mod
from agentic_v2.server.evaluation import (
    append_local_dataset_sample,
    match_workflow_dataset,
)
from agentic_v2.server.routes import evaluation_routes
from tests._server_test_helpers import make_configured_app


@pytest.fixture
def isolated_dataset_roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect tenant_dataset_dir and _WORKSPACE_ROOT into tmp_path."""
    datasets_root = tmp_path / "datasets"
    datasets_root.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(tenant_mod, "_DEFAULT_DATASETS_DIR", datasets_root)
    monkeypatch.setattr(datasets_mod, "_WORKSPACE_ROOT", tmp_path)
    datasets_mod._clear_local_dataset_cache()
    yield tmp_path
    datasets_mod._clear_local_dataset_cache()


def _make_tenant_app(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Create a FastAPI test app that resolves X-Tenant-ID headers."""
    monkeypatch.setenv("REPLAY_STORE_BACKEND", "memory")
    app = make_configured_app()
    # Allow X-Tenant-ID header scoping instead of fixed FAKE_TENANT override.
    app.dependency_overrides.pop(tenant_mod.get_tenant_context, None)
    return app


def test_create_local_dataset_and_append_sample_updates_catalog_and_audits(
    isolated_dataset_roots: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /api/eval/datasets/local and .../samples write atomically and invalidate cache."""
    audit_events: list[dict[str, Any]] = []

    async def _fake_audit(
        _request: Any,
        event_type: str,
        *,
        outcome: str = "success",
        target: dict[str, Any] | None = None,
        tenant_id: str | None = None,
        metadata: dict[str, Any] | None = None,
        **_kwargs: Any,
    ) -> None:
        audit_events.append(
            {
                "event_type": event_type,
                "outcome": outcome,
                "target": target,
                "tenant_id": tenant_id,
                "metadata": metadata,
            }
        )

    monkeypatch.setattr(evaluation_routes, "audit_request_event", _fake_audit)
    app = _make_tenant_app(monkeypatch)

    headers = {"X-Tenant-ID": "acme"}
    with TestClient(app) as client:
        # 1. Create a new local dataset with an initial sample.
        create_resp = client.post(
            "/api/eval/datasets/local",
            headers=headers,
            json={
                "name": "Code Review Regressions!",
                "description": "Captured failed auth middleware reviews",
                "sample": {
                    "inputs": {
                        "code_file": "src/auth/middleware.ts",
                        "task": "Check JWT expiry validation",
                    },
                    "expected_output": "Flag missing exp claim check in verifyToken().",
                    "source_run_id": "run_8f3a2c",
                    "workflow_name": "code_review_pipeline",
                },
            },
        )
        assert create_resp.status_code == 201, create_resp.text
        created = create_resp.json()
        assert created["dataset"]["id"] == "datasets/acme/code_review_regressions.json"
        assert created["dataset"]["name"] == "Code Review Regressions!"
        assert created["dataset"]["sample_count"] == 1
        assert created["dataset"]["writable"] is True
        assert created["sample_index"] == 0
        assert created["sample"]["source_run_id"] == "run_8f3a2c"
        assert created["sample"]["workflow_name"] == "code_review_pipeline"

        target_file = (
            isolated_dataset_roots
            / "datasets"
            / "acme"
            / "code_review_regressions.json"
        )
        assert target_file.exists()

        # Verify compatibility with match_workflow_dataset.
        wf = WorkflowConfig(
            name="code_review_pipeline",
            inputs={
                "code_file": InputConfig(name="code_file", type="string", required=True)
            },
            outputs={
                "review": OutputConfig(
                    name="review", from_expr="${steps.review.outputs.review}"
                )
            },
        )
        compatible, reasons = match_workflow_dataset(wf, created["sample"])
        assert compatible is True, reasons

        # Verify GET /api/eval/datasets reflects the new dataset immediately.
        list_resp = client.get("/api/eval/datasets", headers=headers)
        assert list_resp.status_code == 200
        local_items = list_resp.json()["local"]
        assert len(local_items) == 1
        assert local_items[0]["id"] == "datasets/acme/code_review_regressions.json"
        assert local_items[0]["sample_count"] == 1
        assert local_items[0]["writable"] is True

        # 2. Append a second sample to the existing local dataset.
        dataset_id = created["dataset"]["id"]
        append_resp = client.post(
            f"/api/eval/datasets/local/{dataset_id}/samples",
            headers=headers,
            json={
                "inputs": {
                    "code_file": "src/auth/refresh.ts",
                    "task": "Verify refresh token rotation",
                },
                "expected_output": {"severity": "high", "issue": "Missing rotation"},
                "source_run_id": "run_9c1b2e",
                "workflow_name": "code_review_pipeline",
            },
        )
        assert append_resp.status_code == 201, append_resp.text
        appended = append_resp.json()
        assert appended["dataset"]["sample_count"] == 2
        assert appended["sample_index"] == 1

        # Verify cache invalidation: GET /api/eval/datasets immediately shows 2 samples.
        list_resp_after = client.get("/api/eval/datasets", headers=headers)
        assert list_resp_after.status_code == 200
        assert list_resp_after.json()["local"][0]["sample_count"] == 2

        # Duplicate dataset name returns 409.
        dup_resp = client.post(
            "/api/eval/datasets/local",
            headers=headers,
            json={"name": "Code Review Regressions!"},
        )
        assert dup_resp.status_code == 409

    # Verify audit events recorded for both mutations.
    assert [e["event_type"] for e in audit_events] == [
        "evaluation.dataset_created",
        "evaluation.dataset_sample_appended",
    ]
    assert audit_events[0]["tenant_id"] == "acme"
    assert audit_events[1]["tenant_id"] == "acme"


def test_dataset_writes_reject_traversal_cross_tenant_fixtures_and_repo_datasets(
    isolated_dataset_roots: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Writes outside tenant_dataset_dir return 400/403 and leave files unchanged."""
    # Create another tenant's dataset and a read-only fixture file.
    other_file = isolated_dataset_roots / "datasets" / "other_tenant" / "private.json"
    other_file.parent.mkdir(parents=True, exist_ok=True)
    other_initial = json.dumps({"samples": [{"id": "s1", "inputs": {"a": 1}}]})
    other_file.write_text(other_initial, encoding="utf-8")

    fixture_file = (
        isolated_dataset_roots
        / "agentic-workflows-v2"
        / "tests"
        / "fixtures"
        / "datasets"
        / "code_review_instruct.json"
    )
    fixture_file.parent.mkdir(parents=True, exist_ok=True)
    fixture_initial = json.dumps([{"id": "f1", "prompt": "review"}])
    fixture_file.write_text(fixture_initial, encoding="utf-8")

    app = _make_tenant_app(monkeypatch)
    headers = {"X-Tenant-ID": "acme"}
    sample_body = {
        "inputs": {"task": "attempt escape"},
        "expected_output": "should fail",
        "source_run_id": "run_bad",
        "workflow_name": "code_review",
    }

    with TestClient(app) as client:
        # 1. Path traversal attempt
        resp_traversal = client.post(
            "/api/eval/datasets/local/datasets/acme/../other_tenant/private.json/samples",
            headers=headers,
            json=sample_body,
        )
        assert resp_traversal.status_code in (400, 403)

        # 2. Direct cross-tenant dataset write
        resp_cross = client.post(
            "/api/eval/datasets/local/datasets/other_tenant/private.json/samples",
            headers=headers,
            json=sample_body,
        )
        assert resp_cross.status_code == 403

        # 3. Read-only fixture root write (even for default tenant)
        resp_fixture = client.post(
            "/api/eval/datasets/local/agentic-workflows-v2/tests/fixtures/datasets/code_review_instruct.json/samples",
            headers={"X-Tenant-ID": "default"},
            json=sample_body,
        )
        assert resp_fixture.status_code == 403

        # 4. Repository dataset ID write
        resp_repo = client.post(
            "/api/eval/datasets/local/humaneval/samples",
            headers=headers,
            json=sample_body,
        )
        assert resp_repo.status_code == 403

        # 5. Invalid dataset name that sanitizes to empty
        resp_bad_name = client.post(
            "/api/eval/datasets/local",
            headers=headers,
            json={"name": "!!!"},
        )
        assert resp_bad_name.status_code == 400

        # 6. Nonexistent dataset inside tenant root returns 404
        resp_missing = client.post(
            "/api/eval/datasets/local/datasets/acme/does_not_exist.json/samples",
            headers=headers,
            json=sample_body,
        )
        assert resp_missing.status_code == 404

    # Disk files must be completely untouched.
    assert other_file.read_text(encoding="utf-8") == other_initial
    assert fixture_file.read_text(encoding="utf-8") == fixture_initial


def test_concurrent_sample_appends_preserve_valid_json_and_all_samples(
    isolated_dataset_roots: Path,
) -> None:
    """Concurrent appends under per-file locking never corrupt JSON or drop samples."""
    target = isolated_dataset_roots / "datasets" / "acme" / "concurrent.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps({"name": "Concurrent", "samples": []}), encoding="utf-8"
    )

    dataset_ref = "datasets/acme/concurrent.json"
    total_writes = 16

    def _append_one(idx: int) -> int:
        _ds, sample_index, _sample = append_local_dataset_sample(
            dataset_ref,
            inputs={"index": idx},
            expected_output=f"expected-{idx}",
            source_run_id=f"run-{idx}",
            workflow_name="test_wf",
            tenant_id="acme",
        )
        return sample_index

    with ThreadPoolExecutor(max_workers=8) as pool:
        indices = list(pool.map(_append_one, range(total_writes)))

    assert sorted(indices) == list(range(total_writes))
    parsed = json.loads(target.read_text(encoding="utf-8"))
    assert len(parsed["samples"]) == total_writes
    seen_inputs = {s["inputs"]["index"] for s in parsed["samples"]}
    assert seen_inputs == set(range(total_writes))


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param([{"id": "g1", "workflow": "code_review"}], id="golden-case-list"),
        pytest.param({"steps": [], "overall_status": "success"}, id="golden-output"),
    ],
)
def test_committed_golden_files_are_not_offered_or_changed(
    isolated_dataset_roots: Path,
    monkeypatch: pytest.MonkeyPatch,
    payload: Any,
) -> None:
    """A run can't be added to a file the eval gate reads from the tenant folder."""
    target = isolated_dataset_roots / "datasets" / "default" / "golden.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    original = json.dumps(payload)
    target.write_text(original, encoding="utf-8")

    app = _make_tenant_app(monkeypatch)
    headers = {"X-Tenant-ID": "default"}
    with TestClient(app) as client:
        listed = client.get("/api/eval/datasets", headers=headers).json()["local"]
        response = client.post(
            "/api/eval/datasets/local/datasets/default/golden.json/samples",
            headers=headers,
            json={"inputs": {"task": "x"}},
        )

    golden = next(i for i in listed if i["id"] == "datasets/default/golden.json")
    assert golden["writable"] is False
    assert response.status_code == 403
    assert target.read_text(encoding="utf-8") == original
