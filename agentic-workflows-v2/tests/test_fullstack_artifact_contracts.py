"""Regression coverage for fullstack backend artifact handoffs."""

from __future__ import annotations

import json

import pytest
from langchain_core.messages import AIMessage

from agentic_v2.artifact_contracts import (
    ArtifactContract,
    ArtifactContractError,
    ContractDiagnostic,
)
from agentic_v2.langchain import graph as graph_module
from agentic_v2.langchain.config import (
    StepConfig,
    WorkflowConfig,
    _parse,
    load_workflow_config,
)
from agentic_v2.langchain.expressions import resolve_expression
from agentic_v2.langchain.graph_wiring import (
    build_task_description,
    resolve_inputs_into_context,
)
from agentic_v2.langchain.state import initial_state
from agentic_v2.workflows.loader import WorkflowLoader, WorkflowLoadError

_CAPTURED_PLACEHOLDER = (
    "OpenAPI spec not generated here; see backend_code for implementation"
)
_BACKEND = {
    "Program.cs": "var builder = WebApplication.CreateBuilder(args);",
    "Todo.cs": "public sealed record Todo(int Id, string Title);",
    "AppDbContext.cs": "public sealed class AppDbContext : DbContext {}",
}


_OTHER_STEP_OUTPUTS = {
    "design_architecture": {
        "api_spec": {"paths": ["/todos"]},
        "db_schema": {"tables": ["todos"]},
        "component_tree": {"root": "App"},
    },
    "generate_frontend": {
        "frontend_code": {"src/App.tsx": "export const App = () => null;"},
        "frontend_tests": {"src/App.test.tsx": "test('ok', () => {});"},
    },
    "generate_migrations": {"db_migrations": {"001.sql": "CREATE TABLE todos();"}},
    "generate_integration_tests": {
        "integration_tests": {"tests/test_e2e.py": "def test_e2e(): ..."}
    },
    "review_code": {"review_report": {"overall_status": "NEEDS_FIXES"}},
}


def _state_with_backend(outputs: dict[str, object]) -> dict:
    """Return run state where every step but generate_api answered well."""
    state = initial_state()
    for name, step_outputs in _OTHER_STEP_OUTPUTS.items():
        state["steps"][name] = {"status": "success", "outputs": step_outputs}
    state["steps"]["generate_api"] = {"status": "success", "outputs": outputs}
    return state


def _code_contract(*, aliases: tuple[str, ...] = ()) -> ArtifactContract:
    return ArtifactContract(kind="code_artifact", aliases=aliases)


def test_fullstack_yaml_declares_canonical_outputs_and_contracts() -> None:
    native = WorkflowLoader().load("fullstack_generation")
    native_generate = native.dag.steps["generate_api"]
    langchain = load_workflow_config("fullstack_generation")
    langchain_generate = next(
        step for step in langchain.steps if step.name == "generate_api"
    )

    assert list(native_generate.output_mapping) == ["backend_code", "backend_tests"]
    assert native_generate.output_contracts["backend_code"].aliases == ("api_code",)
    assert list(langchain_generate.outputs) == ["backend_code", "backend_tests"]
    assert langchain_generate.output_contracts["backend_tests"].aliases == (
        "api_tests",
    )

    prompt = build_task_description(langchain_generate, {})
    assert "backend_code" in prompt
    assert "backend_tests" in prompt
    assert "api_code" not in prompt
    assert "api_tests" not in prompt


def test_captured_backend_shape_reaches_every_real_yaml_consumer() -> None:
    config = load_workflow_config("fullstack_generation")
    native = WorkflowLoader().load("fullstack_generation")
    state = _state_with_backend(
        {
            "api_code": _CAPTURED_PLACEHOLDER,
            "backend_code": _BACKEND,
            "backend_tests": _BACKEND,
        }
    )

    consumers = {
        "generate_integration_tests",
        "review_code",
        "developer_rework",
        "assemble_feature",
    }
    encountered: set[str] = set()
    for step in config.steps:
        if step.name not in consumers:
            continue
        encountered.add(step.name)
        _ctx, resolved = resolve_inputs_into_context(step, state)
        assert resolved["backend"] == _BACKEND
        native_mapping = native.dag.steps[step.name].input_mapping["backend"]
        assert native_mapping.index("backend_code") < native_mapping.index("api_code")

    assert encountered == consumers
    all_code = resolve_expression(config.outputs["all_code"].from_expr, state)
    assert all_code["backend"] == _BACKEND
    native_all_code = native.outputs["all_code"].from_expr["backend"]
    assert native_all_code.index("backend_code") < native_all_code.index("api_code")


def test_all_real_yaml_consumers_reject_invalid_backend() -> None:
    config = load_workflow_config("fullstack_generation")
    state = _state_with_backend(
        {
            "backend_code": _CAPTURED_PLACEHOLDER,
            "api_code": _CAPTURED_PLACEHOLDER,
            "backend_tests": _BACKEND,
        }
    )

    rejected: set[str] = set()
    consumers = {
        "generate_integration_tests",
        "review_code",
        "developer_rework",
        "assemble_feature",
    }
    for step in config.steps:
        if step.name not in consumers:
            continue
        try:
            resolve_inputs_into_context(step, state)
        except ArtifactContractError as error:
            assert {item.field for item in error.diagnostics} == {"backend"}
            rejected.add(step.name)

    assert rejected == consumers


def test_real_yaml_consumers_accept_legacy_checkpoint_when_canonical_missing() -> None:
    config = load_workflow_config("fullstack_generation")
    review = next(step for step in config.steps if step.name == "review_code")
    state = _state_with_backend({"api_code": _BACKEND, "api_tests": _BACKEND})

    _ctx, resolved = resolve_inputs_into_context(review, state)

    assert resolved["backend"] == _BACKEND


class _ReplyAgent:
    def __init__(self, reply: str | Exception) -> None:
        self.reply = reply

    def invoke(self, _payload: object) -> dict[str, object]:
        if isinstance(self.reply, Exception):
            raise self.reply
        return {"messages": [AIMessage(content=self.reply)]}


class _RecordingTrace:
    def __init__(self) -> None:
        self.starts: list[dict[str, object]] = []
        self.completions: list[dict[str, object]] = []

    def emit_step_start(self, _name, _run_id, inputs) -> None:
        self.starts.append(inputs)

    def emit_step_complete(self, _name, _run_id, _status, outputs) -> None:
        self.completions.append(outputs)


def _wire_contract_node(
    monkeypatch,
    replies: dict[str, str | Exception],
    *,
    candidates: list[str],
    trace=None,
):
    created: list[str] = []

    def get_candidates(*_args, **_kwargs):
        return candidates

    def create_agent(
        _agent_name,
        *,
        tool_names=None,
        prompt_file=None,
        model_override=None,
    ):
        del tool_names, prompt_file
        created.append(model_override)
        return _ReplyAgent(replies[model_override])

    monkeypatch.setattr(
        graph_module,
        "get_model_candidates_for_tier",
        get_candidates,
    )
    monkeypatch.setattr(graph_module, "create_agent", create_agent)

    step = StepConfig(
        name="generate_api",
        agent="tier2_coder",
        outputs={"backend_code": "backend_code"},
        output_contracts={
            "backend_code": _code_contract(aliases=("api_code",)),
        },
    )
    workflow = WorkflowConfig(name="artifact_failover", steps=[step])
    return graph_module._make_step_node(step, workflow, trace_adapter=trace), created


async def test_langchain_contract_fails_over_from_placeholder_to_valid_code(
    monkeypatch,
) -> None:
    monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
    node, created = _wire_contract_node(
        monkeypatch,
        {
            "weak": json.dumps({"api_code": _CAPTURED_PLACEHOLDER}),
            "strong": json.dumps({"backend_code": _BACKEND}),
        },
        candidates=["weak", "strong"],
    )

    updated = await node(initial_state())

    assert created == ["weak", "strong"]
    assert updated["steps"]["generate_api"]["status"] == "success"
    assert updated["context"]["backend_code"] == _BACKEND
    assert len(updated["metadata"]["attempt_errors"]) == 1


async def test_langchain_contract_rejects_invalid_last_candidate(
    monkeypatch,
) -> None:
    monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
    trace = _RecordingTrace()
    node, created = _wire_contract_node(
        monkeypatch,
        {
            "weak": json.dumps({"api_code": _CAPTURED_PLACEHOLDER}),
            "also-weak": json.dumps({"backend_code": "not generated"}),
        },
        candidates=["weak", "also-weak"],
        trace=trace,
    )

    updated = await node(initial_state())

    assert created == ["weak", "also-weak"]
    assert updated["steps"]["generate_api"]["status"] == "failed"
    assert "backend_code" not in updated["context"]
    assert len(updated["steps"]["generate_api"]["outputs"]) == 0
    metadata = updated["steps"]["generate_api"]["metadata"]
    # Both candidates once, then the first rejected model asked again.
    assert metadata["attempted_models"] == ["weak", "also-weak", "weak", "weak"]
    fields = [a["contract_diagnostics"][0]["field"] for a in metadata["attempt_errors"]]
    assert fields == ["api_code", "backend_code", "api_code", "api_code"]
    assert trace.completions[-1]["attempt_errors"][-1]["retryable"] is False


async def test_provider_error_does_not_hide_the_contract_rejection(
    monkeypatch,
) -> None:
    monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
    node, _created = _wire_contract_node(
        monkeypatch,
        {
            "weak": json.dumps({"api_code": _CAPTURED_PLACEHOLDER}),
            "provider-error": RuntimeError("provider unavailable"),
        },
        candidates=["weak", "provider-error"],
    )

    updated = await node(initial_state())

    record = updated["steps"]["generate_api"]
    assert record["status"] == "failed"
    attempts = record["metadata"]["attempt_errors"]
    assert attempts[0]["contract_diagnostics"][0]["field"] == "api_code"
    # Diagnostics stay on the attempt they belong to.
    assert attempts[1]["error"] == "provider unavailable"
    assert "contract_diagnostics" not in attempts[1]


async def test_pre_invocation_contract_failure_emits_start_then_complete(
    monkeypatch,
) -> None:
    trace = _RecordingTrace()
    step = StepConfig(
        name="review_code",
        agent="tier3_reviewer",
        inputs={"backend": "${steps.generate_api.outputs.backend_code}"},
        input_contracts={"backend": _code_contract()},
    )
    workflow = WorkflowConfig(name="input_contract", steps=[step])
    node = graph_module._make_step_node(step, workflow, trace_adapter=trace)
    state = initial_state()
    state["steps"]["generate_api"] = {
        "status": "success",
        "outputs": {"backend_code": _CAPTURED_PLACEHOLDER},
    }

    updated = await node(state)

    assert updated["steps"]["review_code"]["status"] == "failed"
    assert trace.starts == [{}]
    assert len(trace.completions) == 1


async def test_no_llm_placeholder_is_explicitly_unsuccessful(monkeypatch) -> None:
    monkeypatch.setenv("AGENTIC_NO_LLM", "1")
    node, created = _wire_contract_node(
        monkeypatch,
        {"placeholder": _CAPTURED_PLACEHOLDER},
        candidates=["placeholder"],
    )

    updated = await node(initial_state())

    assert created == ["placeholder"]
    assert updated["steps"]["generate_api"]["status"] == "failed"
    assert updated["errors"]


async def test_tier0_node_input_contract_failure_emits_trace_and_diagnostics() -> None:
    """A tier-0 (deterministic) node enforces input contracts before running.

    Mirrors ``test_pre_invocation_contract_failure_emits_start_then_complete``
    for the tier1+ node, but for the ``_build_tier0_node`` closure: an
    ``agent`` string that ``parse_agent_tier`` routes to tier 0 must still
    fail closed on an invalid contracted input, before the deterministic
    handler ever runs, and still emit a start/complete trace pair.
    """
    trace = _RecordingTrace()
    step = StepConfig(
        name="parse_backend",
        agent="tier0_process",
        inputs={"backend": "${inputs.backend}"},
        input_contracts={"backend": _code_contract()},
    )
    workflow = WorkflowConfig(name="tier0_input_contract", steps=[step])
    node = graph_module._make_step_node(step, workflow, trace_adapter=trace)
    state = initial_state({"backend": "No backend code was available for review."})

    updated = await node(state)

    assert updated["steps"]["parse_backend"]["status"] == "failed"
    diagnostics = updated["steps"]["parse_backend"]["metadata"]["contract_diagnostics"]
    assert diagnostics[0]["field"] == "backend"
    assert trace.starts == [{}]
    assert len(trace.completions) == 1


async def test_tier0_node_output_contract_failure_produces_failed_result() -> None:
    """A tier-0 node's deterministic output is still checked against its output
    contract, and a violation fails the step (not a success).

    Uses the real ``tier0_process`` handler (echoes its ``text`` input into
    ``result``) so the contract violation is on genuine step output, not a
    stand-in.
    """
    step = StepConfig(
        name="process_backend",
        agent="tier0_process",
        inputs={"text": "${inputs.raw_text}"},
        outputs={"result": "result"},
        output_contracts={"result": _code_contract()},
    )
    workflow = WorkflowConfig(name="tier0_output_contract", steps=[step])
    node = graph_module._make_step_node(step, workflow)
    state = initial_state({"raw_text": "No backend code was available for review."})

    updated = await node(state)

    assert updated["steps"]["process_backend"]["status"] == "failed"
    assert updated["steps"]["process_backend"]["outputs"] == {}
    metadata = updated["steps"]["process_backend"]["metadata"]
    assert metadata["contract_diagnostics"][0]["field"] == "result"
    assert "result" not in updated["context"]


async def test_success_update_revalidation_failure_produces_failed_step(
    monkeypatch,
) -> None:
    """The final re-validation in ``_build_success_update`` fails closed.

    ``response_ok`` validates a candidate's text before it is accepted, but
    ``_build_success_update`` re-parses with a differently-filtered key list
    and validates again. If that second pass ever rejects, the step must
    surface a failed result with contract diagnostics instead of leaking a
    raw ``ArtifactContractError`` out of the node.
    """
    monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
    node, _created = _wire_contract_node(
        monkeypatch,
        {"model-a": json.dumps({"backend_code": _BACKEND})},
        candidates=["model-a"],
    )

    from agentic_v2.langchain import graph_wiring

    real_validate = graph_wiring.validate_and_normalize_artifacts
    output_contract_calls = 0

    def second_pass_rejects(values, contracts):
        nonlocal output_contract_calls
        if contracts:
            output_contract_calls += 1
            if output_contract_calls > 1:
                raise ArtifactContractError(
                    [
                        ContractDiagnostic(
                            field="backend_code",
                            kind="code_artifact",
                            code="placeholder",
                            message="rejected on the success-update pass",
                        )
                    ]
                )
        return real_validate(values, contracts)

    monkeypatch.setattr(
        graph_wiring,
        "validate_and_normalize_artifacts",
        second_pass_rejects,
    )

    updated = await node(initial_state())

    step_record = updated["steps"]["generate_api"]
    assert step_record["status"] == "failed"
    diagnostics = step_record["metadata"]["contract_diagnostics"]
    assert diagnostics[0]["code"] == "placeholder"
    assert output_contract_calls == 2


def test_native_loader_rejects_unbound_contract(tmp_path) -> None:
    (tmp_path / "unbound.yaml").write_text(
        """
name: unbound
steps:
  - name: generate
    agent: tier2_coder
    outputs:
      backend_code: backend_code
    output_contracts:
      missing: code_artifact
""",
        encoding="utf-8",
    )

    with pytest.raises(WorkflowLoadError, match="corresponding mapping"):
        WorkflowLoader(definitions_dir=tmp_path).load("unbound")


def test_native_loader_rejects_list_valued_contract_kind(tmp_path) -> None:
    """A YAML list as ``kind`` is a load error, not a crash."""
    (tmp_path / "list_kind.yaml").write_text(
        """
name: list_kind
steps:
  - name: generate
    agent: tier2_coder
    outputs:
      backend_code: backend_code
    output_contracts:
      backend_code:
        kind: [code_artifact]
""",
        encoding="utf-8",
    )

    with pytest.raises(WorkflowLoadError, match="kind must be one of"):
        WorkflowLoader(definitions_dir=tmp_path).load("list_kind")


def test_langchain_config_rejects_unbound_contract() -> None:
    with pytest.raises(ValueError, match="corresponding mapping"):
        _parse(
            {
                "name": "unbound",
                "steps": [
                    {
                        "name": "review",
                        "agent": "tier3_reviewer",
                        "inputs": {"backend": "${inputs.backend}"},
                        "input_contracts": {"missing": "code_artifact"},
                    }
                ],
            },
            "unbound",
        )


def test_generate_api_offers_the_model_no_tools() -> None:
    """The backend must come back inline, so generate_api binds no tools.

    With file_write on offer, a live model wrote the backend through it
    (a call the headless gate denies) and returned no backend_code
    artifact.
    """
    from agentic_v2.engine.tool_execution import build_tool_contracts
    from agentic_v2.models.router import ModelTier

    native = WorkflowLoader().load("fullstack_generation", use_cache=False)
    langchain_generate = next(
        step
        for step in load_workflow_config("fullstack_generation").steps
        if step.name == "generate_api"
    )

    for requested in (
        native.dag.steps["generate_api"].metadata["tools"],
        langchain_generate.tools,
    ):
        schemas, bound, _ = build_tool_contracts(ModelTier.TIER_2, requested)
        assert schemas == []
        assert bound == {}


def test_fullstack_code_steps_get_a_larger_token_budget() -> None:
    """The code-carrying steps run with 16384 tokens in both engines.

    A reasoning model spends its thinking from the same budget; at the
    TIER_2 default of 8192 the live gate saw an empty backend answer and
    a cut-off frontend one. The tester and the rework step ran out the
    same way, and assemble_feature, which repeats every file, was cut
    off at the TIER_1 default of 4096 on every live run. Other steps
    keep their tier default.
    """
    native = WorkflowLoader().load("fullstack_generation", use_cache=False)
    langchain = {
        step.name: step for step in load_workflow_config("fullstack_generation").steps
    }

    doubled = {
        "generate_api",
        "generate_frontend",
        "generate_integration_tests",
        "developer_rework",
        "assemble_feature",
    }
    for name in doubled:
        assert native.dag.steps[name].metadata["max_tokens"] == 16384
        params = langchain[name].model_params
        assert params is not None
        assert params.max_tokens == 16384

    others = set(native.dag.steps) - doubled
    assert others
    for name in others:
        assert native.dag.steps[name].metadata.get("max_tokens") is None


def test_empty_package_marker_passes_but_other_empty_files_fail() -> None:
    """An empty ``__init__.py`` is a valid Python file; an empty module is not."""
    from agentic_v2.artifact_contracts import validate_code_artifact

    assert (
        validate_code_artifact(
            "backend_code",
            {"app/__init__.py": "", "app/main.py": "app = object()"},
        )
        == []
    )
    diagnostics = validate_code_artifact(
        "backend_code", {"app/__init__.py": "", "app/main.py": "  "}
    )
    assert [d.code for d in diagnostics] == ["empty_source"]


def test_generate_migrations_offers_the_model_no_tools() -> None:
    """Migrations must come back inline, so generate_migrations binds no tools."""
    native = WorkflowLoader().load("fullstack_generation", use_cache=False)
    langchain_step = next(
        step
        for step in load_workflow_config("fullstack_generation").steps
        if step.name == "generate_migrations"
    )

    assert native.dag.steps["generate_migrations"].metadata["tools"] == []
    assert langchain_step.tools == []
