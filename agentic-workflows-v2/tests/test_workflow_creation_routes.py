from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from agentic_v2.langchain import config as lc_config
from agentic_v2.server.routes import workflows
from tests._server_test_helpers import make_configured_app


def _patch_definitions_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        workflows,
        "lc_list_workflows",
        lambda: lc_config.list_workflows(definitions_dir=tmp_path),
    )
    monkeypatch.setattr(
        workflows,
        "get_workflow_path",
        lambda name, *, must_exist=True: lc_config.get_workflow_path(
            name,
            definitions_dir=tmp_path,
            must_exist=must_exist,
        ),
    )
    monkeypatch.setattr(
        workflows,
        "load_workflow_document",
        lambda name: lc_config.load_workflow_document(name, definitions_dir=tmp_path),
    )
    monkeypatch.setattr(
        workflows,
        "save_workflow_document",
        lambda name, document: lc_config.save_workflow_document(
            name,
            document,
            definitions_dir=tmp_path,
        ),
    )


def test_get_workflow_templates_returns_valid_curated_starters() -> None:
    client = TestClient(make_configured_app())
    response = client.get("/api/workflows/templates")

    assert response.status_code == 200
    payload = response.json()
    templates = payload["templates"]
    assert len(templates) >= 4

    categories = {tpl["category"] for tpl in templates}
    assert {"No-LLM", "Code", "Review", "Blank"}.issubset(categories)

    # At least one no-LLM deterministic starter and one minimal blank starter.
    assert any(
        tpl["category"] == "No-LLM" and tpl["requires_llm"] is False
        for tpl in templates
    )
    assert any(tpl["category"] == "Blank" for tpl in templates)

    for tpl in templates:
        assert tpl["id"]
        assert tpl["name"]
        assert tpl["description"]
        assert isinstance(tpl["step_count"], int) and tpl["step_count"] >= 1
        assert isinstance(tpl["requires_llm"], bool)
        doc = tpl["document"]
        assert isinstance(doc, dict)
        assert len(doc["steps"]) == tpl["step_count"]
        # Every template must pass validate_workflow_document.
        config = lc_config.validate_workflow_document(doc, expected_name=doc["name"])
        assert len(config.steps) == tpl["step_count"]


def test_post_workflows_creates_yaml_and_appears_in_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_definitions_dir(monkeypatch, tmp_path)
    client = TestClient(make_configured_app())

    templates = client.get("/api/workflows/templates").json()["templates"]
    deterministic = next(t for t in templates if t["id"] == "deterministic-starter")

    response = client.post(
        "/api/workflows",
        json={
            "name": "my_first_workflow",
            "description": "Custom deterministic pipeline",
            "document": deterministic["document"],
        },
    )

    assert response.status_code == 201
    created = response.json()
    assert created["name"] == "my_first_workflow"
    assert created["step_count"] == deterministic["step_count"]
    assert "Custom deterministic pipeline" in created["yaml_text"]
    assert (tmp_path / "my_first_workflow.yaml").exists()

    # Immediately visible in GET /api/workflows without server restart.
    listed = client.get("/api/workflows").json()["workflows"]
    assert "my_first_workflow" in listed

    # Persisted file parses cleanly via load_workflow_config.
    loaded = lc_config.load_workflow_config(
        "my_first_workflow", definitions_dir=tmp_path
    )
    assert loaded.name == "my_first_workflow"
    assert loaded.description == "Custom deterministic pipeline"
    assert len(loaded.steps) == 2


def test_post_workflows_rejects_duplicate_name_with_409(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_definitions_dir(monkeypatch, tmp_path)
    (tmp_path / "existing_flow.yaml").write_text(
        yaml.safe_dump(
            {
                "name": "existing_flow",
                "steps": [{"name": "step1", "agent": "tier0_process"}],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    client = TestClient(make_configured_app())
    response = client.post(
        "/api/workflows",
        json={
            "name": "existing_flow",
            "document": {
                "steps": [{"name": "step1", "agent": "tier0_process"}],
            },
        },
    )

    assert response.status_code == 409
    assert "already exists" in response.json()["detail"]


@pytest.mark.parametrize(
    "bad_name",
    ["../escape", "nested/path", "has spaces", "", "bad$name"],
)
def test_post_workflows_rejects_unsafe_or_invalid_names_with_422(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_name: str
) -> None:
    _patch_definitions_dir(monkeypatch, tmp_path)
    client = TestClient(make_configured_app())

    response = client.post(
        "/api/workflows",
        json={
            "name": bad_name,
            "document": {
                "steps": [{"name": "step1", "agent": "tier0_process"}],
            },
        },
    )

    assert response.status_code == 422


def test_post_workflows_rejects_invalid_document_with_422(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_definitions_dir(monkeypatch, tmp_path)
    client = TestClient(make_configured_app())

    response = client.post(
        "/api/workflows",
        json={
            "name": "invalid_steps_flow",
            "document": {
                "name": "invalid_steps_flow",
                "steps": [],
            },
        },
    )

    assert response.status_code == 422
    assert "steps" in response.json()["detail"].lower()


def test_post_workflows_returns_503_when_directory_is_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_definitions_dir(monkeypatch, tmp_path)

    def _raise_oserror(
        _name: str, _document: dict[str, Any]
    ) -> tuple[Path, dict[str, Any], Any, str]:
        raise PermissionError("Read-only file system")

    monkeypatch.setattr(workflows, "save_workflow_document", _raise_oserror)

    client = TestClient(make_configured_app())
    response = client.post(
        "/api/workflows",
        json={
            "name": "readonly_test",
            "document": {
                "steps": [{"name": "step1", "agent": "tier0_process"}],
            },
        },
    )

    assert response.status_code == 503
    assert "not writable" in response.json()["detail"]
