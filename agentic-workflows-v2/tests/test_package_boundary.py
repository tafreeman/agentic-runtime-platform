"""The runtime never imports the eval package.

The two workspace packages share only the root ``tools/`` package.
``agentic-v2-eval`` holds the mirror of this test, so the rule is checked whichever
package a change touches.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

_SOURCE = Path(__file__).resolve().parents[1] / "agentic_v2"
_FORBIDDEN = "agentic_v2_eval"


def _imported_names(source: str) -> Iterator[str]:
    """Yield every module *source* imports, including lazy and dynamic imports."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            yield node.module or ""
        elif isinstance(node, ast.Call):
            called = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if called in ("import_module", "__import__", "importorskip"):
                first = node.args[0] if node.args else None
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    yield first.value


def _is_forbidden(name: str) -> bool:
    return name == _FORBIDDEN or name.startswith(_FORBIDDEN + ".")


@pytest.mark.parametrize(
    "statement",
    [
        "import agentic_v2_eval",
        "from agentic_v2_eval.interfaces import Thing",
        "def f():\n    from agentic_v2_eval import thing",
        "importlib.import_module('agentic_v2_eval.thing')",
    ],
)
def test_detects_each_import_form(statement: str) -> None:
    assert any(map(_is_forbidden, _imported_names(statement)))


def test_similarly_named_modules_are_allowed() -> None:
    assert not _is_forbidden(_FORBIDDEN + "_other")


def test_runtime_does_not_import_the_eval_package() -> None:
    files = sorted(_SOURCE.rglob("*.py"))
    assert files, f"no source files under {_SOURCE}"

    offenders = [
        f"{path.relative_to(_SOURCE).as_posix()} imports {name}"
        for path in files
        for name in _imported_names(path.read_text(encoding="utf-8-sig"))
        if _is_forbidden(name)
    ]

    assert not offenders, "\n".join(offenders)
