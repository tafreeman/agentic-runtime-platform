"""Tests for the LangChain callback adapter and WorkflowRunner recording wiring."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

pytest.importorskip("langchain_core")

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool

from agentic_v2.engine.tool_recording import (
    ToolCallRecorder,
    activate_recording,
    recording_step,
)
from agentic_v2.langchain.tool_recording_callback import ToolRecordingCallbackHandler
from agentic_v2.settings import get_settings


def test_callback_handler_records_tool_message_inputs_and_errors(
    tmp_path: Path,
) -> None:
    recorder = ToolCallRecorder(tmp_path, run_id="lc-run-1", sample_id="s-1")
    handler = ToolRecordingCallbackHandler(recorder)

    # 1. Normal ToolMessage output with structured inputs + arp_step metadata
    rid1 = uuid4()
    handler.on_tool_start(
        {"name": "read_file"},
        "{'path': 'foo.py'}",
        run_id=rid1,
        inputs={"path": "foo.py", "max_lines": 50},
        metadata={"arp_step": "analyze_bug"},
    )
    handler.on_tool_end(
        ToolMessage(
            content="def add(a, b): return a + b",
            tool_call_id="call_lc_1",
            name="read_file",
        ),
        run_id=rid1,
    )

    # 2. Approval denial string from langchain/tools.py _check_tool_approval
    rid2 = uuid4()
    handler.on_tool_start(
        {"name": "shell_run"},
        '{"command": "rm -rf /tmp/x"}',
        run_id=rid2,
        metadata={"arp_step": "apply_patch"},
    )
    handler.on_tool_end(
        ToolMessage(
            content=(
                "ERROR: Tool 'shell_run' requires approval: denied by "
                "no provider registered (fail-closed)."
            ),
            tool_call_id="call_lc_2",
            name="shell_run",
        ),
        run_id=rid2,
    )

    # 3. Python dict repr input_str fallback + tool error
    rid3 = uuid4()
    handler.on_tool_start(
        {"name": "http_get"},
        "{'url': 'https://example.invalid/data'}",
        run_id=rid3,
    )
    handler.on_tool_error(ValueError("blocked host"), run_id=rid3)

    lines = recorder.path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    r1, r2, r3 = [json.loads(line) for line in lines]

    assert r1["tool"] == "read_file"
    assert r1["arguments"] == {"path": "foo.py", "max_lines": 50}
    assert r1["result"] == "def add(a, b): return a + b"
    assert r1["call_id"] == "call_lc_1"
    assert r1["step"] == "analyze_bug"
    assert r1["gate_decision"] is None

    assert r2["tool"] == "shell_run"
    assert r2["arguments"] == {"command": "rm -rf /tmp/x"}
    assert r2["gate_decision"] == "denied"
    assert r2["step"] == "apply_patch"

    assert r3["tool"] == "http_get"
    assert r3["arguments"] == {"url": "https://example.invalid/data"}
    assert r3["result"] == {"error": "ValueError: blocked host"}


def test_callback_handler_is_thread_safe_across_worker_threads(tmp_path: Path) -> None:
    """Sync @tool calls executed in worker threads must record without dropping rows."""
    recorder = ToolCallRecorder(tmp_path, run_id="lc-threaded-run")
    handler = ToolRecordingCallbackHandler(recorder)

    def _worker(idx: int) -> None:
        rid = uuid4()
        handler.on_tool_start(
            {"name": "worker_tool"},
            "",
            run_id=rid,
            inputs={"index": idx},
            metadata={"arp_step": "parallel_step"},
        )
        handler.on_tool_end(
            ToolMessage(
                content=f"result-{idx}",
                tool_call_id=f"call_{idx}",
                name="worker_tool",
            ),
            run_id=rid,
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(_worker, i) for i in range(24)]
        for fut in futures:
            fut.result()

    rows = [json.loads(line) for line in recorder.path.read_text("utf-8").splitlines()]
    assert len(rows) == 24
    assert {row["arguments"]["index"] for row in rows} == set(range(24))
    assert {row["step"] for row in rows} == {"parallel_step"}


def test_workflow_runner_records_react_agent_tool_call_and_off_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end LangGraph WorkflowRunner -> create_react_agent -> @tool recording."""
    pytest.importorskip("langgraph")
    from langchain_core.language_models.chat_models import BaseChatModel
    from langgraph.prebuilt import create_react_agent

    from agentic_v2.langchain import graph as graph_module
    from agentic_v2.langchain.config import StepConfig, WorkflowConfig
    from agentic_v2.langchain.runner import WorkflowRunner

    @tool
    def lookup_symbol(symbol: str) -> str:
        """Return a synthetic symbol definition."""
        return f"definition({symbol}) = " + ("x" * 15000)

    class _ScriptedToolModel(BaseChatModel):
        turns: int = 0

        @property
        def _llm_type(self) -> str:
            return "scripted-test"

        def bind_tools(self, tools: Any, **_kwargs: Any) -> _ScriptedToolModel:
            del tools
            return self

        def _generate(
            self,
            messages: list[BaseMessage],
            stop: list[str] | None = None,
            run_manager: Any = None,
            **kwargs: Any,
        ) -> ChatResult:
            del stop, run_manager, kwargs
            self.turns += 1
            if not any(isinstance(m, ToolMessage) for m in messages):
                msg = AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "lookup_symbol",
                            "args": {"symbol": "MyClass.run"},
                            "id": "call_react_1",
                            "type": "tool_call",
                        }
                    ],
                )
            else:
                msg = AIMessage(content='{"answer": "resolved"}')
            return ChatResult(generations=[ChatGeneration(message=msg)])

    def _fake_create_agent(*_args: Any, **_kwargs: Any) -> Any:
        return create_react_agent(_ScriptedToolModel(), [lookup_symbol])

    monkeypatch.setattr(graph_module, "create_agent", _fake_create_agent)
    monkeypatch.setattr(
        graph_module,
        "get_model_candidates_for_tier",
        lambda *_a, **_kw: ["test:scripted"],
    )

    wf = WorkflowConfig(
        name="tool_rec_e2e",
        description="Single step invoking a LangChain tool",
        steps=[
            StepConfig(
                name="inspect_code",
                agent="tier1_coder",
                description="Inspect symbol",
                tools=["lookup_symbol"],
                outputs={"answer": "answer"},
            )
        ],
    )

    # 1. Off by default: no directory written, no callbacks injected.
    monkeypatch.delenv("AGENTIC_TOOL_RECORD_DIR", raising=False)
    get_settings.cache_clear()
    off_runner = WorkflowRunner()
    result_off = asyncio.run(off_runner.run(wf, thread_id="lc-off-run"))
    assert result_off.overall_status.value == "success"
    assert list(tmp_path.iterdir()) == []

    # 2. Enabled: records tool call with full 15k result + step attribution.
    monkeypatch.setenv("AGENTIC_TOOL_RECORD_DIR", str(tmp_path))
    get_settings.cache_clear()
    on_runner = WorkflowRunner()
    result_on = asyncio.run(on_runner.run(wf, thread_id="lc-on-run"))
    assert result_on.overall_status.value == "success"

    jsonl_path = tmp_path / "lc-on-run" / "tool_calls.jsonl"
    assert jsonl_path.is_file()
    rows = [json.loads(line) for line in jsonl_path.read_text("utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["run_id"] == "lc-on-run"
    assert rows[0]["call_id"] == "call_react_1"
    assert rows[0]["tool"] == "lookup_symbol"
    assert rows[0]["arguments"] == {"symbol": "MyClass.run"}
    assert rows[0]["step"] == "inspect_code"
    assert len(rows[0]["result"]) > 15000


def test_callback_handler_falls_back_to_active_recording_step(tmp_path: Path) -> None:
    recorder = ToolCallRecorder(tmp_path, run_id="lc-ctx-step")
    handler = ToolRecordingCallbackHandler(recorder)
    rid = uuid4()
    with activate_recording(recorder), recording_step("ctx_step"):
        handler.on_tool_start({"name": "ping"}, "{}", run_id=rid)
        handler.on_tool_end("pong", run_id=rid)
    assert recorder.records[0]["step"] == "ctx_step"
