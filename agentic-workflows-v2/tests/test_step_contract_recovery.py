"""Steps that break their output contract recover, or fail with the reason.

Covers the 2026-12-21 LangGraph rework failures: a model wrote a "no changes"
block for an optional artifact, the contract rejected the whole answer, the
only other candidate was a model that did not exist, and the run log blamed
that model instead of the rejected artifact.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from langchain_core.messages import AIMessage

from agentic_v2.artifact_contracts import (
    ArtifactContract,
    ArtifactContractError,
    output_key_instructions,
    validate_and_normalize_artifacts,
)
from agentic_v2.contracts import StepResult, StepStatus
from agentic_v2.engine import agent_resolver
from agentic_v2.engine.context import ExecutionContext
from agentic_v2.engine.prompt_assembly import (
    SENTINEL_OUTPUT_INSTRUCTIONS,
    build_system_prompt,
)
from agentic_v2.engine.step import RetryConfig, StepDefinition, StepExecutor
from agentic_v2.langchain import graph as graph_module
from agentic_v2.langchain import graph_failover
from agentic_v2.langchain.config import (
    StepConfig,
    WorkflowConfig,
    load_workflow_config,
)
from agentic_v2.langchain.expressions import resolve_expression
from agentic_v2.langchain.graph_wiring import (
    build_task_description,
    resolve_inputs_into_context,
)
from agentic_v2.langchain.state import initial_state
from agentic_v2.workflows.loader import WorkflowLoader

_CODE = {"app/main.py": "print('ok')\n"}
_CONTRACTS = {
    "backend_code": ArtifactContract(kind="code_artifact"),
    "frontend_code": ArtifactContract(kind="code_artifact", required=False),
}
_REJECTED = json.dumps({"backend_code": _CODE, "frontend_code": "No changes."})
_ACCEPTED = json.dumps({"backend_code": _CODE})
_MISSING_MODEL = RuntimeError("model 'qwen3-coder:30b' not found")


class _ScriptedAgent:
    """Replies with the next scripted answer and records every prompt."""

    def __init__(
        self, replies: list[str | Exception | AIMessage], prompts: list[str]
    ) -> None:
        self._replies = replies
        self._prompts = prompts

    def invoke(self, payload: dict[str, Any], **_kwargs: Any) -> dict[str, Any]:
        self._prompts.append(payload["messages"][-1].content)
        reply = self._replies.pop(0) if len(self._replies) > 1 else self._replies[0]
        if isinstance(reply, Exception):
            raise reply
        message = reply if isinstance(reply, AIMessage) else AIMessage(content=reply)
        return {"messages": [message]}


async def _run_step(
    monkeypatch: pytest.MonkeyPatch,
    replies: dict[str, list[str | Exception | AIMessage]],
) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """Run one contracted LangGraph step; return its record and the prompts."""
    monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
    monkeypatch.setattr(graph_failover, "PROVIDER_RETRY_DELAY_SECONDS", 0)
    prompts: dict[str, list[str]] = {model: [] for model in replies}
    monkeypatch.setattr(
        graph_module, "get_model_candidates_for_tier", lambda *_a, **_k: list(replies)
    )
    monkeypatch.setattr(
        graph_module,
        "create_agent",
        lambda *_a, model_override=None, **_k: _ScriptedAgent(
            replies[model_override], prompts[model_override]
        ),
    )
    step = StepConfig(
        name="developer_rework",
        agent="tier2_coder",
        outputs={"backend_code": "backend", "frontend_code": "frontend"},
        output_contracts=_CONTRACTS,
    )
    node = graph_module._make_step_node(
        step, WorkflowConfig(name="recovery", steps=[step])
    )
    updated = await node(initial_state())
    return updated["steps"]["developer_rework"], prompts


async def test_rejected_answer_is_asked_again_when_no_other_model_works(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record, prompts = await _run_step(
        monkeypatch, {"good": [_REJECTED, _ACCEPTED], "gone": [_MISSING_MODEL]}
    )

    assert record["status"] == "success"
    assert record["outputs"]["backend_code"] == _CODE
    assert len(prompts["good"]) == 2
    # The model is told what was wrong, or it repeats the same answer.
    assert "frontend_code" in prompts["good"][1]
    assert "rejected" in prompts["good"][1]


async def test_exhausted_step_records_why_each_attempt_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record, prompts = await _run_step(
        monkeypatch, {"good": [_REJECTED], "gone": [_MISSING_MODEL]}
    )

    assert record["status"] == "failed"
    assert 2 <= len(prompts["good"]) <= 4, "asking again must be bounded"
    attempts = record["metadata"]["attempt_errors"]
    assert [a["model"] for a in attempts][:2] == ["good", "gone"]
    assert attempts[0]["contract_diagnostics"][0]["field"] == "frontend_code"
    # The log must show what the model wrote, not only that it was rejected.
    assert attempts[0]["rejected_response"] == _REJECTED
    assert "rejected_response" not in attempts[1]
    assert "frontend_code" in record["error"]


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        (AIMessage(content=""), "the answer was empty"),
        (
            AIMessage(content="{", response_metadata={"done_reason": "length"}),
            "the answer was cut off at the token limit",
        ),
        (AIMessage(content="{", response_metadata={"done_reason": "stop"}), None),
    ],
)
async def test_an_empty_or_cut_off_answer_is_named_as_such(
    monkeypatch: pytest.MonkeyPatch, answer: AIMessage, said: str | None
) -> None:
    record, prompts = await _run_step(monkeypatch, {"good": [answer, _ACCEPTED]})

    assert record["status"] == "success"
    error = record["metadata"]["attempt_errors"][0]["error"]
    assert "backend_code is required but missing" in error
    if said is None:
        assert "the answer was" not in error
    else:
        assert said in error
        assert said in prompts["good"][1]


async def test_a_passing_provider_error_is_retried_once_when_no_model_answered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dropped = TimeoutError("connection timed out")
    record, prompts = await _run_step(monkeypatch, {"only": [dropped, _ACCEPTED]})

    assert record["status"] == "success"
    # Nothing was wrong with an answer, so the task is sent unchanged.
    assert prompts["only"][0] == prompts["only"][1]


async def test_provider_errors_are_retried_only_once_and_only_when_retryable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record, prompts = await _run_step(
        monkeypatch,
        {"down": [TimeoutError("timed out")], "gone": [ValueError("bad request")]},
    )

    assert record["status"] == "failed"
    assert {model: len(p) for model, p in prompts.items()} == {"down": 2, "gone": 1}


async def test_no_provider_retry_once_another_model_answered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record, prompts = await _run_step(
        monkeypatch, {"down": [TimeoutError("timed out")], "good": [_ACCEPTED]}
    )

    assert record["status"] == "success"
    assert len(prompts["down"]) == 1


async def test_long_rejected_answer_is_shortened_in_the_log(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    long_answer = "START" + "x" * 50_000 + "END"
    record, _ = await _run_step(monkeypatch, {"good": [long_answer]})

    logged = record["metadata"]["attempt_errors"][0]["rejected_response"]
    assert len(logged) < 10_000
    assert logged.startswith("START")
    assert logged.endswith("END")


@pytest.mark.parametrize(
    "step_name",
    ["generate_migrations", "generate_integration_tests", "developer_rework"],
)
def test_langchain_prompt_explains_the_blocks_it_asks_for(step_name: str) -> None:
    """Only the coder persona describes the blocks, and not every agent has it.

    Asked for a block nobody had described, four models in a row
    returned no migrations (live run, 2026-12-21).
    """
    config = load_workflow_config("fullstack_generation")
    step = next(s for s in config.steps if s.name == step_name)

    prompt = build_task_description(step, {})

    assert prompt.endswith(SENTINEL_OUTPUT_INSTRUCTIONS)


def test_optional_outputs_are_never_demanded_from_the_model() -> None:
    text = output_key_instructions(
        {"backend_code": "b", "frontend_code": "f"}, _CONTRACTS
    )
    required, optional = text.split("Optional", 1)
    assert "backend_code" in required
    assert "frontend_code" not in required
    assert "frontend_code" in optional


@pytest.mark.parametrize("engine", ["native", "langchain"])
def test_rework_prompt_lists_unchanged_artifacts_as_optional(engine: str) -> None:
    if engine == "langchain":
        config = load_workflow_config("fullstack_generation")
        step = next(s for s in config.steps if s.name == "developer_rework")
        prompt = build_task_description(step, {})
        assert "Return your result as JSON" not in prompt
    else:
        native = WorkflowLoader().load("fullstack_generation", use_cache=False)
        rework = native.dag.steps["developer_rework"]
        prompt = build_system_prompt(
            agent_name="tier2_coder",
            description=rework.description,
            all_vars={},
            expected_output_keys=list(rework.output_mapping),
            bound_tool_names=[],
            persona_prompt=None,
            output_contracts=rework.output_contracts,
        )
    must = prompt.split("MUST include", 1)[1].split("Optional", 1)[0]
    assert "rework_report" in must
    for key in ("backend_code", "frontend_code", "migrations", "integration_tests"):
        assert key not in must, key


@pytest.mark.parametrize(
    "value", [None, "", "  ", {}, [], {"placeholder": True, "key": "api_spec"}]
)
def test_non_empty_contract_rejects_hollow_values(value: Any) -> None:
    with pytest.raises(ArtifactContractError) as caught:
        validate_and_normalize_artifacts(
            {"api_spec": value}, {"api_spec": ArtifactContract(kind="non_empty")}
        )
    assert caught.value.diagnostics[0].kind == "non_empty"


@pytest.mark.parametrize("value", ["openapi: 3.1", {"paths": ["/todos"]}, ["x"], 0])
def test_non_empty_contract_accepts_real_values(value: Any) -> None:
    assert validate_and_normalize_artifacts(
        {"api_spec": value}, {"api_spec": ArtifactContract(kind="non_empty")}
    ) == {"api_spec": value}


def test_fullstack_consumers_reject_a_missing_upstream_artifact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
    config = load_workflow_config("fullstack_generation")
    steps = {step.name: step for step in config.steps}
    for name in ("generate_api", "generate_frontend", "generate_migrations"):
        with pytest.raises(ArtifactContractError):
            resolve_inputs_into_context(steps[name], initial_state())


def test_langchain_coalesce_uses_a_literal_fallback() -> None:
    state = initial_state()
    state["steps"]["scan"] = {"status": "skipped", "outputs": {}}
    expression = "${coalesce(steps.scan.outputs.result, 'not_assessed')}"
    assert resolve_expression(expression, state) == "not_assessed"


async def test_native_log_keeps_why_a_recovered_step_was_retried() -> None:
    answers: list[dict[str, Any]] = [{"backend_code": "I cannot provide it."}]

    async def write_code(_ctx: ExecutionContext) -> dict[str, Any]:
        return answers.pop() if answers else {"backend_code": _CODE}

    step = StepDefinition(
        name="developer_rework",
        func=write_code,
        retry=RetryConfig(max_retries=1, base_delay_seconds=0),
        output_contracts={"backend_code": ArtifactContract(kind="code_artifact")},
    )
    result = await StepExecutor().execute(step, ExecutionContext())

    assert result.status == StepStatus.SUCCESS
    (attempt,) = result.metadata["attempt_errors"]
    assert attempt["attempt"] == 1
    assert "backend_code" in attempt["error"]


async def _run_native_step(
    monkeypatch: pytest.MonkeyPatch, replies: list[str | Exception]
) -> tuple[StepResult, list[str]]:
    """Run one native code step against scripted answers; return its prompts."""
    prompts: list[str] = []

    async def answer(**call: Any) -> tuple[str, str, int, int]:
        prompts.append(call["messages"][0]["content"])
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply, "beam:cloud", 10, 0

    monkeypatch.setattr(agent_resolver, "_run_native_tool_loop", answer)
    step = agent_resolver.resolve_agent(
        StepDefinition(
            name="developer_rework",
            description="Fix the review findings.",
            retry=RetryConfig(max_retries=1, base_delay_seconds=0),
            output_mapping={"backend_code": "backend_code"},
            output_contracts={"backend_code": ArtifactContract(kind="code_artifact")},
            metadata={"agent": "tier2_coder", "tools": [], "tool_path": "native"},
        )
    )
    return await StepExecutor().execute(step, ExecutionContext()), prompts


async def test_native_tells_the_model_why_its_answer_was_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refused = json.dumps({"backend_code": "I cannot provide it."})
    result, prompts = await _run_native_step(monkeypatch, [refused, _ACCEPTED])

    assert result.status == StepStatus.SUCCESS
    assert "was rejected" not in prompts[0]
    assert "Your previous answer to this task was rejected: backend_code" in prompts[1]


async def test_native_does_not_blame_the_model_for_a_failed_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, prompts = await _run_native_step(
        monkeypatch, [ConnectionError("connection reset"), _ACCEPTED]
    )

    assert result.status == StepStatus.SUCCESS
    assert "was rejected" not in prompts[1]
