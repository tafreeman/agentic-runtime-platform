"""Unit and integration tests for opt-in ARP tool-call recording (ADR-063).

Covers:
- Core :class:`ToolCallRecorder` JSONL output, ``0600`` POSIX permissions,
  line-by-line flushing, EvalKit-compatible result truncation marker,
  untruncated arguments, Windows-safe run directory naming, fallback call_id
  uniqueness, and best-effort I/O error handling.
- Settings validators for ``AGENTIC_TOOL_RECORD_DIR`` and
  ``AGENTIC_TOOL_RECORD_MAX_RESULT_BYTES``.
- Native engine ``run_tool_calls`` (pre-truncation capture, gate denials,
  off-by-default parity).
- ExecutionKit ``wrap_runtime_tool`` (pre-truncation capture, gate denials,
  exception recording + propagation).
- ``BaseAgent`` tool loop (pre-truncation capture, step attribution,
  off-by-default parity).
- ``DAGExecutor`` + ``StepExecutor`` (automatic activation, step scoping,
  concurrent run isolation).
"""

from __future__ import annotations

import ast
import asyncio
import json
import os
import re
import stat
from pathlib import Path
from typing import Any

import pytest

from agentic_v2.agents.base import BaseAgent
from agentic_v2.agents.config import AgentConfig
from agentic_v2.contracts import TaskInput, TaskOutput
from agentic_v2.engine.context import ExecutionContext
from agentic_v2.engine.dag import DAG
from agentic_v2.engine.dag_executor import DAGExecutor
from agentic_v2.engine.step import StepDefinition
from agentic_v2.engine.tool_execution import MAX_TOOL_RESULT_CHARS, run_tool_calls
from agentic_v2.engine.tool_recording import (
    DEFAULT_MAX_RESULT_BYTES,
    ToolCallRecorder,
    activate_recording,
    get_active_recording,
    maybe_create_recorder,
    record_tool_call,
    recording_step,
    safe_run_dir_name,
    truncate_result_value,
)
from agentic_v2.governance.approval import AutoDenyProvider, set_approval_provider
from agentic_v2.settings import get_settings
from agentic_v2.tools.base import BaseTool, ToolResult

EVALKIT_TRUNCATION_RE = re.compile(r"\.\.\.\[truncated \d+ chars\]$")


class _EchoTool(BaseTool):
    """Minimal BaseTool returning a caller-controlled payload."""

    requires_approval = False

    def __init__(self, name: str = "echo_tool", payload: Any = "ok") -> None:
        super().__init__()
        self._name = name
        self._payload = payload

    @property
    def name(self) -> str:
        return self._name

    @property
    def description(self) -> str:
        return "Echo test payload"

    @property
    def parameters(self) -> dict[str, Any]:
        return {"text": {"type": "string", "required": False}}

    async def execute(self, **kwargs: Any) -> ToolResult:
        return ToolResult(
            success=True,
            data=self._payload if self._payload is not None else kwargs,
            tool_name=self.name,
        )


class _GatedTool(_EchoTool):
    """BaseTool guarded by ADR-047 structural approval gate."""

    requires_approval = True


class _DuckTypedGatedTool:
    """Non-BaseTool duck-typed tool exercising the defense-in-depth approval path."""

    name = "duck_gated"
    description = "Duck-typed gated tool"
    requires_approval = True

    def validate_parameters(self, **_kwargs: Any) -> tuple[bool, str | None]:
        return True, None

    async def execute(self, **_kwargs: Any) -> ToolResult:
        return ToolResult(success=True, data="should-not-run", tool_name=self.name)


class _SimpleTaskInput(TaskInput):
    prompt: str = "hello"


class _SimpleTaskOutput(TaskOutput):
    answer: str = ""


class _FakeToolAgent(BaseAgent[_SimpleTaskInput, _SimpleTaskOutput]):
    """Minimal BaseAgent that emits one tool call then completes."""

    def __init__(self, tool: BaseTool, tool_args: dict[str, Any]) -> None:
        super().__init__(config=AgentConfig(name="fake_coder", max_iterations=4))
        self._test_tool = tool
        self._test_args = tool_args
        self._turn = 0

    async def _bind_tools(self) -> None:
        self.bind_tool(self._test_tool)

    def _format_task_message(self, task: _SimpleTaskInput) -> str:
        return task.prompt

    async def _call_model(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        del messages, tools
        self._turn += 1
        if self._turn == 1:
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_agent_1",
                        "function": {
                            "name": self._test_tool.name,
                            "arguments": json.dumps(self._test_args),
                        },
                    }
                ],
            }
        return {"content": "FINAL: done"}

    async def _is_task_complete(self, task: _SimpleTaskInput, response: str) -> bool:
        del task
        return response.startswith("FINAL:")

    async def _parse_output(
        self, task: _SimpleTaskInput, response: str
    ) -> _SimpleTaskOutput:
        del task
        return _SimpleTaskOutput(success=True, answer=response)


# ---------------------------------------------------------------------------
# Settings & core recorder tests
# ---------------------------------------------------------------------------


def test_settings_tool_record_defaults_and_validation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("AGENTIC_TOOL_RECORD_DIR", raising=False)
    monkeypatch.delenv("AGENTIC_TOOL_RECORD_MAX_RESULT_BYTES", raising=False)
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.agentic_tool_record_dir is None
    assert settings.agentic_tool_record_max_result_bytes == DEFAULT_MAX_RESULT_BYTES
    assert maybe_create_recorder("run-1") is None

    # Blank strings disable / fall back to default cleanly.
    monkeypatch.setenv("AGENTIC_TOOL_RECORD_DIR", "   ")
    monkeypatch.setenv("AGENTIC_TOOL_RECORD_MAX_RESULT_BYTES", "   ")
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.agentic_tool_record_dir is None
    assert settings.agentic_tool_record_max_result_bytes == DEFAULT_MAX_RESULT_BYTES

    # Invalid max_result_bytes fail safe to 1 MiB default.
    for bad in ("0", "-42", "not-an-int"):
        monkeypatch.setenv("AGENTIC_TOOL_RECORD_MAX_RESULT_BYTES", bad)
        get_settings.cache_clear()
        assert (
            get_settings().agentic_tool_record_max_result_bytes
            == DEFAULT_MAX_RESULT_BYTES
        )

    # Valid configuration constructs a recorder.
    monkeypatch.setenv("AGENTIC_TOOL_RECORD_DIR", str(tmp_path))
    monkeypatch.setenv("AGENTIC_TOOL_RECORD_MAX_RESULT_BYTES", "4096")
    get_settings.cache_clear()
    recorder = maybe_create_recorder("run-42", sample_id="s-42")
    assert recorder is not None
    assert recorder.record_dir == tmp_path
    assert recorder.max_result_bytes == 4096
    assert recorder.run_id == "run-42"
    assert recorder.sample_id == "s-42"


def test_safe_run_dir_name_handles_windows_illegal_chars_without_collisions() -> None:
    plain = safe_run_dir_name("run-123_abc")
    assert plain == "run-123_abc"

    colon_a = safe_run_dir_name("swe_fix_direct:django__django-11099")
    underscore_a = safe_run_dir_name("swe_fix_direct_django__django-11099")
    assert ":" not in colon_a
    assert "/" not in colon_a
    assert "\\" not in colon_a
    assert ".." not in safe_run_dir_name("../escape/../../run")
    assert colon_a != underscore_a


@pytest.mark.skipif(os.name != "posix", reason="POSIX 0600 permission check")
def test_recorder_file_permissions_are_0600_on_posix(tmp_path: Path) -> None:
    recorder = ToolCallRecorder(tmp_path, run_id="perm-run", sample_id="s1")
    recorder.record(tool="read_file", arguments={"path": "a.py"}, result="content")
    mode = stat.S_IMODE(recorder.path.stat().st_mode)
    assert mode == 0o600


def test_recorder_flushes_line_by_line_and_preserves_arguments(tmp_path: Path) -> None:
    recorder = ToolCallRecorder(
        tmp_path, run_id="run:flush", sample_id="s1", max_result_bytes=120
    )
    huge_arg = "A" * 500
    huge_result = "B" * 500

    entry = recorder.record(
        tool="shell_exec",
        arguments={"command": huge_arg},
        result=huge_result,
        step="build",
    )
    # File must be readable immediately after record() (flushed per line).
    lines = recorder.path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    persisted = json.loads(lines[0])
    assert persisted == entry
    assert persisted["run_id"] == "run:flush"
    assert persisted["arguments"]["command"] == huge_arg
    assert isinstance(persisted["result"], str)
    assert EVALKIT_TRUNCATION_RE.search(persisted["result"]) is not None
    assert len(json.dumps(persisted["result"]).encode("utf-8")) <= 120


def test_truncate_result_value_handles_large_dict_and_multibyte_utf8() -> None:
    large_dict = {"items": ["é" * 50 for _ in range(20)]}
    truncated = truncate_result_value(large_dict, max_bytes=160)
    assert isinstance(truncated, str)
    assert EVALKIT_TRUNCATION_RE.search(truncated) is not None
    assert len(json.dumps(truncated, ensure_ascii=False).encode("utf-8")) <= 160


def test_recorder_generates_unique_fallback_call_ids(tmp_path: Path) -> None:
    recorder = ToolCallRecorder(tmp_path, run_id="dup-run")
    r1 = recorder.record(tool="read_file", arguments={"path": "x.py"}, result="1")
    r2 = recorder.record(tool="read_file", arguments={"path": "x.py"}, result="2")
    assert r1["call_id"] != r2["call_id"]
    assert r1["call_id"].startswith("tool-")
    assert r2["call_id"].startswith("tool-")


def test_recorder_write_failure_sets_flag_and_does_not_raise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder = ToolCallRecorder(tmp_path, run_id="fail-run")

    def _boom(*_args: Any, **_kwargs: Any) -> int:
        raise OSError("disk full")

    monkeypatch.setattr(os, "open", _boom)
    entry = recorder.record(tool="read_file", arguments={"path": "a.py"}, result="ok")
    assert recorder.write_failed is True
    assert entry["tool"] == "read_file"
    assert len(recorder.records) == 1


# ---------------------------------------------------------------------------
# Native engine run_tool_calls tests
# ---------------------------------------------------------------------------


async def test_native_run_tool_calls_records_untruncated_result_and_step(
    tmp_path: Path,
) -> None:
    big_text = "X" * (MAX_TOOL_RESULT_CHARS + 5000)
    tool = _EchoTool(name="big_reader", payload=big_text)
    recorder = ToolCallRecorder(tmp_path, run_id="native-run-1", sample_id="s-1")

    messages: list[dict[str, Any]] = []
    tool_calls = [
        {
            "id": "call_native_1",
            "function": {"name": "big_reader", "arguments": '{"text": "read"}'},
        }
    ]
    with activate_recording(recorder), recording_step("inspect_repo"):
        executed = await run_tool_calls(tool_calls, {"big_reader": tool}, messages)

    assert executed == 1
    # LLM message is still truncated at MAX_TOOL_RESULT_CHARS.
    assert messages[0]["content"].endswith("\n[truncated]")
    assert len(messages[0]["content"]) < len(big_text)

    # Recorded JSONL captures the FULL pre-truncation payload.
    lines = recorder.path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["call_id"] == "call_native_1"
    assert rec["tool"] == "big_reader"
    assert rec["step"] == "inspect_repo"
    assert rec["result"]["data"] == big_text
    assert rec["started_at"] is not None
    assert rec["finished_at"] is not None


async def test_native_run_tool_calls_records_gate_denial(tmp_path: Path) -> None:
    set_approval_provider(AutoDenyProvider())
    gated_base = _GatedTool(name="gated_write", payload="nope")
    gated_duck = _DuckTypedGatedTool()
    recorder = ToolCallRecorder(tmp_path, run_id="native-gate-run")
    messages: list[dict[str, Any]] = []

    calls = [
        {"id": "c1", "function": {"name": "gated_write", "arguments": "{}"}},
        {"id": "c2", "function": {"name": "duck_gated", "arguments": "{}"}},
    ]
    with activate_recording(recorder):
        await run_tool_calls(
            calls,
            {"gated_write": gated_base, "duck_gated": gated_duck},
            messages,
        )

    assert len(recorder.records) == 2
    assert recorder.records[0]["gate_decision"] == "denied"
    assert recorder.records[1]["gate_decision"] == "denied"


async def test_native_run_tool_calls_off_by_default_is_byte_identical(
    tmp_path: Path,
) -> None:
    assert get_active_recording() is None
    tool = _EchoTool(name="echo_tool", payload="hello")
    messages: list[dict[str, Any]] = []
    executed = await run_tool_calls(
        [{"id": "c0", "function": {"name": "echo_tool", "arguments": "{}"}}],
        {"echo_tool": tool},
        messages,
    )
    assert executed == 1
    assert json.loads(messages[0]["content"])["data"] == "hello"
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------------------
# ExecutionKit wrap_runtime_tool tests (optional extra)
# ---------------------------------------------------------------------------


async def test_ek_wrap_runtime_tool_records_pre_truncation_and_errors(
    tmp_path: Path,
) -> None:
    pytest.importorskip("executionkit")
    from agentic_v2.engine.ek_step_delegation import wrap_runtime_tool

    big_text = "Y" * (MAX_TOOL_RESULT_CHARS + 3000)
    tool = _EchoTool(name="ek_reader", payload=big_text)
    ek_tool = wrap_runtime_tool(tool, {"type": "object", "properties": {}})
    recorder = ToolCallRecorder(tmp_path, run_id="ek-run-1")

    with activate_recording(recorder), recording_step("ek_step"):
        observation = await ek_tool.execute(text="go")

    assert observation.endswith("\n[truncated]")
    assert len(recorder.records) == 1
    assert recorder.records[0]["tool"] == "ek_reader"
    assert recorder.records[0]["step"] == "ek_step"
    assert recorder.records[0]["result"]["data"] == big_text

    # Tool exception is recorded and still re-raised to EK react_loop.
    class _FailingTool(_EchoTool):
        async def execute(self, **kwargs: Any) -> ToolResult:
            del kwargs
            raise RuntimeError("boom")

    failing_ek = wrap_runtime_tool(
        _FailingTool(name="ek_boom"), {"type": "object", "properties": {}}
    )
    with (
        activate_recording(recorder),
        pytest.raises(RuntimeError, match="boom"),
    ):
        await failing_ek.execute()
    assert len(recorder.records) == 2
    assert "RuntimeError: boom" in recorder.records[1]["result"]["error"]


# ---------------------------------------------------------------------------
# BaseAgent & DAGExecutor integration tests
# ---------------------------------------------------------------------------


async def test_base_agent_records_full_result_when_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENTIC_TOOL_RECORD_DIR", str(tmp_path))
    get_settings.cache_clear()

    big_text = "Q" * (MAX_TOOL_RESULT_CHARS + 2500)
    tool = _EchoTool(name="agent_reader", payload=big_text)
    agent = _FakeToolAgent(tool=tool, tool_args={"text": "inspect"})
    ctx = ExecutionContext(run_id="agent-run-99")
    ctx.metadata["sample_id"] = "sample-99"

    output = await agent.run(_SimpleTaskInput(prompt="fix it"), ctx=ctx)
    assert output.answer == "FINAL: done"

    jsonl_path = tmp_path / "agent-run-99" / "tool_calls.jsonl"
    assert jsonl_path.is_file()
    records = [json.loads(line) for line in jsonl_path.read_text("utf-8").splitlines()]
    assert len(records) == 1
    assert records[0]["run_id"] == "agent-run-99"
    assert records[0]["sample_id"] == "sample-99"
    assert records[0]["call_id"] == "call_agent_1"
    assert records[0]["step"] == "fake_coder"
    assert records[0]["result"]["data"] == big_text


async def test_dag_executor_isolates_concurrent_runs_and_sets_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENTIC_TOOL_RECORD_DIR", str(tmp_path))
    get_settings.cache_clear()

    async def _step_a(ctx: ExecutionContext) -> dict[str, Any]:
        await asyncio.sleep(0.01)
        record_tool_call(
            tool="tool_a",
            arguments={"run": ctx.run_id},
            result={"ok": True},
        )
        return {"a": 1}

    async def _step_b(ctx: ExecutionContext) -> dict[str, Any]:
        record_tool_call(
            tool="tool_b",
            arguments={"run": ctx.run_id},
            result={"ok": True},
        )
        return {"b": 2}

    def _make_dag() -> DAG:
        dag = DAG("concurrent_rec_dag")
        dag.add(StepDefinition(name="step_a", func=_step_a))
        dag.add(StepDefinition(name="step_b", func=_step_b, depends_on=["step_a"]))
        return dag

    executor = DAGExecutor()
    ctx1 = ExecutionContext(run_id="dag-run-1")
    ctx2 = ExecutionContext(run_id="dag-run-2")

    res1, res2 = await asyncio.gather(
        executor.execute(_make_dag(), ctx=ctx1),
        executor.execute(_make_dag(), ctx=ctx2),
    )
    assert res1.overall_status.value == "success"
    assert res2.overall_status.value == "success"

    for run_id in ("dag-run-1", "dag-run-2"):
        path = tmp_path / run_id / "tool_calls.jsonl"
        assert path.is_file()
        rows = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
        assert [row["step"] for row in rows] == ["step_a", "step_b"]
        assert {row["run_id"] for row in rows} == {run_id}
        assert [row["arguments"]["run"] for row in rows] == [run_id, run_id]


def test_tool_recording_does_not_import_tool_execution() -> None:
    """Guard against reintroducing the tool_recording -> tool_execution import cycle."""
    from agentic_v2.engine import tool_recording

    source = Path(tool_recording.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.module is None or "tool_execution" not in node.module
            assert all(alias.name != "tool_execution" for alias in node.names)
        elif isinstance(node, ast.Import):
            assert all("tool_execution" not in alias.name for alias in node.names)
