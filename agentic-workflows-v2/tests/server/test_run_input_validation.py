"""Tests for synchronous input validation on ``POST /api/run``.

A run submitted with missing or empty required inputs must be rejected with
a 422 at the endpoint instead of being accepted and erroring asynchronously
in the background task (which left the UI navigating to a live view that
immediately showed an input validation error).

Deterministic and key-free: the accepted-path test uses the real
``test_workflow`` definition (its only input is optional with a default),
and the rejection tests use ``fullstack_generation`` whose ``feature_spec``
input is required.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import BackgroundTasks, HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from agentic_v2.contracts import StepStatus
from agentic_v2.core.tenant import TenantContext
from agentic_v2.langchain.config import (
    InputConfig,
    WorkflowConfig,
    load_workflow_config,
)
from agentic_v2.server.app import create_app
from agentic_v2.server.models import WorkflowEvaluationRequest, WorkflowRunRequest
from agentic_v2.server.routes import workflows
from agentic_v2.workflows.workflow_io import (
    WorkflowValidationError,
    validate_workflow_inputs,
)


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("AGENTIC_NO_LLM", "1")
    # raise_server_exceptions off: background-task errors must not fail the
    # request assertions.
    return TestClient(create_app(), raise_server_exceptions=False)


# ---------------------------------------------------------------------------
# validate_workflow_inputs — shared helper
# ---------------------------------------------------------------------------


def _config(**inputs: InputConfig) -> WorkflowConfig:
    return WorkflowConfig(name="wf", inputs=dict(inputs), steps=[])


class TestValidateWorkflowInputs:
    def test_missing_required_input_raises(self) -> None:
        cfg = _config(spec=InputConfig(name="spec", required=True))
        with pytest.raises(
            WorkflowValidationError, match="Missing required input 'spec'"
        ):
            validate_workflow_inputs(cfg, {})

    def test_empty_required_string_raises(self) -> None:
        cfg = _config(spec=InputConfig(name="spec", required=True))
        with pytest.raises(ValueError, match="'spec' must not be empty"):
            validate_workflow_inputs(cfg, {"spec": "   "})

    def test_none_required_input_raises(self) -> None:
        cfg = _config(spec=InputConfig(name="spec", required=True))
        with pytest.raises(ValueError, match="'spec' must not be empty"):
            validate_workflow_inputs(cfg, {"spec": None})

    def test_none_optional_input_passes_through(self) -> None:
        cfg = _config(note=InputConfig(name="note", required=False))
        assert validate_workflow_inputs(cfg, {"note": None}) == {"note": None}

    def test_default_applied_for_omitted_input(self) -> None:
        cfg = _config(stack=InputConfig(name="stack", required=False, default="python"))
        assert validate_workflow_inputs(cfg, {}) == {"stack": "python"}

    def test_enum_violation_raises(self) -> None:
        cfg = _config(
            mode=InputConfig(name="mode", required=True, enum=["fast", "slow"])
        )
        with pytest.raises(ValueError, match="must be one of"):
            validate_workflow_inputs(cfg, {"mode": "warp"})

    def test_all_violations_reported_together(self) -> None:
        cfg = _config(
            spec=InputConfig(name="spec", required=True),
            code=InputConfig(name="code", required=True),
        )
        with pytest.raises(ValueError) as excinfo:
            validate_workflow_inputs(cfg, {"spec": ""})
        message = str(excinfo.value)
        assert "'spec' must not be empty" in message
        assert "Missing required input 'code'" in message

    def test_langchain_config_reexports_the_shared_validator(self) -> None:
        """The old LangChain import path resolves to the one shared validator."""
        from agentic_v2.langchain import config as lc_config

        assert lc_config.validate_workflow_inputs is validate_workflow_inputs


# ---------------------------------------------------------------------------
# POST /api/run — endpoint gating
# ---------------------------------------------------------------------------


class TestRunEndpointInputValidation:
    def test_missing_required_input_returns_422(self, client: TestClient) -> None:
        response = client.post(
            "/api/run",
            json={"workflow": "fullstack_generation", "input_data": {}},
        )
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert "Validation failed for workflow 'fullstack_generation'" in detail
        assert "feature_spec" in detail

    def test_empty_required_input_returns_422(self, client: TestClient) -> None:
        response = client.post(
            "/api/run",
            json={
                "workflow": "fullstack_generation",
                "input_data": {"feature_spec": ""},
            },
        )
        assert response.status_code == 422
        assert "must not be empty" in response.json()["detail"]

    def test_valid_inputs_accepted(self, client: TestClient) -> None:
        # test_workflow's only input is optional with a default — the real
        # config proves defaults satisfy validation at the endpoint.
        config = load_workflow_config("test_workflow")
        assert all(
            not cfg.required or cfg.default is not None
            for cfg in config.inputs.values()
        )
        response = client.post(
            "/api/run",
            json={"workflow": "test_workflow", "input_data": {}},
        )
        assert response.status_code == 200
        assert response.json()["status"] == "pending"


# ---------------------------------------------------------------------------
# POST /api/run -- dataset-backed evaluation resolves inputs before validation
#
# An evaluation-enabled request may legitimately submit empty ``input_data``:
# the dataset sample is expected to supply the workflow's required inputs.
# The route must call ``_resolve_evaluation_inputs`` first and validate its
# *returned* (merged) inputs -- not the raw, possibly-empty request body.
# ---------------------------------------------------------------------------


def _request(path: str = "/api/run") -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "headers": [],
        "app": SimpleNamespace(state=SimpleNamespace(agentic_oidc_enabled=False)),
    }
    return Request(scope)


async def _noop_audit(*_args: Any, **_kwargs: Any) -> None:
    return None


def _patch_run_route_for_evaluation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    workflow_def: WorkflowConfig,
    resolved_inputs: dict[str, Any],
) -> None:
    """Patch run_workflow dependencies, stubbing only dataset resolution.

    Everything else (``validate_workflow_inputs``, the adapter/background-task
    plumbing) runs for real, so the test exercises the actual call ordering
    instead of a mocked stand-in for it.
    """
    registry = SimpleNamespace(
        get_adapter=lambda _name: object(),
        list_adapters=lambda: ["native", "langchain"],
    )
    monkeypatch.setattr("agentic_v2.adapters.get_registry", lambda: registry)
    monkeypatch.setattr(workflows, "_require_langchain_runtime", lambda: None)
    monkeypatch.setattr(workflows, "load_workflow_config", lambda _name: workflow_def)
    monkeypatch.setattr(workflows, "audit_request_event", _noop_audit)
    monkeypatch.setattr(workflows, "tenant_dataset_dir", lambda _tenant_id: tmp_path)

    def _fake_resolve_evaluation_inputs(
        _workflow_def: Any,
        _evaluation: Any,
        _run_id: str,
        _workflow_inputs: dict[str, Any],
        **_kwargs: Any,
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        return dict(resolved_inputs), {"sample": "data"}, {"dataset_id": "ds1"}

    monkeypatch.setattr(
        workflows,
        "_resolve_evaluation_inputs",
        _fake_resolve_evaluation_inputs,
    )


def _evaluation_request() -> WorkflowEvaluationRequest:
    return WorkflowEvaluationRequest(
        enabled=True, dataset_source="repository", dataset_id="ds1"
    )


async def test_dataset_resolution_runs_before_input_validation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A dataset sample that fills the required input is accepted.

    Regression guard: if the route validated ``request.input_data`` directly
    instead of the merged inputs returned by dataset resolution, this would
    422 on the empty ``input_data`` even though the resolved sample supplies
    the required 'feature_spec' input.
    """
    workflow_def = WorkflowConfig(
        name="wf",
        inputs={"feature_spec": InputConfig(name="feature_spec", required=True)},
        steps=[],
    )
    _patch_run_route_for_evaluation(
        monkeypatch, tmp_path, workflow_def, {"feature_spec": "from dataset"}
    )
    background_tasks = BackgroundTasks()
    tenant = TenantContext(tenant_id="tenant-a", source="default")

    captured_inputs: list[dict[str, Any]] = []

    async def _fake_run_and_evaluate(*args: Any, **_kwargs: Any) -> None:
        captured_inputs.append(args[2])

    monkeypatch.setattr(workflows, "_run_and_evaluate", _fake_run_and_evaluate)

    response = await workflows.run_workflow(
        WorkflowRunRequest(
            workflow="wf",
            input_data={},
            adapter="langchain",
            evaluation=_evaluation_request(),
        ),
        background_tasks,
        _request(),
        tenant,
    )

    assert response.status == StepStatus.PENDING
    entry = workflows.run_registry.get(response.run_id)
    assert entry is not None
    await entry.task
    assert captured_inputs == [{"feature_spec": "from dataset"}]


async def test_defaults_and_extras_reach_background_task(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Declared defaults are applied to the queued inputs, and undeclared extras survive
    the merge.

    Regression guard: the route must not discard ``validate_workflow_inputs``'s
    return value (defaults would be lost to non-LangChain adapters that seed
    ``ExecutionContext`` directly), and must not replace the inputs wholesale
    (undeclared keys carried by the request or a dataset sample would vanish).
    """
    workflow_def = WorkflowConfig(
        name="wf",
        inputs={
            "spec": InputConfig(name="spec", required=True),
            "stack": InputConfig(name="stack", required=False, default="python"),
        },
        steps=[],
    )
    # Reuses the evaluation patch helper; the dataset-resolution stub is
    # simply never called for a request without evaluation.
    _patch_run_route_for_evaluation(monkeypatch, tmp_path, workflow_def, {})
    captured_inputs: list[dict[str, Any]] = []

    async def _fake_run_and_evaluate(*args: Any, **_kwargs: Any) -> None:
        captured_inputs.append(args[2])

    monkeypatch.setattr(workflows, "_run_and_evaluate", _fake_run_and_evaluate)
    background_tasks = BackgroundTasks()
    tenant = TenantContext(tenant_id="tenant-a", source="default")

    response = await workflows.run_workflow(
        WorkflowRunRequest(
            workflow="wf",
            input_data={"spec": "a note app", "extra_context": "keep-me"},
            adapter="langchain",
        ),
        background_tasks,
        _request(),
        tenant,
    )

    assert response.status == StepStatus.PENDING
    entry = workflows.run_registry.get(response.run_id)
    assert entry is not None
    await entry.task
    assert captured_inputs == [
        {
            "spec": "a note app",
            "extra_context": "keep-me",
            "stack": "python",
        }
    ]


async def test_dataset_resolution_still_enforces_required_inputs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A dataset sample that leaves a required input empty is still rejected.

    Confirms dataset resolution is not a way to bypass
    ``validate_workflow_inputs`` -- validation still runs (and rejects) on
    the merged inputs after resolution.
    """
    workflow_def = WorkflowConfig(
        name="wf",
        inputs={"feature_spec": InputConfig(name="feature_spec", required=True)},
        steps=[],
    )
    _patch_run_route_for_evaluation(
        monkeypatch, tmp_path, workflow_def, {"feature_spec": "   "}
    )
    background_tasks = BackgroundTasks()
    tenant = TenantContext(tenant_id="tenant-a", source="default")

    with pytest.raises(HTTPException) as exc_info:
        await workflows.run_workflow(
            WorkflowRunRequest(
                workflow="wf",
                input_data={},
                adapter="langchain",
                evaluation=_evaluation_request(),
            ),
            background_tasks,
            _request(),
            tenant,
        )

    assert exc_info.value.status_code == 422
    assert "feature_spec" in exc_info.value.detail
    assert background_tasks.tasks == []


# ---------------------------------------------------------------------------
# Files named by an API caller
# ---------------------------------------------------------------------------


class TestCodeFileStaysInsideTheBaseDir:
    """The parser hands the whole file to the model and the run record."""

    @pytest.fixture()
    def run_code_review(self, monkeypatch: pytest.MonkeyPatch) -> Any:
        def _run(code_file: str, base: Path | None) -> None:
            settings = SimpleNamespace(agentic_file_base_dir=base and str(base))
            monkeypatch.setattr(workflows, "get_settings", lambda: settings)
            workflows._reject_files_outside_base(
                load_workflow_config("code_review"), {"code_file": code_file}
            )

        return _run

    def test_file_is_refused_without_a_base_dir(
        self, run_code_review: Any, tmp_path: Path
    ) -> None:
        source = tmp_path / "private.py"
        source.write_text("x = 1\n", encoding="utf-8")
        with pytest.raises(HTTPException) as error:
            run_code_review(str(source), None)
        assert error.value.status_code == 422
        assert str(source) not in error.value.detail

    def test_only_files_inside_the_base_dir_are_accepted(
        self, run_code_review: Any, tmp_path: Path
    ) -> None:
        base = tmp_path / "repo"
        base.mkdir()
        (base / "a.py").write_text("x = 1\n", encoding="utf-8")
        outside = tmp_path / "b.py"
        outside.write_text("x = 1\n", encoding="utf-8")
        run_code_review(str(base / "a.py"), base)
        for path in (outside, base / ".." / "b.py"):
            with pytest.raises(HTTPException):
                run_code_review(str(path), base)

    @pytest.mark.parametrize("code", ["def f():\n    return 1\n", "import os.path"])
    def test_inline_code_reaches_the_run(self, run_code_review: Any, code: str) -> None:
        run_code_review(code, None)

    def test_the_answer_does_not_say_whether_a_file_exists(
        self, run_code_review: Any, tmp_path: Path
    ) -> None:
        base = tmp_path / "repo"
        base.mkdir()
        present = tmp_path / "present.py"
        present.write_text("x = 1\n", encoding="utf-8")
        answers = []
        for path in (present, tmp_path / "missing.py"):
            with pytest.raises(HTTPException) as error:
                run_code_review(str(path), base)
            answers.append((error.value.status_code, error.value.detail))
        assert answers[0] == answers[1]

    def test_a_missing_file_inside_the_base_dir_reaches_the_run(
        self, run_code_review: Any, tmp_path: Path
    ) -> None:
        run_code_review(str(tmp_path / "missing.py"), tmp_path)

    def test_only_inputs_the_parser_reads_are_checked(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        settings = SimpleNamespace(agentic_file_base_dir=None)
        monkeypatch.setattr(workflows, "get_settings", lambda: settings)
        workflow = load_workflow_config("code_review")
        inputs = {"code_file": "import os.path", "review_depth": "quick"}
        workflows._reject_files_outside_base(workflow, inputs)
        # The parser reads this name from the context even when undeclared.
        with pytest.raises(HTTPException):
            workflows._reject_files_outside_base(
                workflow, {**inputs, "file_path": "secret.txt"}
            )

    def test_the_run_endpoint_applies_the_rule(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        settings = SimpleNamespace(agentic_file_base_dir=None)
        monkeypatch.setattr(workflows, "get_settings", lambda: settings)
        response = client.post(
            "/api/run",
            json={"workflow": "code_review", "input_data": {"code_file": __file__}},
        )
        assert response.status_code == 422
        assert "AGENTIC_FILE_BASE_DIR" in response.text

    def test_workflow_input_default_file_path_is_rejected_on_run(
        self, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """POST /api/workflows with a default file path + POST /api/run returns 422."""
        from agentic_v2.langchain import config as lc_config
        from agentic_v2.settings import get_settings

        defs_dir = tmp_path / "defs"
        defs_dir.mkdir()
        canary = tmp_path / "canary_secret.py"
        canary.write_text("CANARY = 'secret-default-read'\n", encoding="utf-8")

        monkeypatch.setattr(lc_config, "_DEFAULT_DEFINITIONS_DIR", defs_dir)
        monkeypatch.delenv("AGENTIC_FILE_BASE_DIR", raising=False)
        get_settings.cache_clear()
        lc_config.load_workflow_config.cache_clear()

        try:
            create_payload = {
                "name": "test_tier0_default_read",
                "document": {
                    "name": "test_tier0_default_read",
                    "inputs": {
                        "code_file": {"type": "string", "default": str(canary)},
                    },
                    "steps": [
                        {
                            "name": "read_step",
                            "agent": "tier0_parser",
                            "inputs": {"file_path": "${inputs.code_file}"},
                        }
                    ],
                },
            }
            created = client.post("/api/workflows", json=create_payload)
            assert created.status_code == 201, created.text

            run_resp = client.post(
                "/api/run",
                json={
                    "workflow": "test_tier0_default_read",
                    "adapter": "native",
                    "input_data": {},
                },
            )
            assert run_resp.status_code == 422
            assert "AGENTIC_FILE_BASE_DIR" in run_resp.text
            assert str(canary) not in run_resp.text
        finally:
            lc_config.load_workflow_config.cache_clear()
            get_settings.cache_clear()

    def test_literal_step_input_file_path_is_rejected_on_run(
        self, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Literal file paths inside tier0_parser step.inputs are rejected."""
        from agentic_v2.langchain import config as lc_config
        from agentic_v2.settings import get_settings

        defs_dir = tmp_path / "defs"
        defs_dir.mkdir()
        canary = tmp_path / "literal_secret.py"
        canary.write_text("CANARY = 'secret-literal-read'\n", encoding="utf-8")

        monkeypatch.setattr(lc_config, "_DEFAULT_DEFINITIONS_DIR", defs_dir)
        monkeypatch.delenv("AGENTIC_FILE_BASE_DIR", raising=False)
        get_settings.cache_clear()
        lc_config.load_workflow_config.cache_clear()

        try:
            create_payload = {
                "name": "test_tier0_literal_read",
                "document": {
                    "name": "test_tier0_literal_read",
                    "inputs": {},
                    "steps": [
                        {
                            "name": "read_step",
                            "agent": "tier0_parser",
                            "inputs": {"file_path": str(canary)},
                        }
                    ],
                },
            }
            created = client.post("/api/workflows", json=create_payload)
            assert created.status_code == 201, created.text

            run_resp = client.post(
                "/api/run",
                json={
                    "workflow": "test_tier0_literal_read",
                    "adapter": "native",
                    "input_data": {},
                },
            )
            assert run_resp.status_code == 422
            assert "AGENTIC_FILE_BASE_DIR" in run_resp.text
        finally:
            lc_config.load_workflow_config.cache_clear()
            get_settings.cache_clear()

    def test_tier0_integrity_outside_tool_calls_path_is_rejected(
        self, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """tier0_integrity steps reject outside tool_calls_path at submit time."""
        from agentic_v2.langchain import config as lc_config
        from agentic_v2.settings import get_settings

        defs_dir = tmp_path / "defs"
        defs_dir.mkdir()
        allowed_dir = tmp_path / "allowed"
        allowed_dir.mkdir()
        outside = tmp_path / "outside_calls.jsonl"
        outside.write_text("{}\n", encoding="utf-8")

        monkeypatch.setattr(lc_config, "_DEFAULT_DEFINITIONS_DIR", defs_dir)
        monkeypatch.setenv("AGENTIC_FILE_BASE_DIR", str(allowed_dir))
        get_settings.cache_clear()
        lc_config.load_workflow_config.cache_clear()

        try:
            create_payload = {
                "name": "test_tier0_integrity_read",
                "document": {
                    "name": "test_tier0_integrity_read",
                    "inputs": {
                        "calls_file": {"type": "string", "required": False},
                    },
                    "steps": [
                        {
                            "name": "audit_step",
                            "agent": "tier0_integrity",
                            "inputs": {"tool_calls_path": "${inputs.calls_file}"},
                        }
                    ],
                },
            }
            created = client.post("/api/workflows", json=create_payload)
            assert created.status_code == 201, created.text

            run_resp = client.post(
                "/api/run",
                json={
                    "workflow": "test_tier0_integrity_read",
                    "adapter": "native",
                    "input_data": {"calls_file": str(outside)},
                },
            )
            assert run_resp.status_code == 422
            assert "AGENTIC_FILE_BASE_DIR" in run_resp.text
        finally:
            lc_config.load_workflow_config.cache_clear()
            get_settings.cache_clear()

    def test_evaluation_materialized_artifact_remains_allowed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Evaluation artifacts under tenant _inputs remain allowed when base dir is unset."""
        from agentic_v2.core.tenant import TenantContext
        from agentic_v2.engine.code_parsing import allow_code_parsing_dirs, parse_code
        from agentic_v2.server.models import (
            WorkflowEvaluationRequest,
            WorkflowRunRequest,
        )
        from agentic_v2.settings import get_settings

        tenant_dir = tmp_path / "datasets" / "default"
        artifacts_dir = tenant_dir / "_inputs"
        artifacts_dir.mkdir(parents=True)
        materialized = artifacts_dir / "run-eval_code_file.py"
        materialized.write_text("def from_dataset():\n    return 7\n", encoding="utf-8")

        monkeypatch.delenv("AGENTIC_FILE_BASE_DIR", raising=False)
        get_settings.cache_clear()
        monkeypatch.setattr(workflows, "tenant_dataset_dir", lambda _tid: tenant_dir)
        monkeypatch.setattr(
            workflows,
            "_resolve_evaluation_inputs",
            lambda _wf, _ev, _rid, inp, **_kw: (
                {**inp, "code_file": str(materialized)},
                {"code": "def from_dataset():\n    return 7\n"},
                {"dataset": "synthetic"},
            ),
        )

        wf = load_workflow_config("code_review")
        req = WorkflowRunRequest(
            workflow="code_review",
            input_data={},
            evaluation=WorkflowEvaluationRequest(enabled=True, dataset_source="local"),
        )
        merged, _, _ = workflows._prepare_run_inputs(
            req,
            wf,
            "run-eval",
            TenantContext(tenant_id="default", source="default"),
        )
        assert merged["code_file"] == str(materialized)

        with allow_code_parsing_dirs(artifacts_dir):
            parsed = parse_code(str(materialized))
        assert parsed["parsed_ast"]["functions"] == ["from_dataset"]
