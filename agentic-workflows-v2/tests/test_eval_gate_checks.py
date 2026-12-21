"""Tests for the live eval gate's output, build and issue checks.

``scripts/eval_gate.py --live`` used to score step structure only, so a run
whose steps "succeeded" with empty outputs or code that does not compile could
pass. These tests pin the checks that close that gap. ``run_workflow`` is
always mocked; nothing here calls a model.
"""

from __future__ import annotations

import importlib.util
import logging
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from agentic_v2.contracts import StepResult, StepStatus, WorkflowResult

_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "eval_gate.py"


@pytest.fixture
def eval_gate() -> ModuleType:
    spec = importlib.util.spec_from_file_location("eval_gate_checks", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(name: str, output: dict[str, Any], status: str = "success") -> dict:
    return {"step_name": name, "status": status, "output_data": output}


# ---------------------------------------------------------------------------
# declared outputs
# ---------------------------------------------------------------------------


def test_declared_groups_come_from_the_workflow(eval_gate: ModuleType) -> None:
    groups = eval_gate.declared_output_groups("test_deterministic")
    assert groups == {"step1": [("result",)], "step2": [("count",)]}


def test_aliases_mapping_one_variable_form_one_group(eval_gate: ModuleType) -> None:
    step = SimpleNamespace(
        output_mapping={"migrations": "db", "db_migrations": "db", "note": "note"},
        output_contracts={},
    )
    definition = SimpleNamespace(dag=SimpleNamespace(steps={"generate": step}))
    with patch(
        "agentic_v2.workflows.loader.WorkflowLoader.load", return_value=definition
    ):
        groups = eval_gate.declared_output_groups("any")
    # Two keys that feed one context variable count as one output.
    assert groups == {"generate": [("migrations", "db_migrations"), ("note",)]}


def test_unknown_workflow_has_no_declared_outputs(eval_gate: ModuleType) -> None:
    assert eval_gate.declared_output_groups("no_such_workflow_xyz") == {}


def test_output_gaps(eval_gate: ModuleType) -> None:
    declared = {"a": [("x",), ("m", "n")], "b": [("y",)], "c": [("z",)]}
    result = {
        "steps": [
            # n stands in for m; x is blank -> gap.
            _step("a", {"x": "  ", "n": "ok"}),
            # An empty list is a real answer.
            _step("b", {"y": []}),
            # Failed steps are reported elsewhere.
            _step("c", {}, status="failed"),
        ]
    }
    assert eval_gate.output_gaps(result, declared) == {"a": ["x"]}


def test_output_gaps_names_the_whole_group(eval_gate: ModuleType) -> None:
    declared = {"a": [("m", "n")]}
    gaps = eval_gate.output_gaps({"steps": [_step("a", {"m": None})]}, declared)
    assert gaps == {"a": ["m/n"]}


# ---------------------------------------------------------------------------
# build check
# ---------------------------------------------------------------------------


def test_build_errors_compile_python_and_parse_json(eval_gate: ModuleType) -> None:
    files = {
        "app/main.py": "def ok():\n    return 1\n",
        "app/bad.py": "def broken(:\n",
        "package.json": "{not json}",
        "src/App.tsx": "this is not checked",
    }
    errors = eval_gate.build_errors({"steps": [_step("gen", {"code": files})]})
    assert list(errors) == ["gen"]
    joined = "\n".join(errors["gen"])
    assert "app/bad.py:1" in joined
    assert "package.json:1" in joined
    assert "main.py" not in joined
    assert "App.tsx" not in joined


def test_build_errors_report_a_passed_through_file_once(eval_gate: ModuleType) -> None:
    files = {"x.py": "if :\n"}
    result = {"steps": [_step("gen", {"code": files}), _step("review", {"c": files})]}
    assert list(eval_gate.build_errors(result)) == ["gen"]


def test_non_file_maps_are_ignored(eval_gate: ModuleType) -> None:
    result = {"steps": [_step("s", {"meta": {"count": 1}, "text": "def (:"})]}
    assert eval_gate.build_errors(result) == {}


# ---------------------------------------------------------------------------
# issue collector
# ---------------------------------------------------------------------------


def _missing_keys_args(end: dict[str, Any]) -> tuple:
    return ("gen", 2, ["code"], "", "", "", "", "", end)


def test_collector_counts_the_three_warnings(eval_gate: ModuleType) -> None:
    approval = logging.getLogger(eval_gate._APPROVAL_LOGGER)
    resolver = logging.getLogger(eval_gate._RESOLVER_LOGGER)
    with eval_gate._collect_live_issues() as collector:
        approval.warning(eval_gate._DENIED_TEMPLATE + " is registered", "shell")
        approval.warning(eval_gate._DENIED_TEMPLATE + " is registered", "shell")
        resolver.warning(eval_gate._LOOP_MAXED_TEMPLATE + " %s", "coder")
        resolver.warning(
            eval_gate._MISSING_KEYS_TEMPLATE + "%s" * 7,
            *_missing_keys_args({"done_reason": "length"}),
        )
        # Not truncated: a normal stop.
        resolver.warning(
            eval_gate._MISSING_KEYS_TEMPLATE + "%s" * 7,
            *_missing_keys_args({"finish_reason": "stop"}),
        )
        logging.getLogger("other").warning("unrelated %s", "x")
    lines = collector.lines()
    assert lines == [
        "tool calls denied (no ApprovalProvider registered): shell x2",
        "tool loop hit its round limit: coder x1",
        "answer cut off at max_tokens before its outputs: gen x1",
    ]
    # Detached after the block.
    assert collector not in approval.handlers


# ---------------------------------------------------------------------------
# score_case_live end to end
# ---------------------------------------------------------------------------


def _result(outputs: dict[str, dict[str, Any]]) -> WorkflowResult:
    now = datetime.now(UTC)
    result = WorkflowResult(
        workflow_id="wf",
        workflow_name="test_deterministic",
        overall_status=StepStatus.SUCCESS,
        start_time=now,
        end_time=now,
        final_output={},
    )
    for name, output in outputs.items():
        result.add_step(
            StepResult(
                step_name=name,
                status=StepStatus.SUCCESS,
                input_data={},
                output_data=output,
                start_time=now,
                end_time=now,
            )
        )
    return result


def _case() -> dict[str, Any]:
    return {
        "case_id": "c",
        "rubric": "code",
        "workflow_name": "test_deterministic",
        "live_inputs": {"input_text": "hi"},
        "expected_criteria": {"expected_step_names": ["step1", "step2"]},
        "threshold": 0.0,
    }


async def test_empty_expected_output_fails_the_case(eval_gate: ModuleType) -> None:
    run = AsyncMock(
        return_value=_result({"step1": {"result": ""}, "step2": {"count": 3}})
    )
    with patch("agentic_v2.workflows.run_workflow", run):
        scored = await eval_gate.score_case_live(_case(), 0.0)
    assert scored["passed"] is False
    assert scored["unfinished_steps"] == ["step1"]
    assert any(
        "step1 left declared output(s) empty: result" in i for i in scored["issues"]
    )


async def test_complete_outputs_pass(eval_gate: ModuleType) -> None:
    run = AsyncMock(
        return_value=_result({"step1": {"result": "x"}, "step2": {"count": 3}})
    )
    with patch("agentic_v2.workflows.run_workflow", run):
        scored = await eval_gate.score_case_live(_case(), 0.0)
    assert scored["passed"] is True
    assert scored["unfinished_steps"] == []
    assert scored["issues"] == []


async def test_langchain_adapter_runs_on_the_langgraph_runner(
    eval_gate: ModuleType,
) -> None:
    # The eval-golden-gate job installs the runtime without the langchain extra.
    pytest.importorskip("langgraph")
    run = AsyncMock(
        return_value=_result({"step1": {"result": "x"}, "step2": {"count": 3}})
    )
    native = AsyncMock()
    with (
        patch("agentic_v2.langchain.WorkflowRunner.run", run),
        patch("agentic_v2.workflows.run_workflow", native),
    ):
        scored = await eval_gate.score_case_live(_case(), 0.0, adapter="langchain")
    assert scored["passed"] is True
    assert run.await_count == eval_gate._LIVE_RUNS_PER_CASE
    native.assert_not_awaited()


def test_adapter_flag_defaults_to_native_and_rejects_unknown(
    eval_gate: ModuleType,
) -> None:
    assert eval_gate._live_runner("native").__module__.startswith(
        "agentic_v2.workflows"
    )
    with pytest.raises(SystemExit):
        eval_gate.main(["--adapter", "nope"])


def test_issue_summary_is_written(
    eval_gate: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    eval_gate._write_issue_summary(
        [
            {
                "case_id": "c1",
                "passed": False,
                "weighted_score": 0.5,
                "unfinished_steps": ["gen"],
                "issues": ["tool loop hit its round limit: coder x1"],
            },
            {"case_id": "c2", "passed": True, "weighted_score": 1.0, "issues": []},
        ]
    )
    text = summary.read_text(encoding="utf-8")
    assert "**c1** (FAIL, score 0.5000)" in text
    assert "`gen`" in text
    assert "round limit" in text
    assert "c2" not in text


def test_no_summary_without_issues(
    eval_gate: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    eval_gate._write_issue_summary([{"case_id": "c", "passed": True, "issues": []}])
    assert not summary.exists()
