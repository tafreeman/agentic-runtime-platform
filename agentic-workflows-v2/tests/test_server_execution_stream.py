"""Regression tests for server-side execution stream event payloads."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agentic_v2.contracts import StepStatus
from agentic_v2.langchain import graph as lc_graph
from agentic_v2.langchain import load_workflow_config
from agentic_v2.langchain.runner import WorkflowRunner
from agentic_v2.server import execution
from agentic_v2.workflows.run_logger import RunLogger


class _FakeRunner:
    _api_code = (
        "from fastapi import FastAPI\n\n"
        "app = FastAPI()\n\n"
        "@app.get('/health')\n"
        "def health():\n"
        "    return {'ok': True}\n"
    )

    async def astream(self, *_args: Any, **_kwargs: Any):
        yield {
            "node": {
                "steps": {
                    "review_code": {
                        "status": "running",
                        "inputs": {"api_code": self._api_code},
                    }
                }
            }
        }
        yield {
            "node": {
                "steps": {
                    "review_code": {
                        "status": "success",
                        "outputs": {
                            "overall_status": "NEEDS_FIXES",
                            "validated_api_code": self._api_code,
                        },
                    }
                }
            }
        }

    def resolve_outputs(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "overall_status": "NEEDS_FIXES",
            "validated_api_code": self._api_code,
        }

    def extract_metadata(self, *_args: Any, **_kwargs: Any) -> tuple[dict, dict]:
        return {}, {}


@pytest.mark.asyncio
async def test_stream_step_events_include_merged_inputs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Resolved code payloads are streamed as artifact paths."""
    events: list[dict[str, Any]] = []

    async def capture(_run_id: str, event: dict[str, Any]) -> None:
        events.append(event)

    monkeypatch.setattr(execution, "_get_lc_runner", lambda: _FakeRunner())
    monkeypatch.setattr(execution, "run_logger", RunLogger(runs_dir=tmp_path / "runs"))
    monkeypatch.setattr(
        execution,
        "load_workflow_config",
        lambda _name: SimpleNamespace(name="wf"),
    )
    monkeypatch.setattr(execution.websocket.manager, "broadcast", capture)

    result = await execution._stream_and_run(
        "wf",
        "run-1",
        {"feature_spec": "build an api"},
    )

    assert result.overall_status == StepStatus.SUCCESS
    step_start = next(event for event in events if event["type"] == "step_start")
    step_end = next(event for event in events if event["type"] == "step_end")
    assert _FakeRunner._api_code not in repr(step_start)
    assert _FakeRunner._api_code not in repr(step_end)

    input_path = step_start["input"]["api_code"]["artifact_path"]
    completed_input_path = step_end["input"]["api_code"]["artifact_path"]
    output_path = step_end["output"]["validated_api_code"]["artifact_path"]
    assert input_path == completed_input_path
    assert input_path.endswith(".py")
    assert output_path.endswith(".py")

    output_code = Path(output_path).read_text(encoding="utf-8")
    assert output_code == _FakeRunner._api_code
    compile(output_code, "<validated_api_code>", "exec")


async def test_failed_stream_records_every_planned_step_without_rerunning(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """A step error records the whole plan and replays nothing."""
    workflow = "name: three_steps\nsteps:\n" + "".join(
        f"  - name: step{index}\n    agent: tier0_process\n"
        f"    depends_on: [{'step' + str(index - 1) if index > 1 else ''}]\n"
        for index in (1, 2, 3)
    )
    (tmp_path / "three_steps.yaml").write_text(workflow, encoding="utf-8")
    executed: list[str] = []
    events: list[dict[str, Any]] = []
    real_make_step_node = lc_graph.make_step_node

    def failing_make_step_node(step: Any, *args: Any, **kwargs: Any) -> Any:
        node = real_make_step_node(step, *args, **kwargs)

        def run_node(state: Any) -> Any:
            executed.append(step.name)
            if step.name == "step2":
                raise RuntimeError("step2 exploded")
            return node(state)

        return run_node

    async def capture(_run_id: str, event: dict[str, Any]) -> None:
        events.append(event)

    run_logger = RunLogger(runs_dir=tmp_path / "runs")
    runner = WorkflowRunner(definitions_dir=tmp_path)
    monkeypatch.setattr(lc_graph, "make_step_node", failing_make_step_node)
    monkeypatch.setattr(execution, "_get_lc_runner", lambda: runner)
    monkeypatch.setattr(
        execution,
        "load_workflow_config",
        lambda name: load_workflow_config(name, tmp_path),
    )
    monkeypatch.setattr(execution, "run_logger", run_logger)
    monkeypatch.setattr(execution.websocket.manager, "broadcast", capture)

    await execution._run_and_evaluate(
        "three_steps",
        "run-no-replay",
        {},
        workflow_def=None,
        evaluation=None,
        dataset_sample=None,
        dataset_meta=None,
    )

    assert executed == ["step1", "step2"]
    expected = [("step1", "success"), ("step2", "failed"), ("step3", "skipped")]
    end = next(event for event in events if event["type"] == "workflow_end")
    assert end["status"] == "failed"
    assert any("step2 exploded" in error for error in end["errors"])
    assert [
        (event["step"], event["status"])
        for event in events
        if event["type"] == "step_end"
    ] == expected
    tenant_logger = run_logger.for_tenant(execution.DEFAULT_TENANT_ID)
    record = tenant_logger.load_run(tenant_logger.list_runs()[0])
    assert record["status"] == "failed"
    assert [(step["step_name"], step["status"]) for step in record["steps"]] == expected
    assert record["steps"][1]["error"] == "step2 exploded"
    assert record["steps"][2]["metadata"]["skip_reason"]
    assert record["step_count"] == 3
    assert record["score"] == pytest.approx(100 / 3)


class _SilentlyFailingRunner:
    """Runner double whose stream raises an exception with no message."""

    async def astream(self, *_args: Any, **_kwargs: Any):
        raise TimeoutError
        yield {}  # pragma: no cover - makes this an async generator

    def resolve_outputs(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {}

    def extract_metadata(self, *_args: Any, **_kwargs: Any) -> tuple[dict, dict]:
        return {}, {}


async def test_stream_error_without_message_still_fails_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(execution, "_get_lc_runner", _SilentlyFailingRunner)
    monkeypatch.setattr(
        execution,
        "load_workflow_config",
        lambda _name: SimpleNamespace(
            name="wf", steps=[SimpleNamespace(name="never_ran")]
        ),
    )

    result = await execution._stream_and_run("wf", "run-silent", {})

    assert result.overall_status == StepStatus.FAILED
    assert result.metadata["errors"] == ["TimeoutError"]
    assert [(step.step_name, step.status) for step in result.steps] == [
        ("never_ran", StepStatus.SKIPPED)
    ]
