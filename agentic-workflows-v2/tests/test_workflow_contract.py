"""Tests for the workflow-level contract shared by both engines (ADR-064)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import agentic_v2.workflow_contract as contract
from agentic_v2.workflow_contract import (
    WorkflowInput,
    WorkflowOutput,
    WorkflowValidationError,
    parse_workflow_inputs,
    parse_workflow_outputs,
    validate_workflow_inputs,
)

_ENGINE_PACKAGES = ("engine", "adapters", "langchain", "workflows")


def test_contract_module_is_engine_free() -> None:
    """The contract sits below both engines, so it imports none of them."""
    tree = ast.parse(Path(contract.__file__).read_text(encoding="utf-8"))
    offenders = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                top = module.split(".")[0]
            elif module.startswith("agentic_v2."):
                top = module.split(".")[1]
            else:
                continue
            if top in _ENGINE_PACKAGES:
                offenders.append(f"{node.lineno}: {module}")
        elif isinstance(node, ast.Import):
            offenders += [
                f"{node.lineno}: {alias.name}"
                for alias in node.names
                if alias.name.split(".")[:2][-1] in _ENGINE_PACKAGES
                and alias.name.startswith("agentic_v2.")
            ]
    assert offenders == []


def test_both_loaders_use_the_shared_classes_and_validator() -> None:
    from agentic_v2.langchain import config as lc_config
    from agentic_v2.workflows import loader, workflow_io

    assert lc_config.InputConfig is loader.WorkflowInput is WorkflowInput
    assert lc_config.OutputConfig is loader.WorkflowOutput is WorkflowOutput
    assert lc_config.validate_workflow_inputs is validate_workflow_inputs
    assert workflow_io.validate_workflow_inputs is validate_workflow_inputs
    assert workflow_io.WorkflowValidationError is WorkflowValidationError


def test_parse_inputs_mapping_and_shorthand() -> None:
    parsed = parse_workflow_inputs(
        {
            "spec": {"type": "string", "description": "What to build"},
            "mode": {"enum": ["fast", "slow"], "default": "fast", "required": False},
            "depth": 3,
        }
    )
    assert parsed == {
        "spec": WorkflowInput(name="spec", description="What to build"),
        "mode": WorkflowInput(
            name="mode", default="fast", required=False, enum=["fast", "slow"]
        ),
        "depth": WorkflowInput(name="depth", default=3, required=False),
    }


def test_parse_outputs_mapping_and_shorthand() -> None:
    parsed = parse_workflow_outputs(
        {
            "report": {"from": "${steps.review.outputs.report}", "optional": True},
            "summary": "${steps.summarize.outputs.text}",
            "empty": {},
        }
    )
    assert parsed == {
        "report": WorkflowOutput(
            name="report", from_expr="${steps.review.outputs.report}", optional=True
        ),
        "summary": WorkflowOutput(
            name="summary", from_expr="${steps.summarize.outputs.text}"
        ),
        "empty": WorkflowOutput(name="empty", from_expr=""),
    }


def test_validator_reports_every_violation_with_native_wording() -> None:
    class _Workflow:
        name = "wf"
        inputs = parse_workflow_inputs(
            {
                "spec": {},
                "code": {},
                "note": {"required": False},
                "mode": {"enum": ["fast"]},
            }
        )

    with pytest.raises(WorkflowValidationError) as excinfo:
        validate_workflow_inputs(
            _Workflow(), {"spec": None, "note": None, "mode": "warp"}
        )
    assert excinfo.value.workflow == "wf"
    assert excinfo.value.errors == [
        "Required input 'spec' must not be empty",
        "Missing required input 'code'",
        "Input 'mode' must be one of ['fast'], got 'warp'",
    ]
    assert str(excinfo.value).startswith("Validation failed for workflow 'wf': ")
