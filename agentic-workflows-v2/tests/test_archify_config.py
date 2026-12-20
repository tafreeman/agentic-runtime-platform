"""Keep ``.archify/analysis.config.json`` in step with the layer ratchet.

Archify reads that config to group the root modules of ``agentic_v2`` and to check
layer boundaries.  The layer order itself lives in ``test_layer_ratchet.py``.  These
tests fail when the config and the ratchet disagree about the layers or their
order, and when a layer glob or a group file in the config matches nothing, which
usually means a package was renamed or moved.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tests.test_layer_ratchet import _LAYER_ORDER

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CONFIG = _REPO_ROOT / ".archify" / "analysis.config.json"
_PACKAGE_PREFIX = "agentic-workflows-v2/agentic_v2/"
_SHARED_TOOLS = "shared-tools"


def _config() -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(_CONFIG.read_text(encoding="utf-8"))
    return loaded


def _rules_by_layer() -> dict[str, set[str]]:
    rules = _config()["boundaries"]["rules"]
    sources = [rule["from"] for rule in rules]
    assert len(sources) == len(set(sources)), f"duplicate rule sources: {sources}"
    return {rule["from"]: set(rule["disallow"]) for rule in rules}


def test_layers_match_the_ratchet() -> None:
    layers = _config()["boundaries"]["layers"]
    assert set(layers) == set(_LAYER_ORDER) | {_SHARED_TOOLS}
    for name in _LAYER_ORDER:
        assert layers[name] == [f"{_PACKAGE_PREFIX}{name}/**"]
    assert layers[_SHARED_TOOLS] == ["tools/**"]


def test_each_layer_disallows_exactly_the_higher_layers() -> None:
    rules = _rules_by_layer()
    for name, rank in _LAYER_ORDER.items():
        higher = {other for other, r in _LAYER_ORDER.items() if r > rank}
        if higher:
            assert rules[name] == higher, name
        else:
            assert name not in rules, name


def test_shared_tools_rule_disallows_every_layer() -> None:
    assert _rules_by_layer()[_SHARED_TOOLS] == set(_LAYER_ORDER)


def test_every_layer_glob_matches_python_files() -> None:
    for name, globs in _config()["boundaries"]["layers"].items():
        for pattern in globs:
            assert pattern.endswith("/**"), (name, pattern)
            folder = _REPO_ROOT / pattern.removesuffix("/**")
            assert any(folder.rglob("*.py")), (name, pattern)


def test_every_group_file_exists() -> None:
    for name, files in _config()["modules"]["groups"].items():
        for path in files:
            assert (_REPO_ROOT / path).is_file(), (name, path)


def test_every_root_module_is_grouped() -> None:
    grouped = {
        path for files in _config()["modules"]["groups"].values() for path in files
    }
    root = _REPO_ROOT / _PACKAGE_PREFIX
    on_disk = {f"{_PACKAGE_PREFIX}{p.name}" for p in root.glob("*.py")}
    assert on_disk == grouped
