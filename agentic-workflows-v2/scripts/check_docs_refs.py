#!/usr/bin/env python3
"""Validate current-facing markdown paths and retired runtime references."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

PATH_TOKEN = re.compile(
    r"`([A-Za-z0-9_./-]+\.(?:md|py|yaml|yml|json|toml|sh|ps1|ts|tsx))`"
)
KNOWN_FUTURE_PATHS = {
    "engine/strategy.py",
    "engine/iterative.py",
}
# Paths the docs name on purpose that are not, and should not be, in the
# repository: files created at run time or by the reader, files in another
# package, examples of a naming pattern, and files a doc says do not exist.
# Each entry needs a reason; add one only after checking the doc's claim.
NON_REPO_PATHS: dict[str, str] = {
    ".agentic_ui_settings.json": "written at run time by the UI settings store",
    ".claude/settings.json": "local Claude Code settings, not committed",
    ".claude/scope_guard.py": "local Claude Code hook, not committed",
    ".impeccable/hook.cache.json": "local tool state, not committed",
    ".mcp.json": "the reader creates it to list their MCP servers",
    "PascalCase.tsx": "example of the component file naming pattern",
    "agentic_v2/workflows/execution_service.py": "proposed in a tech-debt plan",
    "cache_index.json": "written under ~/.cache by the prompts-eval cache",
    "default.md": "the doc says no default prompt ships",
    "deep_research.yaml": "the doc says this workflow was removed",
    "executionkit/evals.py": "lives in the external executionkit package",
    "filename.json": "the probe script's default output name",
    "genai_config.json": "ships with each downloaded ONNX model",
    "my-first-workflow.yaml": "the tutorial has the reader create it",
    "prompts/default.md": "the doc says no default prompt ships",
    "results.json": "the onboarding guide has the reader create it",
    "results_summary.json": "written by a benchmark run",
    "server/run_coordinator.py": "proposed in a tech-debt plan",
    "server/run_preparation.py": "proposed in a tech-debt plan",
    "tools/pyproject.toml": "the doc says this file does not exist",
}


def is_local_path(token: str) -> bool:
    if token.startswith(("http://", "https://")):
        return False
    if ":" in token:
        # Windows absolute paths in historical docs.
        return False
    if token.startswith("/"):
        # HTTP routes such as `/openapi.json`, not repository files.
        return False
    return True


TARGET_FILES = (
    "README.md",
    "CONTRIBUTING.md",
    "CODE_OF_CONDUCT.md",
    "SECURITY.md",
    "SUPPORT.md",
    "examples/README.md",
    "docs/README.md",
    "docs/ARCHITECTURE.md",
    "docs/WORKFLOWS.md",
    "docs/DEVELOPMENT.md",
    "docs/REPO_MAP.md",
    "docs/DOCS_BEST_PRACTICES.md",
    "docs/API_REFERENCE.md",
    "docs/MODEL_LAYER.md",
    "docs/reports/ACTIVE_VS_LEGACY_TOOLING_MAP.md",
)
WORKSPACE_TARGET_FILES = (
    "AI_EVIDENCE_STANDARD.md",
    "CONTRIBUTING.md",
    "docs/KNOWN_LIMITATIONS.md",
    "docs/ROADMAP.md",
)
# Every markdown file under these workspace-relative trees gets the path check.
DOCS_TREES = ("docs", "agentic-workflows-v2/docs")
# Trees skipped by the path check, with the reason. Prefixes are
# workspace-relative and end in "/".
EXCLUDED_DOCS_TREES: dict[str, str] = {
    # A dated repository inventory generated from scripts at one commit.
    "docs/inventory/": "generated point-in-time snapshot",
    # Accepted, superseded and draft ADRs record the repository as it was when
    # each decision was made; many name files that later ADRs removed.
    "docs/adr/": "historical decision records",
    "agentic-workflows-v2/docs/adr/": "historical decision records",
}
# Files inside an excluded tree that are current-facing and stay checked.
EXCLUDED_TREE_EXCEPTIONS = frozenset({"docs/adr/ADR-INDEX.md"})
# Directories never walked when indexing repository files without git.
_INDEX_SKIP_DIRS = frozenset(
    {".git", ".venv", "node_modules", "__pycache__", "dist", "site"}
)

RETIRED_RAG_SURFACE_PATTERNS = (
    re.compile(r"\bagentic\s+rag\b", re.IGNORECASE),
    re.compile(r"agentic_v2[\\/]rag(?:[\\/]|`|\b)", re.IGNORECASE),
    re.compile(r"docs[\\/]rag(?:[\\/]|\b)", re.IGNORECASE),
    re.compile(r"\bRAG CLI\b", re.IGNORECASE),
    re.compile(r"^\s*\|\s*`rag/?`\s*\|", re.IGNORECASE),
    re.compile(r"\bincluding\s+RAG\b", re.IGNORECASE),
    re.compile(r"\bserver,\s+RAG,\s+integrations\b", re.IGNORECASE),
    re.compile(r"\bcovers\b.*\bRAG\b", re.IGNORECASE),
)


def markdown_files(root: Path) -> list[Path]:
    """Return the curated current-facing files checked for retired surfaces."""
    workspace_root = root.parent
    package_files = [root / rel for rel in TARGET_FILES if (root / rel).exists()]
    workspace_files = [
        workspace_root / rel
        for rel in WORKSPACE_TARGET_FILES
        if (workspace_root / rel).exists()
    ]
    return package_files + workspace_files


def _is_excluded(rel: str) -> bool:
    if rel in EXCLUDED_TREE_EXCEPTIONS:
        return False
    return rel.startswith(tuple(EXCLUDED_DOCS_TREES))


def path_check_files(root: Path) -> list[Path]:
    """Return every markdown file whose local path references are checked.

    That is the curated package files plus every ``*.md`` under
    :data:`DOCS_TREES`, minus :data:`EXCLUDED_DOCS_TREES`.
    """
    workspace_root = root.parent
    files = {root / rel for rel in TARGET_FILES if (root / rel).exists()}
    for tree in DOCS_TREES:
        for md_file in (workspace_root / tree).rglob("*.md"):
            rel = md_file.relative_to(workspace_root).as_posix()
            if not _is_excluded(rel):
                files.add(md_file)
    return sorted(files)


def repo_file_index(workspace_root: Path) -> list[str]:
    """Return workspace-relative POSIX paths of the repository's files.

    Uses ``git ls-files`` so untracked local files cannot hide a stale
    reference; falls back to walking the tree outside a git checkout.
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(workspace_root), "ls-files"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        result = None
    if result is not None and result.stdout.strip():
        return result.stdout.splitlines()
    paths: list[str] = []
    for dirpath, dirnames, filenames in os.walk(workspace_root):
        dirnames[:] = [d for d in dirnames if d not in _INDEX_SKIP_DIRS]
        base = Path(dirpath).relative_to(workspace_root)
        paths.extend((base / name).as_posix() for name in filenames)
    return paths


def _resolves_in_index(token: str, index: list[str], names: set[str]) -> bool:
    """Resolve a contextual reference against the repository's files.

    Docs often name a file relative to the section they are in: a bare
    ``runs.py`` in a table of server routes, or ``routes/runs.py``. A bare
    name resolves if any file has that name; a partial path resolves if it
    is the tail of some file's path.
    """
    cleaned = token.removeprefix("./")
    if "/" not in cleaned:
        return cleaned in names
    return any(path == cleaned or path.endswith("/" + cleaned) for path in index)


def missing_references(
    root: Path, files: list[Path], index: list[str] | None = None
) -> list[tuple[Path, str]]:
    """Return ``(doc, token)`` pairs whose local path resolves nowhere."""
    workspace_root = root.parent
    if index is None:
        index = repo_file_index(workspace_root)
    names = {path.rsplit("/", 1)[-1] for path in index}
    missing: list[tuple[Path, str]] = []
    for md_file in files:
        text = md_file.read_text(encoding="utf-8")
        for token in PATH_TOKEN.findall(text):
            if not is_local_path(token):
                continue
            if token in KNOWN_FUTURE_PATHS or token in NON_REPO_PATHS:
                continue
            if any(
                candidate.exists()
                for candidate in candidate_paths(root, md_file, token)
            ):
                continue
            if _resolves_in_index(token, index, names):
                continue
            missing.append((md_file.relative_to(workspace_root), token))
    return missing


def retired_rag_references(text: str) -> list[tuple[int, str]]:
    """Return current-facing lines that advertise the removed ARP RAG surface."""
    matches: list[tuple[int, str]] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if any(pattern.search(line) for pattern in RETIRED_RAG_SURFACE_PATTERNS):
            matches.append((line_number, line.strip()))
    return matches


def candidate_paths(root: Path, md_file: Path, token: str) -> list[Path]:
    workspace_root = root.parent
    # Resolve links as written in each markdown file first. This matches how
    # Markdown renderers resolve relative paths.
    file_relative = (md_file.parent / token).resolve()
    candidates = [
        file_relative,
        root / token,
        root / "agentic_v2" / token,
        root / "tests" / token,
        root / "scripts" / token,
        root / "docs" / token,
        workspace_root / token,
    ]
    return [candidate.resolve() for candidate in candidates]


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    workspace_root = root.parent
    missing = missing_references(root, path_check_files(root))
    retired: list[tuple[Path, int, str]] = []
    # Retired-surface wording is only checked in the curated current-facing
    # files: migration notes and history legitimately name removed surfaces.
    for md_file in markdown_files(root):
        text = md_file.read_text(encoding="utf-8")
        for line_number, line in retired_rag_references(text):
            retired.append((md_file.relative_to(workspace_root), line_number, line))

    if not missing and not retired:
        print("OK: no broken local paths or retired ARP RAG references found.")
        return 0

    if missing:
        print("Broken local path references:")
        for md_file, token in missing:
            print(f"  - {md_file}: `{token}`")
    if retired:
        print("Retired ARP RAG references in current-facing documentation:")
        for md_file, line_number, line in retired:
            print(f"  - {md_file}:{line_number}: {line}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
