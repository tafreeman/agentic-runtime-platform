"""Step inputs that read another step's output are checked when a workflow loads.

``${steps.<step>.outputs.<key>}`` resolves to ``None`` at run time whenever the
value is absent. A reference to a step that doesn't exist can never resolve, so
both engines' loaders refuse it and the linter reports an error. A reference to
an output the producer doesn't declare usually means a typo, but the agent may
still return that key, so it is a linter warning and a logged warning, and the
workflow loads.

Never reported: ``coalesce()`` fallbacks, producers that declare no outputs,
deeper paths under a declared key, contract aliases and ``raw_response``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from agentic_v2.devex.workflow_linter import lint_workflow_dict
from agentic_v2.langchain.config import load_workflow_config
from agentic_v2.step_references import (
    find_undeclared_output_references,
    find_unknown_step_references,
    parse_step_output_reference,
)
from agentic_v2.workflows.loader import WorkflowLoader, WorkflowLoadError

DEFINITIONS = (
    Path(__file__).resolve().parents[1] / "agentic_v2" / "workflows" / "definitions"
)

# The shape code_review had before its outputs were renamed: the consumer
# reads ``ast`` while the parser step declares ``parsed_ast``.
_TYPO_WORKFLOW: dict[str, Any] = {
    "name": "typo_ref",
    "description": "parser output read under the wrong key",
    "inputs": {"code_file": {"type": "string"}},
    "steps": [
        {
            "name": "parse_code",
            "agent": "tier0_parser",
            "description": "parse",
            "inputs": {"file_path": "${inputs.code_file}"},
            "outputs": {"parsed_ast": "parsed_ast"},
        },
        {
            "name": "style_check",
            "agent": "tier1_linter",
            "description": "lint",
            "depends_on": ["parse_code"],
            "inputs": {"ast": "${steps.parse_code.outputs.ast}"},
            "outputs": {"issues": "style_issues"},
        },
    ],
}


def _steps(*consumer_inputs: str, **producer: Any) -> list[dict[str, Any]]:
    producer_step = {"name": "parse_code", **producer}
    consumer_step = {
        "name": "style_check",
        "inputs": {f"in{i}": expr for i, expr in enumerate(consumer_inputs)},
    }
    return [producer_step, consumer_step]


# ---------------------------------------------------------------------------
# Reference parsing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ("${steps.parse_code.outputs.ast}", ("parse_code", "ast")),
        ("  ${ steps.parse_code.outputs.ast }  ", ("parse_code", "ast")),
        ("${steps.review.outputs.report.score}", ("review", "report")),
        ("${steps.review.outputs.items[0]}", ("review", "items")),
        ("${steps.gen-api.outputs.backend_code}", ("gen-api", "backend_code")),
    ],
)
def test_pure_step_output_references_are_parsed(
    expr: str, expected: tuple[str, str]
) -> None:
    assert parse_step_output_reference(expr) == expected


@pytest.mark.parametrize(
    "expr",
    [
        "${inputs.code_file}",
        "${coalesce(steps.a.outputs.x, steps.a.outputs.y)}",
        "${steps.a.status}",
        "${steps.a.outputs.x} != 'quick'",
        "steps.a.outputs.x",
        "parsed_ast",
        None,
        42,
        {"nested": "${steps.a.outputs.x}"},
    ],
)
def test_other_expressions_are_not_step_output_references(expr: Any) -> None:
    assert parse_step_output_reference(expr) is None


# ---------------------------------------------------------------------------
# What counts as dangling
# ---------------------------------------------------------------------------


def test_undeclared_output_is_reported_with_its_location() -> None:
    problems = find_undeclared_output_references(
        _steps(
            "${steps.parse_code.outputs.ast}",
            outputs={"parsed_ast": "parsed_ast", "code_metrics": "code_metrics"},
        )
    )

    assert problems == [
        "steps.style_check.inputs.in0: ${steps.parse_code.outputs.ast} reads "
        "output 'ast', but step 'parse_code' declares only "
        "['code_metrics', 'parsed_ast']; it resolves to null unless the agent "
        "returns that key"
    ]


def test_unknown_producer_is_reported() -> None:
    problems = find_unknown_step_references(
        [{"name": "style_check", "inputs": {"ast": "${steps.parse.outputs.ast}"}}]
    )

    assert len(problems) == 1
    assert "unknown step 'parse'" in problems[0]


def test_declared_output_and_deeper_path_are_fine() -> None:
    assert (
        find_undeclared_output_references(
            _steps(
                "${steps.parse_code.outputs.parsed_ast}",
                "${steps.parse_code.outputs.parsed_ast.functions[0]}",
                outputs={"parsed_ast": "parsed_ast"},
            )
        )
        == []
    )


def test_runtime_raw_response_is_always_readable() -> None:
    """``raw_response`` is set by the runtime, as the authoring guide shows."""
    steps = _steps(
        "${steps.parse_code.outputs.raw_response}",
        outputs={"overall_status": "review_status"},
    )
    assert find_undeclared_output_references(steps) == []


def test_contract_alias_counts_as_declared() -> None:
    assert (
        find_undeclared_output_references(
            _steps(
                "${steps.parse_code.outputs.api_code}",
                outputs={"backend_code": "backend_code"},
                output_contracts={
                    "backend_code": {"kind": "code_artifact", "aliases": ["api_code"]}
                },
            )
        )
        == []
    )


def test_coalesce_fallbacks_and_undeclaring_producers_are_fine() -> None:
    assert (
        find_undeclared_output_references(
            _steps(
                "${coalesce(steps.parse_code.outputs.ast, steps.parse_code.outputs.tree)}",
                outputs={"parsed_ast": "parsed_ast"},
            )
        )
        == []
    )
    assert (
        find_undeclared_output_references(_steps("${steps.parse_code.outputs.ast}"))
        == []
    )


@pytest.mark.parametrize(
    "path", sorted(DEFINITIONS.glob("*.yaml")), ids=lambda p: p.stem
)
def test_shipped_workflows_have_no_dangling_references(path: Path) -> None:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))

    steps = data.get("steps") or []
    assert find_unknown_step_references(steps) == []
    assert find_undeclared_output_references(steps) == []


# ---------------------------------------------------------------------------
# Loaders and linter
# ---------------------------------------------------------------------------


def _write(tmp_path: Path, doc: dict[str, Any]) -> Path:
    path = tmp_path / f"{doc['name']}.yaml"
    path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return path


# A consumer that reads a step the workflow doesn't have: never resolvable.
_UNKNOWN_STEP_WORKFLOW: dict[str, Any] = {
    **_TYPO_WORKFLOW,
    "name": "unknown_ref",
    "steps": [
        _TYPO_WORKFLOW["steps"][0],
        {
            **_TYPO_WORKFLOW["steps"][1],
            "inputs": {"ast": "${steps.parse.outputs.parsed_ast}"},
        },
    ],
}


def test_native_loader_refuses_an_unknown_step(tmp_path: Path) -> None:
    _write(tmp_path, _UNKNOWN_STEP_WORKFLOW)

    with pytest.raises(WorkflowLoadError, match=r"unknown step 'parse'"):
        WorkflowLoader(definitions_dir=tmp_path).load("unknown_ref")


def test_langgraph_loader_refuses_an_unknown_step(tmp_path: Path) -> None:
    _write(tmp_path, _UNKNOWN_STEP_WORKFLOW)

    with pytest.raises(ValueError, match=r"unknown step 'parse'"):
        load_workflow_config("unknown_ref", definitions_dir=tmp_path)


def test_experimental_workflow_is_not_checked(tmp_path: Path) -> None:
    _write(tmp_path, {**_UNKNOWN_STEP_WORKFLOW, "experimental": True})

    assert load_workflow_config("unknown_ref", definitions_dir=tmp_path).experimental


def test_undeclared_output_loads_with_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The built-in parser returns more keys than a workflow may map."""
    _write(tmp_path, _TYPO_WORKFLOW)

    with caplog.at_level("WARNING"):
        assert WorkflowLoader(definitions_dir=tmp_path).load("typo_ref").dag.steps
        assert load_workflow_config("typo_ref", definitions_dir=tmp_path).steps

    warnings = [
        r.getMessage() for r in caplog.records if "inputs.ast" in r.getMessage()
    ]
    assert len(warnings) == 2


def test_linter_errors_on_unknown_step_and_warns_on_undeclared_output() -> None:
    unknown = lint_workflow_dict(_UNKNOWN_STEP_WORKFLOW)
    undeclared = lint_workflow_dict(_TYPO_WORKFLOW)

    assert [(v.field, v.severity) for v in unknown] == [("inputs", "error")]
    assert [(v.field, v.severity) for v in undeclared] == [("inputs", "warning")]
    assert "parse_code" in undeclared[0].message


def test_linter_skips_reference_checks_for_experimental_workflows() -> None:
    doc = {**_UNKNOWN_STEP_WORKFLOW, "experimental": True}

    assert [v for v in lint_workflow_dict(doc) if v.field == "inputs"] == []


def test_fixed_reference_loads_on_both_engines(tmp_path: Path) -> None:
    steps = [dict(step) for step in _TYPO_WORKFLOW["steps"]]
    steps[1] = {**steps[1], "inputs": {"ast": "${steps.parse_code.outputs.parsed_ast}"}}
    _write(tmp_path, {**_TYPO_WORKFLOW, "steps": steps})

    assert WorkflowLoader(definitions_dir=tmp_path).load("typo_ref").dag.steps
    assert load_workflow_config("typo_ref", definitions_dir=tmp_path).steps
