"""Tests for ``scripts/check_docs_refs.py``, the CI docs reference check."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = PACKAGE_ROOT.parent


@pytest.fixture(scope="module")
def checker() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_docs_refs_under_test", PACKAGE_ROOT / "scripts/check_docs_refs.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """A minimal workspace: root docs, package docs and some source files."""
    package = tmp_path / "agentic-workflows-v2"
    _write(package / "agentic_v2/server/routes/runs.py", "")
    _write(package / "agentic_v2/engine/dag.py", "")
    _write(package / "docs/README.md", "Package docs.\n")
    return tmp_path


def test_path_check_covers_every_markdown_file_under_both_docs_trees(checker):
    files = {
        path.relative_to(WORKSPACE_ROOT).as_posix()
        for path in checker.path_check_files(PACKAGE_ROOT)
    }
    # Deeper docs that the old fixed list never reached.
    assert "agentic-workflows-v2/docs/NODE_CONFIG_OVERLAY.md" in files
    assert "docs/getting-started/first-workflow.md" in files
    assert "docs/deployment-guide.md" in files
    assert any(f.startswith("agentic-workflows-v2/docs/tutorials/") for f in files)
    # The ADR index is current-facing, so it stays checked.
    assert "docs/adr/ADR-INDEX.md" in files


def test_path_check_skips_snapshot_and_decision_record_trees(checker):
    files = {
        path.relative_to(WORKSPACE_ROOT).as_posix()
        for path in checker.path_check_files(PACKAGE_ROOT)
    }
    assert not any(f.startswith("docs/inventory/") for f in files)
    assert "docs/adr/ADR-057-remove-rag-package.md" not in files
    assert not any(f.startswith("docs/adr/drafts/") for f in files)
    assert not any(f.startswith("agentic-workflows-v2/docs/adr/") for f in files)


def test_broken_reference_in_a_nested_doc_is_reported(checker, workspace):
    page = _write(
        workspace / "docs/operations/deep/page.md",
        "See `agentic_v2/server/routes/gone.py` for details.\n",
    )
    package = workspace / "agentic-workflows-v2"
    missing = checker.missing_references(package, [page])
    assert missing == [
        (Path("docs/operations/deep/page.md"), "agentic_v2/server/routes/gone.py")
    ]


def test_bare_file_name_resolves_anywhere_in_the_repo(checker, workspace):
    page = _write(workspace / "docs/server.md", "| `runs.py` | run routes |\n")
    package = workspace / "agentic-workflows-v2"
    assert checker.missing_references(package, [page]) == []


def test_partial_path_resolves_by_suffix(checker, workspace):
    page = _write(workspace / "docs/server.md", "Edit `routes/runs.py`.\n")
    package = workspace / "agentic-workflows-v2"
    assert checker.missing_references(package, [page]) == []


def test_bare_file_name_that_exists_nowhere_is_reported(checker, workspace):
    page = _write(workspace / "docs/server.md", "Edit `vanished_module.py`.\n")
    package = workspace / "agentic-workflows-v2"
    assert checker.missing_references(package, [page]) == [
        (Path("docs/server.md"), "vanished_module.py")
    ]


def test_url_route_tokens_are_not_file_references(checker, workspace):
    page = _write(workspace / "docs/server.md", "Fetch `/openapi.json`.\n")
    package = workspace / "agentic-workflows-v2"
    assert checker.missing_references(package, [page]) == []


def test_documented_non_repo_paths_are_accepted(checker, workspace):
    token = next(iter(checker.NON_REPO_PATHS))
    page = _write(workspace / "docs/server.md", f"Writes `{token}`.\n")
    package = workspace / "agentic-workflows-v2"
    assert checker.missing_references(package, [page]) == []


def test_every_non_repo_path_has_a_reason(checker):
    assert checker.NON_REPO_PATHS
    for token, reason in checker.NON_REPO_PATHS.items():
        assert token.strip() == token
        assert reason.strip(), token


def test_current_repository_docs_pass(checker, capsys):
    assert checker.main() == 0
    assert "OK:" in capsys.readouterr().out
