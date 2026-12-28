"""Unit tests for the in-memory ApprovalQueue provider (ADR-067)."""

from __future__ import annotations

import asyncio
import concurrent.futures
from typing import Any

import pytest

from agentic_v2.governance.approval import (
    ApprovalDecision,
    ApprovalRequest,
    approval_context,
    evaluate_tool_approval,
    set_approval_provider,
)
from agentic_v2.server.approval_queue import (
    ApprovalQueue,
    mask_and_truncate_args,
)
from agentic_v2.settings import get_settings


class _DummyGatedTool:
    name = "file_write"
    requires_approval = True


@pytest.fixture(autouse=True)
def _reset_state() -> Any:
    get_settings.cache_clear()
    yield
    set_approval_provider(None)
    get_settings.cache_clear()


def test_mask_and_truncate_args_masks_secrets_and_flags_truncation() -> None:
    long_content = "x" * 250
    secret_token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    masked, truncated, keys = mask_and_truncate_args(
        {
            "path": "src/auth.py",
            "token": secret_token,
            "content": long_content,
        },
        max_chars=100,
    )

    assert masked["path"] == "src/auth.py"
    assert secret_token not in str(masked["token"])
    assert "[REDACTED:" in str(masked["token"])
    assert truncated is True
    assert keys == ["content"]
    assert "...[truncated 150 chars]" in str(masked["content"])


async def test_approval_queue_approve_and_events_omit_raw_args() -> None:
    events: list[tuple[str, dict[str, Any]]] = []

    async def _capture_broadcast(run_id: str, payload: dict[str, Any]) -> None:
        events.append((run_id, payload))

    queue = ApprovalQueue(
        loop=asyncio.get_running_loop(),
        max_pending=4,
        broadcast_fn=_capture_broadcast,
    )
    set_approval_provider(queue)

    async def _run_gate() -> Any:
        with approval_context(
            run_id="run-approve-1", step_name="implement", tenant_id="t1"
        ):
            return await evaluate_tool_approval(
                tool=_DummyGatedTool(),
                tool_name="file_write",
                tool_args={"path": "src/main.py", "content": "secret_body_value"},
                call_id="call-1",
                agent_or_step=None,
            )

    task = asyncio.create_task(_run_gate())
    await asyncio.sleep(0.02)

    pending = queue.list_pending("run-approve-1")
    assert len(pending) == 1
    approval_id = pending[0]["approval_id"]
    assert pending[0]["tool_name"] == "file_write"
    assert pending[0]["step_name"] == "implement"
    assert pending[0]["arguments"]["path"] == "src/main.py"

    # Let scheduled broadcast run and verify raw tool_args are never broadcast.
    await asyncio.sleep(0.02)
    assert any(ev["type"] == "approval_required" for _, ev in events)
    for _, ev in events:
        assert "tool_args" not in ev
        assert "secret_body_value" not in str(ev)

    result = queue.decide("run-approve-1", approval_id, ApprovalDecision.APPROVED)
    assert result.status == "resolved"
    assert result.decision == "approved"

    outcome = await asyncio.wait_for(task, timeout=1.0)
    assert outcome.allowed is True
    assert outcome.decision is ApprovalDecision.APPROVED

    # Duplicate decision must return conflict (mapped to HTTP 409).
    dup = queue.decide("run-approve-1", approval_id, ApprovalDecision.DENIED)
    assert dup.status == "conflict"
    assert dup.reason == "approved"


async def test_approval_queue_cross_thread_wait_for_langgraph() -> None:
    """Verify a tool waiting on a worker thread's private event loop wakes up."""
    server_loop = asyncio.get_running_loop()
    broadcasts: list[dict[str, Any]] = []

    async def _capture(run_id: str, payload: dict[str, Any]) -> None:
        broadcasts.append(payload)

    queue = ApprovalQueue(loop=server_loop, max_pending=4, broadcast_fn=_capture)
    req = ApprovalRequest(
        tool_name="shell",
        tool_args={"command": "echo hi"},
        call_id="c-thread",
        agent_or_step="exec_step",
        run_id="run-thread-1",
        tenant_id="default",
    )

    def _worker() -> ApprovalDecision:
        return asyncio.run(queue.request_approval(req))

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        worker_future = pool.submit(_worker)
        # Wait briefly for worker thread to register the pending approval
        for _ in range(50):
            if queue.list_pending("run-thread-1"):
                break
            await asyncio.sleep(0.01)

        pending = queue.list_pending("run-thread-1")
        assert len(pending) == 1
        res = queue.decide("run-thread-1", req.approval_id, ApprovalDecision.DENIED)
        assert res.status == "resolved"

        decision = await asyncio.to_thread(worker_future.result, 2.0)
        assert decision is ApprovalDecision.DENIED

    await asyncio.sleep(0.02)
    types = [ev["type"] for ev in broadcasts]
    assert "approval_required" in types
    assert "approval_decision" in types


async def test_approval_queue_max_pending_denies_excess() -> None:
    queue = ApprovalQueue(loop=asyncio.get_running_loop(), max_pending=1)
    req1 = ApprovalRequest(
        tool_name="file_write",
        tool_args={"path": "a.py"},
        call_id="c1",
        run_id="run-cap",
    )
    req2 = ApprovalRequest(
        tool_name="file_write",
        tool_args={"path": "b.py"},
        call_id="c2",
        run_id="run-cap",
    )

    task1 = asyncio.create_task(queue.request_approval(req1))
    await asyncio.sleep(0.02)
    assert queue.pending_count == 1

    # Second request exceeds max_pending=1 and is denied immediately.
    decision2 = await queue.request_approval(req2)
    assert decision2 is ApprovalDecision.DENIED

    queue.decide("run-cap", req1.approval_id, ApprovalDecision.APPROVED)
    assert await task1 is ApprovalDecision.APPROVED


async def test_approval_queue_timeout_marks_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTIC_APPROVAL_TIMEOUT_SECONDS", "0.05")
    get_settings.cache_clear()

    queue = ApprovalQueue(loop=asyncio.get_running_loop(), max_pending=4)
    set_approval_provider(queue)

    with approval_context(run_id="run-timeout", step_name="slow_step"):
        outcome = await evaluate_tool_approval(
            tool=_DummyGatedTool(),
            tool_name="file_write",
            tool_args={"path": "a.py"},
            call_id="c-to",
            agent_or_step=None,
        )

    assert outcome.allowed is False
    assert "timed out" in (outcome.error_message or "")
    assert queue.list_pending("run-timeout") == []

    # A late decision against a timed-out request returns conflict.
    # Find the approval_id from queue._resolved.
    assert len(queue._resolved) == 1
    approval_id = next(iter(queue._resolved.keys()))
    late = queue.decide("run-timeout", approval_id, ApprovalDecision.APPROVED)
    assert late.status == "conflict"
    assert late.reason == "timed_out"


async def test_approval_queue_shutdown_denies_open_requests() -> None:
    queue = ApprovalQueue(loop=asyncio.get_running_loop(), max_pending=4)
    req = ApprovalRequest(
        tool_name="shell",
        tool_args={"command": "rm -rf /tmp/x"},
        call_id="c-sd",
        run_id="run-sd",
    )

    task = asyncio.create_task(queue.request_approval(req))
    await asyncio.sleep(0.02)
    assert queue.pending_count == 1

    denied_count = queue.shutdown()
    assert denied_count == 1
    assert await asyncio.wait_for(task, timeout=1.0) is ApprovalDecision.DENIED
    assert queue.pending_count == 0


async def test_deny_run_closes_only_that_runs_requests() -> None:
    queue = ApprovalQueue(broadcast_fn=_ignore_event)
    stopped, other = (
        ApprovalRequest(tool_name="shell", tool_args={}, call_id=run, run_id=run)
        for run in ("stopped", "other")
    )
    waits = [
        asyncio.create_task(queue.request_approval(request))
        for request in (stopped, other)
    ]
    await asyncio.sleep(0)

    assert queue.deny_run("stopped") == 1
    assert await waits[0] is ApprovalDecision.DENIED
    late = queue.decide("stopped", stopped.approval_id, ApprovalDecision.APPROVED)
    assert late.status == "conflict"
    assert [item["run_id"] for item in queue.list_pending("other")] == ["other"]

    queue.shutdown()
    assert await waits[1] is ApprovalDecision.DENIED


async def _ignore_event(_run_id: str, _event: dict[str, Any]) -> None:
    return None
