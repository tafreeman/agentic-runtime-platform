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
    monkeypatch.setattr(
        workflows,
        "delete_workflow_document",
        lambda name: lc_config.delete_workflow_document(
            name,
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


def test_post_workflows_accepts_yaml_text_and_rejects_invalid_yaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_definitions_dir(monkeypatch, tmp_path)
    client = TestClient(make_configured_app())

    valid_yaml = (
        "name: imported_pipeline\n"
        "description: Imported from YAML\n"
        "steps:\n"
        "  - name: plan\n"
        "    agent: tier2_planner\n"
        "  - name: review\n"
        "    agent: tier2_reviewer\n"
    )
    ok_res = client.post(
        "/api/workflows",
        json={"name": "imported_pipeline", "yaml_text": valid_yaml},
    )
    assert ok_res.status_code == 201
    assert ok_res.json()["name"] == "imported_pipeline"
    assert ok_res.json()["step_count"] == 2
    assert (tmp_path / "imported_pipeline.yaml").exists()

    # Invalid YAML syntax returns actionable 422 (not 500).
    bad_syntax_res = client.post(
        "/api/workflows",
        json={"name": "broken_yaml", "yaml_text": "name: broken\nsteps: [unclosed"},
    )
    assert bad_syntax_res.status_code == 422

    # Missing steps returns 422.
    no_steps_res = client.post(
        "/api/workflows",
        json={"name": "no_steps_yaml", "yaml_text": "name: no_steps_yaml\n"},
    )
    assert no_steps_res.status_code == 422


def test_post_workflows_clears_yaml_description_on_empty_string_and_preserves_on_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_definitions_dir(monkeypatch, tmp_path)
    client = TestClient(make_configured_app())

    yaml_with_desc = (
        "name: base_flow\n"
        "description: Embedded YAML description\n"
        "steps:\n"
        "  - name: step1\n"
        "    agent: tier0_process\n"
    )

    # Empty string clears the embedded YAML description.
    cleared_res = client.post(
        "/api/workflows",
        json={
            "name": "cleared_desc_flow",
            "description": "",
            "yaml_text": yaml_with_desc,
        },
    )
    assert cleared_res.status_code == 201
    cleared_payload = cleared_res.json()
    assert "description" not in cleared_payload["document"]
    assert "Embedded YAML description" not in cleared_payload["yaml_text"]

    # Whitespace-only string also clears the embedded YAML description.
    whitespace_res = client.post(
        "/api/workflows",
        json={
            "name": "whitespace_desc_flow",
            "description": "   ",
            "yaml_text": yaml_with_desc,
        },
    )
    assert whitespace_res.status_code == 201
    assert "description" not in whitespace_res.json()["document"]

    # Omitting description (None) preserves the embedded YAML description.
    preserved_res = client.post(
        "/api/workflows",
        json={
            "name": "preserved_desc_flow",
            "yaml_text": yaml_with_desc,
        },
    )
    assert preserved_res.status_code == 201
    preserved_payload = preserved_res.json()
    assert preserved_payload["document"]["description"] == "Embedded YAML description"


def test_export_workflow_returns_raw_yaml_and_enforces_path_safety(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_definitions_dir(monkeypatch, tmp_path)
    raw_yaml = (
        "name: export_demo\n"
        "description: Exportable workflow\n"
        "steps:\n"
        "  - name: step1\n"
        "    agent: tier0_process\n"
    )
    (tmp_path / "export_demo.yaml").write_text(raw_yaml, encoding="utf-8")

    client = TestClient(make_configured_app())
    res = client.get("/api/workflows/export_demo/export")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("application/x-yaml")
    assert (
        res.headers["content-disposition"] == 'attachment; filename="export_demo.yaml"'
    )
    assert res.text == raw_yaml

    missing = client.get("/api/workflows/does_not_exist/export")
    assert missing.status_code == 404

    unsafe = client.get("/api/workflows/bad$name/export")
    assert unsafe.status_code == 422


def test_duplicate_workflow_creates_copy_and_rejects_conflicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_definitions_dir(monkeypatch, tmp_path)
    (tmp_path / "source_flow.yaml").write_text(
        yaml.safe_dump(
            {
                "name": "source_flow",
                "description": "Original workflow",
                "steps": [{"name": "step1", "agent": "tier0_process"}],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    invalidated: list[str] = []
    monkeypatch.setattr(
        workflows, "invalidate_compiled_workflow", lambda name: invalidated.append(name)
    )

    client = TestClient(make_configured_app())
    res = client.post(
        "/api/workflows/source_flow/duplicate",
        json={"name": "source_flow_copy"},
    )
    assert res.status_code == 201
    payload = res.json()
    assert payload["name"] == "source_flow_copy"
    assert payload["step_count"] == 1
    assert (tmp_path / "source_flow_copy.yaml").exists()
    assert "source_flow_copy" in invalidated

    # Duplicate conflict returns 409 rather than overwriting.
    conflict = client.post(
        "/api/workflows/source_flow/duplicate",
        json={"name": "source_flow_copy"},
    )
    assert conflict.status_code == 409

    # Missing source returns 404.
    missing = client.post(
        "/api/workflows/missing_source/duplicate",
        json={"name": "new_copy"},
    )
    assert missing.status_code == 404

    # Unsafe target name returns 422.
    unsafe = client.post(
        "/api/workflows/source_flow/duplicate",
        json={"name": "../escape"},
    )
    assert unsafe.status_code == 422


def test_delete_workflow_removes_file_clears_caches_audits_and_preserves_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _patch_definitions_dir(monkeypatch, tmp_path)
    (tmp_path / "scratch_flow.yaml").write_text(
        yaml.safe_dump(
            {
                "name": "scratch_flow",
                "steps": [{"name": "step1", "agent": "tier0_process"}],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    # Create a simulated run log alongside to verify deletion never touches run logs.
    run_log = tmp_path / "runs" / "scratch_flow-run1.json"
    run_log.parent.mkdir(parents=True, exist_ok=True)
    run_log.write_text('{"workflow_name": "scratch_flow"}', encoding="utf-8")

    invalidated: list[str] = []
    audit_events: list[tuple[str, dict[str, Any]]] = []

    async def _fake_audit(
        _req: Any,
        event_type: str,
        *,
        outcome: str = "success",
        target: dict[str, Any] | None = None,
        **_kwargs: Any,
    ) -> None:
        audit_events.append((event_type, {"outcome": outcome, "target": target}))

    monkeypatch.setattr(
        workflows, "invalidate_compiled_workflow", lambda name: invalidated.append(name)
    )
    monkeypatch.setattr(workflows, "audit_request_event", _fake_audit)

    client = TestClient(make_configured_app())
    res = client.delete("/api/workflows/scratch_flow")
    assert res.status_code == 200
    assert res.json() == {"name": "scratch_flow", "deleted": True}
    assert not (tmp_path / "scratch_flow.yaml").exists()
    assert run_log.exists()
    assert "scratch_flow" in invalidated
    assert audit_events == [
        (
            "workflow.deleted",
            {"outcome": "success", "target": {"workflow": "scratch_flow"}},
        )
    ]

    # Deleting again returns 404.
    assert client.delete("/api/workflows/scratch_flow").status_code == 404

    # Unsafe name returns 422.
    assert client.delete("/api/workflows/bad$name").status_code == 422
