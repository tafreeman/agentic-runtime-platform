"""Regression tests for prompts directory containment (CWE-22).

Covers:
- ``agentic_v2.engine.prompt_assembly.load_agent_system_prompt``
- ``agentic_v2.langchain.agents._load_system_prompt``
- ``agentic_v2.langchain.personas.resolve_persona_prompt``
- ``agentic_v2.langchain.config.validate_workflow_document``
- ``PUT /api/workflows/{name}`` and ``POST /api/workflows/validate``
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agentic_v2.engine import prompt_assembly
from agentic_v2.langchain import agents as lc_agents
from agentic_v2.langchain import config as lc_config
from agentic_v2.langchain import personas as lc_personas
from agentic_v2.server.routes import workflows as workflow_routes
from tests._server_test_helpers import make_configured_app

CANARY_TEXT = "CANARY_SECRET_OUTSIDE_PROMPTS_DIR"


def _make_prompts_and_canary(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Create isolated prompts dir plus outside .txt and .md canary files."""
    prompts_dir = tmp_path / "prompts"
    nested_dir = prompts_dir / "judges"
    nested_dir.mkdir(parents=True)
    (prompts_dir / "coder.md").write_text("Coder prompt", encoding="utf-8")
    (nested_dir / "plan_judge_verification.md").write_text(
        "Nested judge prompt", encoding="utf-8"
    )

    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    canary_txt = outside_dir / "canary.txt"
    canary_txt.write_text(CANARY_TEXT, encoding="utf-8")
    canary_md = outside_dir / "canary.md"
    canary_md.write_text(CANARY_TEXT, encoding="utf-8")

    return prompts_dir, canary_txt, canary_md


def _create_symlink_or_skip(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("Symlinks are not supported in this environment")


# ---------------------------------------------------------------------------
# Engine prompt_assembly.load_agent_system_prompt
# ---------------------------------------------------------------------------


class TestPromptAssemblyContainment:
    def test_rejects_relative_traversal_override(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts_dir, canary_txt, _ = _make_prompts_and_canary(tmp_path)
        monkeypatch.setattr(prompt_assembly, "_PROMPTS_DIR", prompts_dir)
        rel_to_txt = os.path.relpath(canary_txt, prompts_dir)

        with pytest.raises(ValueError):
            prompt_assembly.load_agent_system_prompt(
                "tier1_coder", prompt_file_override=rel_to_txt
            )

    def test_rejects_absolute_override(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts_dir, canary_txt, _ = _make_prompts_and_canary(tmp_path)
        monkeypatch.setattr(prompt_assembly, "_PROMPTS_DIR", prompts_dir)

        with pytest.raises(ValueError):
            prompt_assembly.load_agent_system_prompt(
                "tier1_coder", prompt_file_override=str(canary_txt)
            )
        # Even an absolute path inside _PROMPTS_DIR must be rejected
        with pytest.raises(ValueError):
            prompt_assembly.load_agent_system_prompt(
                "tier1_coder",
                prompt_file_override=str(prompts_dir / "coder.md"),
            )

    def test_rejects_symlink_escape_override(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts_dir, canary_txt, _ = _make_prompts_and_canary(tmp_path)
        link = prompts_dir / "escape.md"
        _create_symlink_or_skip(link, canary_txt)
        monkeypatch.setattr(prompt_assembly, "_PROMPTS_DIR", prompts_dir)

        with pytest.raises(ValueError):
            prompt_assembly.load_agent_system_prompt(
                "tier1_coder", prompt_file_override="escape.md"
            )

    @pytest.mark.parametrize("bad_override", ["", "   ", "\t", "coder\0.md", "."])
    def test_rejects_blank_null_or_dir_override(
        self,
        bad_override: str,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        prompts_dir, _, _ = _make_prompts_and_canary(tmp_path)
        monkeypatch.setattr(prompt_assembly, "_PROMPTS_DIR", prompts_dir)

        with pytest.raises(ValueError):
            prompt_assembly.load_agent_system_prompt(
                "tier1_coder", prompt_file_override=bad_override
            )

    def test_rejects_traversal_in_agent_role(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts_dir, _, canary_md = _make_prompts_and_canary(tmp_path)
        monkeypatch.setattr(prompt_assembly, "_PROMPTS_DIR", prompts_dir)
        monkeypatch.setattr(
            prompt_assembly,
            "default_registry",
            lambda: SimpleNamespace(get_or_none=lambda _name: None),
        )
        rel_to_md_stem = os.path.relpath(canary_md.with_suffix(""), prompts_dir)

        with pytest.raises(ValueError):
            prompt_assembly.load_agent_system_prompt(f"tier1_{rel_to_md_stem}")

    def test_rejects_symlink_escape_in_agent_role(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts_dir, _, canary_md = _make_prompts_and_canary(tmp_path)
        _create_symlink_or_skip(prompts_dir / "sneaky.md", canary_md)
        monkeypatch.setattr(prompt_assembly, "_PROMPTS_DIR", prompts_dir)
        monkeypatch.setattr(
            prompt_assembly,
            "default_registry",
            lambda: SimpleNamespace(get_or_none=lambda _name: None),
        )

        with pytest.raises(ValueError):
            prompt_assembly.load_agent_system_prompt("tier1_sneaky")

    def test_allows_nested_relative_override_and_missing_relative_fallback(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts_dir, _, _ = _make_prompts_and_canary(tmp_path)
        monkeypatch.setattr(prompt_assembly, "_PROMPTS_DIR", prompts_dir)
        monkeypatch.setattr(
            prompt_assembly,
            "default_registry",
            lambda: SimpleNamespace(get_or_none=lambda _name: None),
        )

        nested = prompt_assembly.load_agent_system_prompt(
            "tier1_coder",
            prompt_file_override="judges/plan_judge_verification.md",
        )
        assert nested == "Nested judge prompt"

        # Nonexistent valid relative path falls back to role lookup cleanly
        fallback = prompt_assembly.load_agent_system_prompt(
            "tier1_coder",
            prompt_file_override="judges/does_not_exist_yet.md",
        )
        assert fallback == "Coder prompt"


# ---------------------------------------------------------------------------
# LangChain agents._load_system_prompt
# ---------------------------------------------------------------------------


class TestLangChainAgentsPromptContainment:
    def test_rejects_relative_and_absolute_override(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts_dir, canary_txt, _ = _make_prompts_and_canary(tmp_path)
        monkeypatch.setattr(lc_agents, "_PROMPTS_DIR", prompts_dir)
        rel_to_txt = os.path.relpath(canary_txt, prompts_dir)

        with pytest.raises(ValueError):
            lc_agents._load_system_prompt(
                "tier1_coder", prompt_file_override=rel_to_txt
            )
        with pytest.raises(ValueError):
            lc_agents._load_system_prompt(
                "tier1_coder", prompt_file_override=str(canary_txt)
            )

    def test_rejects_symlink_escape_override(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts_dir, canary_txt, _ = _make_prompts_and_canary(tmp_path)
        _create_symlink_or_skip(prompts_dir / "escape.md", canary_txt)
        monkeypatch.setattr(lc_agents, "_PROMPTS_DIR", prompts_dir)

        with pytest.raises(ValueError):
            lc_agents._load_system_prompt(
                "tier1_coder", prompt_file_override="escape.md"
            )

    @pytest.mark.parametrize("bad_override", ["", "   ", "coder\0.md", "."])
    def test_rejects_blank_null_or_dir_override(
        self,
        bad_override: str,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        prompts_dir, _, _ = _make_prompts_and_canary(tmp_path)
        monkeypatch.setattr(lc_agents, "_PROMPTS_DIR", prompts_dir)

        with pytest.raises(ValueError):
            lc_agents._load_system_prompt(
                "tier1_coder", prompt_file_override=bad_override
            )

    def test_rejects_traversal_and_symlink_in_agent_role(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts_dir, _, canary_md = _make_prompts_and_canary(tmp_path)
        _create_symlink_or_skip(prompts_dir / "sneaky.md", canary_md)
        monkeypatch.setattr(lc_agents, "_PROMPTS_DIR", prompts_dir)
        rel_to_md_stem = os.path.relpath(canary_md.with_suffix(""), prompts_dir)

        with pytest.raises(ValueError):
            lc_agents._load_system_prompt(f"tier1_{rel_to_md_stem}")
        with pytest.raises(ValueError):
            lc_agents._load_system_prompt("tier1_sneaky")

    def test_allows_nested_relative_override(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts_dir, _, _ = _make_prompts_and_canary(tmp_path)
        monkeypatch.setattr(lc_agents, "_PROMPTS_DIR", prompts_dir)

        content = lc_agents._load_system_prompt(
            "tier1_coder",
            prompt_file_override="judges/plan_judge_verification.md",
        )
        assert content == "Nested judge prompt"


# ---------------------------------------------------------------------------
# LangChain personas.resolve_persona_prompt
# ---------------------------------------------------------------------------


class TestPersonaPromptContainment:
    def test_rejects_traversal_absolute_and_symlink_prompt_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts_dir, canary_txt, _ = _make_prompts_and_canary(tmp_path)
        _create_symlink_or_skip(prompts_dir / "escape.md", canary_txt)
        monkeypatch.setattr(lc_personas, "_PROMPTS_DIR", prompts_dir)
        rel_to_txt = os.path.relpath(canary_txt, prompts_dir)

        for bad_path in (rel_to_txt, str(canary_txt), "escape.md", "   ", "a\0b.md"):
            bad_persona = lc_personas.Persona(
                id="bad", name="Bad", prompt_file=bad_path
            )
            monkeypatch.setattr(
                lc_personas, "get_persona", lambda _pid, p=bad_persona: p
            )
            with pytest.raises(ValueError):
                lc_personas.resolve_persona_prompt("bad")

    def test_allows_nested_relative_persona_prompt_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts_dir, _, _ = _make_prompts_and_canary(tmp_path)
        monkeypatch.setattr(lc_personas, "_PROMPTS_DIR", prompts_dir)
        good_persona = lc_personas.Persona(
            id="judge",
            name="Judge",
            prompt_file="judges/plan_judge_verification.md",
        )
        monkeypatch.setattr(lc_personas, "get_persona", lambda _pid: good_persona)

        assert lc_personas.resolve_persona_prompt("judge") == "Nested judge prompt"


# ---------------------------------------------------------------------------
# Workflow validation & API endpoints (PUT /api/workflows/{name}, POST /validate)
# ---------------------------------------------------------------------------


class TestWorkflowValidationAndApiContainment:
    def _patch_editor_save_dir(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        defs_dir = tmp_path / "definitions"
        defs_dir.mkdir(exist_ok=True)
        monkeypatch.setattr(
            workflow_routes,
            "save_workflow_document",
            lambda name, document: lc_config.save_workflow_document(
                name, document, definitions_dir=defs_dir
            ),
        )

    def test_api_put_and_validate_reject_traversal_and_absolute_paths(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts_dir, canary_txt, canary_md = _make_prompts_and_canary(tmp_path)
        monkeypatch.setattr(lc_config, "_PROMPTS_DIR", prompts_dir)
        self._patch_editor_save_dir(monkeypatch, tmp_path)

        rel_to_txt = os.path.relpath(canary_txt, prompts_dir)
        rel_to_md_stem = os.path.relpath(canary_md.with_suffix(""), prompts_dir)

        client = TestClient(make_configured_app())

        # Case 1: relative traversal in prompt_file
        doc1 = {
            "name": "traversal_prompt_file",
            "steps": [
                {
                    "name": "step1",
                    "agent": "tier1_coder",
                    "prompt_file": rel_to_txt,
                }
            ],
        }
        resp1 = client.put(
            "/api/workflows/traversal_prompt_file", json={"document": doc1}
        )
        assert resp1.status_code == 422
        assert (
            client.post("/api/workflows/validate", json={"document": doc1}).status_code
            == 422
        )

        # Case 2: absolute path in prompt_file
        doc2 = {
            "name": "traversal_prompt_abs",
            "steps": [
                {
                    "name": "step1",
                    "agent": "tier1_coder",
                    "prompt_file": str(canary_txt),
                }
            ],
        }
        resp2 = client.put(
            "/api/workflows/traversal_prompt_abs", json={"document": doc2}
        )
        assert resp2.status_code == 422
        assert (
            client.post("/api/workflows/validate", json={"document": doc2}).status_code
            == 422
        )

        # Case 3: traversal in agent role suffix
        doc3 = {
            "name": "traversal_agent_role",
            "steps": [
                {
                    "name": "step1",
                    "agent": f"tier1_{rel_to_md_stem}",
                }
            ],
        }
        resp3 = client.put(
            "/api/workflows/traversal_agent_role", json={"document": doc3}
        )
        assert resp3.status_code == 422
        assert (
            client.post("/api/workflows/validate", json={"document": doc3}).status_code
            == 422
        )

    def test_api_put_rejects_symlink_escape_prompt_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts_dir, canary_txt, _ = _make_prompts_and_canary(tmp_path)
        _create_symlink_or_skip(prompts_dir / "escape.md", canary_txt)
        monkeypatch.setattr(lc_config, "_PROMPTS_DIR", prompts_dir)
        self._patch_editor_save_dir(monkeypatch, tmp_path)

        client = TestClient(make_configured_app())
        resp = client.put(
            "/api/workflows/symlink_escape",
            json={
                "document": {
                    "name": "symlink_escape",
                    "steps": [
                        {
                            "name": "step1",
                            "agent": "tier1_coder",
                            "prompt_file": "escape.md",
                        }
                    ],
                }
            },
        )
        assert resp.status_code == 422

    @pytest.mark.parametrize(
        "bad_prompt_file",
        ["", "   ", "coder\0.md", ".", "judges/../coder.md", 123],
    )
    def test_validate_rejects_invalid_prompt_file_values(
        self,
        bad_prompt_file: object,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        prompts_dir, _, _ = _make_prompts_and_canary(tmp_path)
        monkeypatch.setattr(lc_config, "_PROMPTS_DIR", prompts_dir)

        with pytest.raises(ValueError, match="prompt_file"):
            lc_config.validate_workflow_document(
                {
                    "name": "bad_pf",
                    "steps": [
                        {
                            "name": "step1",
                            "agent": "tier1_coder",
                            "prompt_file": bad_prompt_file,
                        }
                    ],
                },
                expected_name="bad_pf",
            )

    @pytest.mark.parametrize(
        "bad_agent",
        [
            "tier1_../secret",
            "tier1_sub/role",
            "tier1_sub\\role",
            "tier1_role\0",
            "   ",
            "-leading-dash",
            123,
        ],
    )
    def test_validate_rejects_invalid_agent_values(self, bad_agent: object) -> None:
        with pytest.raises(ValueError, match="agent"):
            lc_config.validate_workflow_document(
                {
                    "name": "bad_agent",
                    "steps": [{"name": "step1", "agent": bad_agent}],
                },
                expected_name="bad_agent",
            )

    def test_api_put_allows_legitimate_nested_and_future_prompt_files(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        prompts_dir, _, _ = _make_prompts_and_canary(tmp_path)
        monkeypatch.setattr(lc_config, "_PROMPTS_DIR", prompts_dir)
        self._patch_editor_save_dir(monkeypatch, tmp_path)

        client = TestClient(make_configured_app())
        resp = client.put(
            "/api/workflows/valid_nested",
            json={
                "document": {
                    "name": "valid_nested",
                    "steps": [
                        {
                            "name": "step1",
                            "agent": "tier2_reviewer",
                            "prompt_file": "judges/plan_judge_verification.md",
                        },
                        {
                            "name": "step2",
                            "agent": "",
                            "prompt_file": "app_review/future_prompt.md",
                        },
                    ],
                }
            },
        )
        assert resp.status_code == 200
