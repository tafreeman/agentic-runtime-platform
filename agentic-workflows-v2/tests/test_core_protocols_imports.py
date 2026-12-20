"""Regression guard ensuring ``core.protocols`` does not import ``engine``."""

from __future__ import annotations

import ast
from pathlib import Path

from agentic_v2.core.protocols import ExecutionContextLike
from agentic_v2.engine.context import ExecutionContext

_PROTOCOLS_PATH = (
    Path(__file__).resolve().parents[1] / "agentic_v2" / "core" / "protocols.py"
)


def test_core_protocols_has_no_engine_imports() -> None:
    """``agentic_v2/core/protocols.py`` must not import from ``engine``."""
    tree = ast.parse(_PROTOCOLS_PATH.read_text(encoding="utf-8"))
    engine_imports: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "agentic_v2.engine" or alias.name.startswith(
                    "agentic_v2.engine."
                ):
                    engine_imports.append(f"line {node.lineno}: import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if (
                module == "agentic_v2.engine"
                or module.startswith("agentic_v2.engine.")
                or (node.level >= 2 and module.split(".", 1)[0] == "engine")
            ):
                engine_imports.append(f"line {node.lineno}: from {module} import ...")

    assert not engine_imports, (
        "core/protocols.py must not import from engine "
        "(including under TYPE_CHECKING): " + ", ".join(engine_imports)
    )


def test_execution_context_satisfies_protocol() -> None:
    """Concrete ExecutionContext satisfies ExecutionContextLike at runtime."""
    assert isinstance(ExecutionContext(), ExecutionContextLike)
