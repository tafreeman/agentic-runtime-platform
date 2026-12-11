"""A run may only report SUCCESS when it produced real output.

Two ways a run used to report SUCCESS without doing its work:

* an LLM step whose model chain was unavailable returned the resolver's
  ``llm_unavailable`` placeholder, and the CLI printed ``Status: SUCCESS`` and
  exited 0; and
* a deterministic (tier-0) step declared outputs it never returns, so every
  ``${steps.<name>.outputs.<key>}`` reference to them resolved to null and the
  downstream steps ran on missing data (``code_review`` did this for
  ``parse_code``, and ``bug_resolution`` for ``triage``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from agentic_v2.artifact_contracts import ArtifactContract
from agentic_v2.cli.helpers import DEGRADED_STATUS, _normalize_result
from agentic_v2.contracts import StepResult, StepStatus, WorkflowResult
from agentic_v2.engine import ExecutionContext, StepDefinition, StepExecutor
from agentic_v2.engine.agent_resolver import (
    TIER0_REGISTRY,
    _build_placeholder_output,
)
from agentic_v2.engine.llm_placeholder import is_llm_unavailable_placeholder
from agentic_v2.models import ModelTier

DEFINITIONS = (
    Path(__file__).resolve().parents[2] / "agentic_v2" / "workflows" / "definitions"
)


def _workflow_result(output: dict[str, Any]) -> WorkflowResult:
    step = StepResult(step_name="review_code", status=StepStatus.SUCCESS)
    step.output_data = output
    return WorkflowResult(
        workflow_id="run-1",
        workflow_name="code_review",
        steps=[step],
        overall_status=StepStatus.SUCCESS,
    )


def test_placeholder_run_is_reported_degraded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
    placeholder = _build_placeholder_output(
        "tier2_reviewer",
        "Deep code review",
        ["review"],
        RuntimeError("No LLM provider configured."),
    )

    normalized = _normalize_result("code_review", _workflow_result(placeholder), 0.1)

    assert normalized.status == DEGRADED_STATUS
    assert any("review_code" in err for err in normalized.errors)


def test_placeholder_run_is_success_in_no_llm_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTIC_NO_LLM", "1")
    placeholder = _build_placeholder_output(
        "tier2_reviewer", "Deep code review", ["review"], RuntimeError("offline")
    )

    normalized = _normalize_result("code_review", _workflow_result(placeholder), 0.1)

    assert normalized.status == "success"


def test_model_output_with_status_field_is_not_a_placeholder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
    output = {"status": "llm_unavailable", "review": "looks fine"}

    normalized = _normalize_result("code_review", _workflow_result(output), 0.1)

    assert normalized.status == "success"
    assert not is_llm_unavailable_placeholder(output)


async def test_tier0_step_missing_declared_output_fails() -> None:
    async def run(_c: ExecutionContext) -> dict[str, Any]:
        return {"parsed_ast": {}, "code_metrics": {}}

    step_def = StepDefinition(
        name="parse_code",
        func=run,
        tier=ModelTier.TIER_0,
        output_mapping={"ast": "parsed_ast", "metrics": "code_metrics"},
    )

    result = await StepExecutor().execute(step_def, ExecutionContext())

    assert result.status is StepStatus.FAILED
    assert result.error_type == "MissingStepOutputError"
    assert "['ast', 'metrics']" in (result.error or "")


async def test_tier0_step_may_omit_an_optional_contracted_output() -> None:
    async def run(_c: ExecutionContext) -> dict[str, Any]:
        return {"parsed_ast": {"language": "python"}}

    step_def = StepDefinition(
        name="parse_code",
        func=run,
        tier=ModelTier.TIER_0,
        output_mapping={"parsed_ast": "parsed_ast", "backend_code": "backend_code"},
        output_contracts={
            "backend_code": ArtifactContract(kind="code_artifact", required=False)
        },
    )

    result = await StepExecutor().execute(step_def, ExecutionContext())

    assert result.status is StepStatus.SUCCESS
    assert result.error_type is None


async def test_tier0_step_with_declared_outputs_succeeds() -> None:
    async def run(_c: ExecutionContext) -> dict[str, Any]:
        return {"parsed_ast": {"language": "python"}, "code_metrics": {"lines": 1}}

    step_def = StepDefinition(
        name="parse_code",
        func=run,
        tier=ModelTier.TIER_0,
        output_mapping={"parsed_ast": "parsed_ast", "code_metrics": "code_metrics"},
    )
    ctx = ExecutionContext()

    result = await StepExecutor().execute(step_def, ctx)

    assert result.status is StepStatus.SUCCESS
    assert await ctx.get("parsed_ast") == {"language": "python"}


async def test_code_review_parse_code_outputs_match_the_parser(tmp_path: Path) -> None:
    """Every output code_review declares for parse_code is one the parser returns."""
    workflow = yaml.safe_load((DEFINITIONS / "code_review.yaml").read_text())
    parse = next(s for s in workflow["steps"] if s["name"] == "parse_code")

    source = tmp_path / "sample.py"
    source.write_text("def add(a, b):\n    return a + b\n")
    ctx = ExecutionContext()
    await ctx.set("file_path", str(source))
    produced = await TIER0_REGISTRY[parse["agent"]](ctx)

    assert set(parse["outputs"]) <= set(produced)


async def test_bug_resolution_triage_outputs_match_the_parser(tmp_path: Path) -> None:
    workflow = yaml.safe_load((DEFINITIONS / "bug_resolution.yaml").read_text())
    triage = next(s for s in workflow["steps"] if s["name"] == "triage")

    source = tmp_path / "sample.py"
    source.write_text("class A:\n    pass\n")
    ctx = ExecutionContext()
    await ctx.set("file_path", str(source))
    produced = await TIER0_REGISTRY[triage["agent"]](ctx)

    assert set(triage["outputs"]) <= set(produced)
