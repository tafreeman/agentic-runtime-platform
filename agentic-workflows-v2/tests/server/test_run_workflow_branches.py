"""Characterization tests for the remaining ``run_workflow`` branches.

These pin the unknown-adapter 422, the client-chosen ``run_id`` 409, the
500 wrap of unexpected errors, the NoProviderConfiguredError pass-through,
and the order of side effects (tenant bind, background task, audit event)
with the audit metadata. Expected values come from the current behaviour.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import BackgroundTasks, HTTPException
from starlette.requests import Request

from agentic_v2.contracts import StepStatus
from agentic_v2.core.errors import NoProviderConfiguredError
from agentic_v2.core.tenant import TenantContext
from agentic_v2.server import websocket
from agentic_v2.server.models import WorkflowRunRequest
from agentic_v2.server.routes import workflows

TENANT = TenantContext(tenant_id="tenant-a", source="default")


def _request() -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/run",
        "headers": [],
        "app": SimpleNamespace(state=SimpleNamespace(agentic_oidc_enabled=False)),
    }
    return Request(scope)


def _patch_happy_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, events: list[Any]
) -> None:
    registry = SimpleNamespace(
        get_adapter=lambda _name: object(),
        list_adapters=lambda: ["native", "langchain"],
    )
    monkeypatch.setattr("agentic_v2.adapters.get_registry", lambda: registry)
    monkeypatch.setattr(workflows, "_require_langchain_runtime", lambda: None)
    monkeypatch.setattr(
        workflows,
        "load_workflow_config",
        lambda _name: SimpleNamespace(name="wf", inputs={}, steps=[]),
    )
    monkeypatch.setattr(workflows, "tenant_dataset_dir", lambda _tenant_id: tmp_path)

    async def _audit(*args: Any, **kwargs: Any) -> None:
        events.append(("audit", args[1:], kwargs))

    monkeypatch.setattr(workflows, "audit_request_event", _audit)


@pytest.fixture(autouse=True)
def _isolated_run_bindings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test its own run-id bindings so the ids bound here do not leak."""
    monkeypatch.setattr(websocket.manager, "_run_tenants", {})


async def test_unknown_adapter_is_422(monkeypatch: pytest.MonkeyPatch) -> None:
    def _missing(_name: str) -> object:
        raise KeyError("nope")

    registry = SimpleNamespace(
        get_adapter=_missing, list_adapters=lambda: ["native", "langchain"]
    )
    monkeypatch.setattr("agentic_v2.adapters.get_registry", lambda: registry)

    with pytest.raises(HTTPException) as exc_info:
        await workflows.run_workflow(
            WorkflowRunRequest(workflow="wf", input_data={}, adapter="bogus"),
            BackgroundTasks(),
            _request(),
            TENANT,
        )

    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == (
        "Unknown adapter: 'bogus'. Available: ['native', 'langchain']"
    )


async def test_side_effect_order_and_audit_metadata(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events: list[Any] = []
    _patch_happy_path(monkeypatch, tmp_path, events)
    real_bind = websocket.manager.bind_run_tenant

    def _bind(run_id: str, tenant_id: str) -> bool:
        events.append(("bind", run_id, tenant_id))
        return real_bind(run_id, tenant_id)

    monkeypatch.setattr(websocket.manager, "bind_run_tenant", _bind)
    submitted: list[dict[str, Any]] = []

    async def _fake_run_and_evaluate(*args: Any, **kwargs: Any) -> None:
        submitted.append({"args": args, "kwargs": kwargs})

    monkeypatch.setattr(workflows, "_run_and_evaluate", _fake_run_and_evaluate)
    real_submit = workflows.run_registry.submit

    def _submit(run_id: str, tenant_id: str, coro: Any) -> Any:
        events.append(("task", "_run_and_evaluate"))
        return real_submit(run_id, tenant_id, coro)

    monkeypatch.setattr(workflows.run_registry, "submit", _submit)
    background_tasks = BackgroundTasks()

    response = await workflows.run_workflow(
        WorkflowRunRequest(
            workflow="wf",
            input_data={"x": 1},
            adapter="native",
            run_id="order-check-1",
        ),
        background_tasks,
        _request(),
        TENANT,
    )

    assert response.run_id == "order-check-1"
    assert response.status == StepStatus.PENDING
    assert [e[0] for e in events] == ["bind", "task", "audit"]
    assert events[0] == ("bind", "order-check-1", "tenant-a")
    assert events[1] == ("task", "_run_and_evaluate")
    audit_kwargs = events[2][2]
    assert events[2][1] == ("workflow.run_requested",)
    assert audit_kwargs["outcome"] == "success"
    assert audit_kwargs["target"] == {"workflow": "wf"}
    assert audit_kwargs["run_id"] == "order-check-1"
    assert audit_kwargs["tenant_id"] == "tenant-a"
    assert audit_kwargs["metadata"] == {
        "adapter": "native",
        "evaluation_enabled": False,
        "tenant_source": "default",
        "dataset_source": None,
        "model_pack": None,
        "model_pack_source": "default",
    }
    entry = workflows.run_registry.get("order-check-1")
    if entry is not None:
        await entry.task
    assert len(submitted) == 1
    assert submitted[0]["args"][0] == "wf"
    assert submitted[0]["args"][1] == "order-check-1"
    assert submitted[0]["args"][2] == {"x": 1}


async def test_run_id_already_bound_is_409(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events: list[Any] = []
    _patch_happy_path(monkeypatch, tmp_path, events)
    websocket.manager.bind_run_tenant("taken-run-1", "tenant-b")
    background_tasks = BackgroundTasks()

    with pytest.raises(HTTPException) as exc_info:
        await workflows.run_workflow(
            WorkflowRunRequest(
                workflow="wf", input_data={}, adapter="native", run_id="taken-run-1"
            ),
            background_tasks,
            _request(),
            TENANT,
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "Run id already in use: taken-run-1"
    assert background_tasks.tasks == []
    assert events == []


async def test_unexpected_error_becomes_500(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_happy_path(monkeypatch, tmp_path, [])

    def _boom(_name: str) -> object:
        raise RuntimeError("loader exploded")

    monkeypatch.setattr(workflows, "load_workflow_config", _boom)

    with pytest.raises(HTTPException) as exc_info:
        await workflows.run_workflow(
            WorkflowRunRequest(workflow="wf", input_data={}, adapter="native"),
            BackgroundTasks(),
            _request(),
            TENANT,
        )

    assert exc_info.value.status_code == 500
    assert exc_info.value.detail == "loader exploded"


async def test_no_provider_error_passes_through(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_happy_path(monkeypatch, tmp_path, [])

    def _no_provider(_name: str) -> object:
        raise NoProviderConfiguredError()

    monkeypatch.setattr(workflows, "load_workflow_config", _no_provider)

    with pytest.raises(NoProviderConfiguredError):
        await workflows.run_workflow(
            WorkflowRunRequest(workflow="wf", input_data={}, adapter="native"),
            BackgroundTasks(),
            _request(),
            TENANT,
        )
