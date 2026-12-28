"""Tests for approval context propagation and unique approval IDs (ADR-067)."""

from __future__ import annotations

from typing import Any

import pytest

from agentic_v2.contracts import StepStatus
from agentic_v2.engine.context import ExecutionContext
from agentic_v2.engine.dag import DAG
from agentic_v2.engine.dag_executor import DAGExecutor
from agentic_v2.engine.step import StepDefinition
from agentic_v2.governance.approval import (
    ApprovalDecision,
    ApprovalRequest,
    CallbackApprovalProvider,
    approval_context,
    evaluate_tool_approval,
    get_approval_context,
    set_approval_provider,
)
from agentic_v2.langchain.tools import _ApprovalGated, _check_tool_approval
from agentic_v2.tools.base import BaseTool, ToolResult


class _GatedEchoTool(BaseTool):
    @property
    def name(self) -> str:
        return "gated_echo"

    @property
    def description(self) -> str:
        return "Echoes input after approval."

    @property
    def parameters(self) -> dict[str, Any]:
        return {"value": {"type": "string", "description": "Value", "required": True}}

    @property
    def requires_approval(self) -> bool:
        return True

    async def execute(self, **kwargs: Any) -> ToolResult:
        return ToolResult(success=True, data=kwargs, tool_name=self.name)


@pytest.fixture(autouse=True)
def _reset_approval_provider() -> Any:
    yield
    set_approval_provider(None)


def test_approval_request_generates_unique_approval_ids() -> None:
    req_a = ApprovalRequest(
        tool_name="file_write", tool_args={"path": "a.py"}, call_id="c1"
    )
    req_b = ApprovalRequest(
        tool_name="file_write", tool_args={"path": "a.py"}, call_id="c1"
    )

    assert req_a.approval_id
    assert req_b.approval_id
    assert req_a.approval_id != req_b.approval_id


def test_approval_context_merges_and_restores() -> None:
    assert get_approval_context() is None

    with approval_context(run_id="run-1", tenant_id="tenant-a") as outer:
        assert outer.run_id == "run-1"
        assert outer.tenant_id == "tenant-a"
        assert outer.step_name is None

        with approval_context(step_name="implement") as inner:
            assert inner.run_id == "run-1"
            assert inner.tenant_id == "tenant-a"
            assert inner.step_name == "implement"

        restored = get_approval_context()
        assert restored is not None
        assert restored.run_id == "run-1"
        assert restored.step_name is None

    assert get_approval_context() is None


async def test_evaluate_tool_approval_reads_context_fields() -> None:
    captured: list[ApprovalRequest] = []

    def _capture(req: ApprovalRequest) -> ApprovalDecision:
        captured.append(req)
        return ApprovalDecision.APPROVED

    set_approval_provider(CallbackApprovalProvider(_capture))
    tool = _GatedEchoTool()

    with approval_context(run_id="run-ctx-1", step_name="patch_step", tenant_id="acme"):
        outcome = await evaluate_tool_approval(
            tool=tool,
            tool_name=tool.name,
            tool_args={"value": "ok"},
            call_id="call-1",
            agent_or_step=None,
        )

    assert outcome.allowed is True
    assert len(captured) == 1
    req = captured[0]
    assert req.run_id == "run-ctx-1"
    assert req.agent_or_step == "patch_step"
    assert req.tenant_id == "acme"
    assert req.approval_id


async def test_native_dag_executor_propagates_run_step_and_tenant() -> None:
    captured: list[ApprovalRequest] = []

    def _capture(req: ApprovalRequest) -> ApprovalDecision:
        captured.append(req)
        return ApprovalDecision.APPROVED

    set_approval_provider(CallbackApprovalProvider(_capture))
    tool = _GatedEchoTool()

    async def _step_fn(_ctx: ExecutionContext) -> dict[str, Any]:
        res = await tool.execute(value="hello")
        return {"ok": res.success}

    dag = DAG(name="approval_ctx_dag")
    dag.add(StepDefinition(name="write_step", func=_step_fn))

    ctx = ExecutionContext(workflow_id="run-native-42")
    executor = DAGExecutor()

    with approval_context(run_id="run-native-42", tenant_id="tenant-native"):
        result = await executor.execute(dag, ctx=ctx)

    assert result.overall_status == StepStatus.SUCCESS
    assert len(captured) == 1
    req = captured[0]
    assert req.run_id == "run-native-42"
    assert req.agent_or_step == "write_step"
    assert req.tenant_id == "tenant-native"


async def test_langchain_sync_bridge_propagates_approval_context() -> None:
    captured: list[ApprovalRequest] = []

    def _capture(req: ApprovalRequest) -> ApprovalDecision:
        captured.append(req)
        return ApprovalDecision.APPROVED

    set_approval_provider(CallbackApprovalProvider(_capture))
    gate = _ApprovalGated("file_write", requires_approval=True)

    with approval_context(
        run_id="run-lg-99", step_name="implement", tenant_id="tenant-lg"
    ):
        # Running inside an active asyncio event loop exercises sync_bridge's
        # ThreadPoolExecutor path, verifying contextvars.copy_context().
        error = _check_tool_approval(gate, {"path": "src/app.py"})

    assert error is None
    assert len(captured) == 1
    req = captured[0]
    assert req.run_id == "run-lg-99"
    assert req.agent_or_step == "implement"
    assert req.tenant_id == "tenant-lg"
    assert req.approval_id
