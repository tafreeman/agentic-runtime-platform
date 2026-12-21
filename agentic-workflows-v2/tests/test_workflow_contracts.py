"""Every shipped workflow checks what its steps hand to each other.

Live runs on 2026-12-21 reported success for a bug_resolution run whose
root cause was empty, a conditional_branching run without its security
findings, and consensus_review verdicts on a file that no reviewer had
opened.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import pytest
from langchain_core.messages import AIMessage

from agentic_v2.artifact_contracts import (
    ArtifactContract,
    ArtifactContractConfigError,
    ArtifactContractError,
    enforced_contracts,
    json_key_instructions,
    output_key_instructions,
    parse_artifact_contracts,
    validate_and_normalize_artifacts,
)
from agentic_v2.contracts import StepStatus
from agentic_v2.langchain import graph as graph_module
from agentic_v2.langchain.config import (
    StepConfig,
    WorkflowConfig,
    load_workflow_config,
)
from agentic_v2.langchain.runner import WorkflowRunner as LangChainRunner
from agentic_v2.langchain.state import initial_state
from agentic_v2.workflows import run_workflow
from agentic_v2.workflows.loader import WorkflowLoader

_WORKFLOWS = sorted(WorkflowLoader().list_workflows())
_SOURCE_READERS = ["bug_resolution", "code_review", "consensus_review"]
_SELF_CONTAINED = [
    *_SOURCE_READERS,
    "conditional_branching",
    "iterative_review",
]


@pytest.fixture(autouse=True)
def _real_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)


@pytest.mark.parametrize("workflow", _WORKFLOWS)
def test_every_handoff_has_a_contract(workflow: str) -> None:
    gaps: list[str] = []
    for step in load_workflow_config(workflow).steps:
        gaps += [
            f"{step.name} -> {key}"
            for key in step.outputs
            if key not in step.output_contracts
        ]
        if step.agent == "tier0_overlay":
            continue  # It checks its own groups of files.
        gaps += [
            f"{key} -> {step.name}"
            for key, expr in step.inputs.items()
            if "steps." in str(expr) and key not in step.input_contracts
        ]
    assert gaps == []


@pytest.mark.parametrize("workflow", _WORKFLOWS)
def test_a_word_that_is_compared_has_a_label_contract(workflow: str) -> None:
    """Live, an approved review came back as a map and was escalated."""
    steps = {step.name: step for step in load_workflow_config(workflow).steps}
    gaps: list[str] = []
    for step in steps.values():
        compared = f"{step.when} {step.loop_until} {step.inputs.get('votes')}"
        for source, output in re.findall(
            r"steps\.(\w+)\.outputs\.(\w+)(?!\.?\w)", compared
        ):
            writer = steps[source]
            if writer.agent.startswith("tier0_"):
                continue  # Computed, not written by a model.
            contract = writer.output_contracts.get(output)
            if contract is None or contract.kind != "label":
                gaps.append(f"{source}.{output} -> {step.name}")
    assert gaps == []


_STATUS = ArtifactContract(
    kind="label",
    values=("APPROVED", "APPROVED_WITH_NOTES", "REJECTED"),
    aliases=("status",),
)


@pytest.mark.parametrize(
    "answer",
    [
        "APPROVED",
        " approved ",
        "**Approved**",
        {"status": "APPROVED", "round": 2},
        {"review_status": "APPROVED"},
        {"verdict": "APPROVED"},
    ],
)
def test_a_label_is_reduced_to_its_declared_word(answer: Any) -> None:
    outputs = validate_and_normalize_artifacts(
        {"review_status": answer}, {"review_status": _STATUS}
    )
    assert outputs == {"review_status": "APPROVED"}


def test_a_label_matches_across_spaces_and_hyphens() -> None:
    outputs = validate_and_normalize_artifacts(
        {"status": "Approved with-notes"}, {"review_status": _STATUS}
    )
    assert outputs == {"review_status": "APPROVED_WITH_NOTES"}


@pytest.mark.parametrize(
    "answer",
    [
        None,
        "",
        "MAYBE",
        "APPROVED because it is fine",
        {"a": "APPROVED", "b": "REJECTED"},
        ["APPROVED"],
        True,
    ],
)
def test_anything_but_a_declared_word_is_rejected(answer: Any) -> None:
    with pytest.raises(ArtifactContractError):
        validate_and_normalize_artifacts(
            {"review_status": answer}, {"review_status": _STATUS}
        )


def test_a_label_without_values_is_any_one_word() -> None:
    contracts = {"first_pick": ArtifactContract(kind="label")}
    picked = validate_and_normalize_artifacts({"first_pick": "ALT-2"}, contracts)
    assert picked == {"first_pick": "ALT-2"}
    with pytest.raises(ArtifactContractError):
        validate_and_normalize_artifacts({"first_pick": "P3, or maybe P4"}, contracts)


@pytest.mark.parametrize("prompt", [json_key_instructions, output_key_instructions])
def test_the_prompt_names_the_words_a_label_may_be(prompt: Any) -> None:
    text = prompt(["review_status"], {"review_status": _STATUS})
    assert "APPROVED, APPROVED_WITH_NOTES, REJECTED" in text


@pytest.mark.parametrize(
    "declaration",
    [
        {"kind": "label", "values": "APPROVED"},
        {"kind": "label", "values": [""]},
        {"kind": "non_empty", "values": ["APPROVED"]},
    ],
)
def test_a_wrong_values_list_is_a_config_error(declaration: Any) -> None:
    with pytest.raises(ArtifactContractConfigError):
        parse_artifact_contracts({"x": declaration}, location="step")


@pytest.mark.parametrize("workflow", _SELF_CONTAINED)
def test_steps_given_everything_are_offered_no_tools(workflow: str) -> None:
    offered = [
        step.name
        for step in load_workflow_config(workflow).steps
        if not step.agent.startswith("tier0_") and step.tools != []
    ]
    assert offered == []


@pytest.mark.parametrize("workflow", _SOURCE_READERS)
def test_every_reviewer_of_a_file_is_given_its_code(workflow: str) -> None:
    inputs = [
        str(expr)
        for step in load_workflow_config(workflow).steps
        for expr in step.inputs.values()
    ]
    assert any(".outputs.source}" in expr for expr in inputs)


@pytest.mark.parametrize("engine", ["native", "langchain"])
@pytest.mark.parametrize("workflow", _SOURCE_READERS)
async def test_a_missing_file_stops_the_run(workflow: str, engine: str) -> None:
    inputs = {"code_file": "no/such/file.py"}
    if workflow == "bug_resolution":
        inputs["bug_report"] = "It crashes"
    run = run_workflow if engine == "native" else LangChainRunner().run
    result = await run(workflow, **inputs)
    assert result.overall_status is StepStatus.FAILED
    assert [s.step_name for s in result.steps if s.status is StepStatus.SUCCESS] == []


@pytest.mark.parametrize("value", [[], {}, 0, False, ["a finding"], "none"])
def test_present_accepts_an_honest_nothing_found(value: Any) -> None:
    contracts = {"issues": ArtifactContract(kind="present")}
    assert validate_and_normalize_artifacts({"issues": value}, contracts) == {
        "issues": value
    }


@pytest.mark.parametrize(
    "outputs",
    [
        {},
        {"issues": None},
        {"issues": "  "},
        {"issues": {"placeholder": True, "reason": "llm_unavailable"}},
    ],
)
def test_present_rejects_no_answer(outputs: dict[str, Any]) -> None:
    with pytest.raises(ArtifactContractError):
        validate_and_normalize_artifacts(
            outputs, {"issues": ArtifactContract(kind="present")}
        )


def test_a_list_of_nothing_is_empty() -> None:
    """The consensus vote ran on three absent verdicts and reported success."""
    contracts = {"samples": ArtifactContract(kind="non_empty")}
    with pytest.raises(ArtifactContractError):
        validate_and_normalize_artifacts({"samples": [None, None, None]}, contracts)
    one_vote = {"samples": [None, "APPROVED", None]}
    assert validate_and_normalize_artifacts(one_vote, contracts) == one_vote


def test_no_llm_mode_enforces_only_code_contracts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contracts = {
        "code": ArtifactContract(kind="code_artifact"),
        "review": ArtifactContract(kind="non_empty"),
        "issues": ArtifactContract(kind="present"),
    }
    assert dict(enforced_contracts(contracts)) == contracts
    monkeypatch.setenv("AGENTIC_NO_LLM", "1")
    assert list(enforced_contracts(contracts)) == ["code"]


@pytest.mark.parametrize(
    ("path", "source", "where"),
    [
        ("app/auth.py", "def f():\n    return 1)\n", "app/auth.py:2"),
        ("tests/test_a.py", "@fixture_placeholder = None\n", "tests/test_a.py:1"),
        ("package.json", '{"name": "a",}', "package.json:1"),
    ],
)
def test_code_that_does_not_parse_is_rejected(
    path: str, source: str, where: str
) -> None:
    contracts = {"code": ArtifactContract(kind="code_artifact")}
    for value in ({path: source}, f"FILE: {path}\n{source}\nENDFILE"):
        with pytest.raises(ArtifactContractError) as error:
            validate_and_normalize_artifacts({"code": value}, contracts)
        assert where in str(error.value)


def test_code_in_other_languages_is_not_parsed() -> None:
    contracts = {"code": ArtifactContract(kind="code_artifact")}
    value = {"app/main.py": 'print("\\d")\n', "src/App.tsx": "const a = <b>1</b>;\n"}
    assert validate_and_normalize_artifacts({"code": value}, contracts)


def test_prompt_names_the_keys_and_says_which_may_be_empty() -> None:
    step = load_workflow_config("code_review").steps[1]
    text = json_key_instructions(step.outputs, step.output_contracts)
    assert "exactly these key names" in text
    assert "empty list [] for: issues" in text


async def test_an_answer_under_an_alias_is_not_reported_missing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    class _Agent:
        def invoke(self, *_a: Any, **_k: Any) -> dict[str, Any]:
            return {"messages": [AIMessage(content='{"review_report": {"ok": 1}}')]}

    monkeypatch.setattr(
        graph_module, "get_model_candidates_for_tier", lambda *_a, **_k: ["m"]
    )
    monkeypatch.setattr(graph_module, "create_agent", lambda *_a, **_k: _Agent())
    step = StepConfig(
        name="review_code",
        agent="tier2_reviewer",
        outputs={"review": "code_review"},
        output_contracts={
            "review": ArtifactContract(
                kind="non_empty", aliases=("code_review", "review_report")
            )
        },
    )
    node = graph_module._make_step_node(step, WorkflowConfig(name="w", steps=[step]))
    with caplog.at_level(logging.WARNING):
        update = await node(initial_state())
    record = update["steps"]["review_code"]
    assert record["outputs"]["review"]["ok"] == 1
    assert "found no value" not in caplog.text
