"""Integration tests for approval HTTP routes and server lifespan (ADR-067)."""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import time
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agentic_v2.governance.approval import (
    ApprovalDecision,
    ApprovalRequest,
    get_approval_provider,
    set_approval_provider,
)
from agentic_v2.server import websocket
from agentic_v2.server.app import create_app
from agentic_v2.server.approval_queue import ApprovalQueue
from agentic_v2.server.audit_log import AuditLogger
from agentic_v2.server.run_registry import run_registry
from agentic_v2.settings import get_settings


class _MemoryAuditStore:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    async def append(self, record: dict[str, Any]) -> str:
        self.records.append(record)
        return str(len(self.records))

    async def get_last_hash(self) -> str | None:
        return self.records[-1]["hash"] if self.records else None

    async def close(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _clean_env_and_state(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("AGENTIC_RATE_LIMIT_DISABLED", "1")
    monkeypatch.setenv("AGENTIC_DEFAULT_ADAPTER", "native")
    monkeypatch.setenv("AGENTIC_NO_LLM", "1")
    monkeypatch.setenv("REPLAY_STORE_BACKEND", "memory")
    get_settings.cache_clear()
    yield
    set_approval_provider(None)
    get_settings.cache_clear()
    websocket.manager._run_tenants.clear()


def test_lifespan_disabled_by_default_registers_no_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AGENTIC_APPROVAL_QUEUE", raising=False)
    get_settings.cache_clear()
    app = create_app()
    with TestClient(app):
        assert app.state.approval_queue is None
        assert get_approval_provider() is None


def test_lifespan_enabled_registers_queue_warns_without_auth_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("AGENTIC_APPROVAL_QUEUE", "1")
    monkeypatch.delenv("AGENTIC_API_KEY", raising=False)
    monkeypatch.setenv("AGENTIC_OIDC_ENABLED", "0")
    get_settings.cache_clear()

    app = create_app()
    with caplog.at_level(logging.WARNING):
        with TestClient(app):
            assert isinstance(app.state.approval_queue, ApprovalQueue)
            assert get_approval_provider() is app.state.approval_queue

    # Shutdown must unregister the provider.
    assert get_approval_provider() is None
    assert any(
        "AGENTIC_APPROVAL_QUEUE=1 is enabled without API key or OIDC" in rec.message
        for rec in caplog.records
    )


def test_approval_routes_list_decide_conflict_tenant_and_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTIC_APPROVAL_QUEUE", "1")
    get_settings.cache_clear()

    app = create_app()
    audit_store = _MemoryAuditStore()

    with TestClient(app) as client:
        app.state.audit_logger = AuditLogger(audit_store, enabled=True)
        queue: ApprovalQueue = app.state.approval_queue
        websocket.manager.bind_run_tenant("run-route-1", "tenant-a")

        secret_val = "ghp_" + "Z9y8X7w6V5u4T3s2R1q0P9o8N7m6L5k4J3i2"
        req = ApprovalRequest(
            tool_name="file_write",
            tool_args={
                "path": "src/auth.py",
                "content": f"TOKEN={secret_val}\n" + ("a" * 2500),
            },
            call_id="c-route-1",
            agent_or_step="implement",
            run_id="run-route-1",
            tenant_id="tenant-a",
        )

        # Start waiting in a background thread (just like LangGraph does).
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(asyncio.run, queue.request_approval(req))
            for _ in range(50):
                if queue.list_pending("run-route-1"):
                    break
                time.sleep(0.01)

            # Wrong tenant gets 404.
            wrong_tenant = client.get(
                "/api/runs/run-route-1/approvals",
                headers={"X-Tenant-ID": "tenant-b"},
            )
            assert wrong_tenant.status_code == 404

            # Owning tenant gets masked + truncated arguments.
            listed = client.get(
                "/api/runs/run-route-1/approvals",
                headers={"X-Tenant-ID": "tenant-a"},
            )
            assert listed.status_code == 200
            body = listed.json()
            assert body["run_id"] == "run-route-1"
            assert len(body["approvals"]) == 1
            item = body["approvals"][0]
            assert item["approval_id"] == req.approval_id
            assert item["tool_name"] == "file_write"
            assert item["step_name"] == "implement"
            assert item["arguments_truncated"] is True
            assert "content" in item["truncated_keys"]
            assert secret_val not in item["arguments"]["content"]
            assert "[REDACTED:" in item["arguments"]["content"]

            # Wrong tenant cannot decide (404).
            wrong_post = client.post(
                f"/api/runs/run-route-1/approvals/{req.approval_id}",
                json={"decision": "approved"},
                headers={"X-Tenant-ID": "tenant-b"},
            )
            assert wrong_post.status_code == 404

            # Owning tenant approves (200) and unblocks the waiting call.
            approved = client.post(
                f"/api/runs/run-route-1/approvals/{req.approval_id}",
                json={"decision": "approved"},
                headers={"X-Tenant-ID": "tenant-a"},
            )
            assert approved.status_code == 200
            assert approved.json()["decision"] == "approved"
            assert fut.result(timeout=2.0) is ApprovalDecision.APPROVED

            # Duplicate decision returns 409.
            second = client.post(
                f"/api/runs/run-route-1/approvals/{req.approval_id}",
                json={"decision": "denied"},
                headers={"X-Tenant-ID": "tenant-a"},
            )
            assert second.status_code == 409
            assert second.json()["detail"]["status"] == "approved"

            # Audit log recorded the approval decision.
            approval_audits = [
                r
                for r in audit_store.records
                if r.get("event_type") == "approval.decided"
            ]
            assert len(approval_audits) == 1
            rec = approval_audits[0]
            assert rec["run_id"] == "run-route-1"
            assert rec["tenant_id"] == "tenant-a"
            assert rec["outcome"] == "success"
            assert rec["metadata"]["tool_name"] == "file_write"
            assert rec["metadata"]["decision"] == "approved"


def test_approval_routes_do_not_use_shared_worker_thread_pool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Approval GET/POST must not call asyncio.to_thread so saturated workers cannot starve them."""
    monkeypatch.setenv("AGENTIC_APPROVAL_QUEUE", "1")
    get_settings.cache_clear()

    async def _forbid_to_thread(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Approval routes must not use asyncio.to_thread")

    app = create_app()
    with TestClient(app) as client:
        queue: ApprovalQueue = app.state.approval_queue
        websocket.manager.bind_run_tenant("run-nopool", "default")

        req = ApprovalRequest(
            tool_name="shell",
            tool_args={"command": "ls"},
            call_id="c-np",
            run_id="run-nopool",
        )
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(asyncio.run, queue.request_approval(req))
            for _ in range(50):
                if queue.list_pending("run-nopool"):
                    break
                time.sleep(0.01)

            with monkeypatch.context() as mp:
                mp.setattr(asyncio, "to_thread", _forbid_to_thread)

                r_get = client.get("/api/runs/run-nopool/approvals")
                assert r_get.status_code == 200
                assert len(r_get.json()["approvals"]) == 1

                r_post = client.post(
                    f"/api/runs/run-nopool/approvals/{req.approval_id}",
                    json={"decision": "denied"},
                )
                assert r_post.status_code == 200
            assert fut.result(timeout=2.0) is ApprovalDecision.DENIED


def test_stopping_a_run_denies_its_waiting_approvals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The waiting LangGraph thread is released, and nobody can approve later."""
    monkeypatch.setenv("AGENTIC_APPROVAL_QUEUE", "1")
    get_settings.cache_clear()
    app = create_app()

    async def start_run(request: ApprovalRequest) -> None:
        async def run() -> None:
            await asyncio.to_thread(
                asyncio.run, app.state.approval_queue.request_approval(request)
            )

        run_registry.submit("stopped-run", "tenant-a", run())

    with TestClient(app) as client:
        websocket.manager.bind_run_tenant("stopped-run", "tenant-a")
        headers = {"X-Tenant-ID": "tenant-a"}
        request = ApprovalRequest(
            tool_name="shell", tool_args={}, call_id="c1", run_id="stopped-run"
        )
        client.portal.call(start_run, request)
        queue: ApprovalQueue = app.state.approval_queue
        for _ in range(100):
            if queue.pending_count:
                break
            time.sleep(0.01)
        assert queue.pending_count == 1

        stopped = client.post("/api/runs/stopped-run/cancel", headers=headers)
        late = client.post(
            f"/api/runs/stopped-run/approvals/{request.approval_id}",
            json={"decision": "approved"},
            headers=headers,
        )

        assert stopped.status_code == 202
        assert queue.pending_count == 0
        assert late.status_code == 409
