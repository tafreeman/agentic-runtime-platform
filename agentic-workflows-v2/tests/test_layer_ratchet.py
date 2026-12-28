"""Ratchet on module-scope imports between the top-level units of ``agentic_v2``.

A unit is a top-level subpackage (``engine``) or module (``settings``) of
``agentic_v2``.  Only imports that run when a module is imported count: imports
under ``if TYPE_CHECKING:`` and imports inside functions are skipped.

The target layer order, lowest first, is::

    contracts -> core -> engine -> adapters / langchain -> workflows -> server / cli

A unit may import units at or below its own layer.  Units missing from
``_LAYER_ORDER`` make no claim about direction, but their edges are still
ratcheted.

* A new edge between units fails ``test_no_new_module_scope_edges``.
* An edge that runs against the layer order must also be listed, file by file,
  in ``_AGAINST_ORDER_IMPORTS`` with a one-line reason.
* When an edge disappears, the stale-entry tests fail and ask for the entry to
  be deleted, so the edge cannot return unnoticed.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path, PurePosixPath

_PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "agentic_v2"

_LAYER_ORDER: dict[str, int] = {
    "contracts": 0,
    "core": 1,
    "engine": 2,
    "adapters": 3,
    "langchain": 3,
    "workflows": 4,
    "server": 5,
    "cli": 5,
}

# Module-scope imports that point up the layer order, as
# (importing file relative to agentic_v2/, imported module) -> reason.
_AGAINST_ORDER_IMPORTS: dict[tuple[str, str], str] = {
    ("adapters/native/engine.py", "workflows.loader"): (
        "load_workflow() and the WorkflowDefinition checks need the native "
        "parser, which lives in workflows until ADR-064 moves it down"
    ),
    ("adapters/native/engine.py", "workflows.workflow_io"): (
        "validates, seeds and resolves declared workflow inputs and outputs; "
        "ADR-064 moves this contract below the engines"
    ),
}

# Every module-scope (importer, imported) edge between units.  Two-way pairs are
# commented: each is a package-level loop, not a file-level import cycle.
_ALLOWED_EDGES: frozenset[tuple[str, str]] = frozenset(
    {
        ("adapters", "contracts"),
        ("adapters", "core"),
        ("adapters", "engine"),
        ("adapters", "install_hints"),
        ("adapters", "langchain"),
        ("adapters", "workflows"),  # against order: see _AGAINST_ORDER_IMPORTS
        ("agents", "contracts"),
        ("agents", "core"),
        ("agents", "engine"),
        ("agents", "integrations"),
        ("agents", "models"),
        ("agents", "settings"),
        ("agents", "tools"),
        ("artifact_contracts", "llm_output_parsing"),
        ("artifact_contracts", "settings"),
        ("artifact_overlay", "artifact_contracts"),
        ("artifact_overlay", "llm_output_parsing"),
        ("cli", "adapters"),
        ("cli", "contracts"),
        ("cli", "core"),
        ("cli", "devex"),
        ("cli", "engine"),
        ("cli", "install_hints"),
        ("cli", "integrations"),
        ("cli", "langchain"),
        ("cli", "workflows"),
        ("core", "settings"),
        ("devex", "step_references"),
        ("engine", "artifact_contracts"),
        ("engine", "artifact_overlay"),
        ("engine", "contracts"),
        ("engine", "core"),
        ("engine", "integrations"),
        ("engine", "llm_output_parsing"),
        ("engine", "models"),
        ("engine", "prompts"),
        ("engine", "security"),
        # engine/executor.py uses the tool registry, and engine/tool_execution.py
        # re-exports the helpers from tools/tool_payloads.py.
        ("engine", "tools"),
        ("engine", "utils"),
        ("governance", "settings"),
        ("integrations", "core"),
        # MCP tools ask the approval gate before a server is used (ADR-066).
        ("integrations", "governance"),
        # Two-way: integrations/langchain.py wraps models.client and
        # models.router, and models/smart_router.py reports integrations.metrics.
        ("integrations", "models"),
        ("integrations", "security"),
        ("integrations", "settings"),
        ("integrations", "tools"),
        ("langchain", "artifact_contracts"),
        ("langchain", "artifact_overlay"),
        ("langchain", "contracts"),
        ("langchain", "engine"),
        ("langchain", "install_hints"),
        ("langchain", "integrations"),
        ("langchain", "llm_output_parsing"),
        ("langchain", "middleware"),
        ("langchain", "models"),
        ("langchain", "prompts"),
        ("langchain", "security"),
        ("langchain", "settings"),
        ("langchain", "step_references"),
        ("langchain", "tools"),
        ("langchain", "utils"),
        ("langchain", "workflow_contract"),
        ("middleware", "contracts"),
        ("models", "integrations"),  # two-way: see above
        ("scoring", "contracts"),
        ("scoring", "evaluation"),
        ("scoring", "models"),
        ("scoring", "prompts"),
        ("scoring", "workflows"),
        ("security", "settings"),
        ("server", "adapters"),
        ("server", "contracts"),
        ("server", "core"),
        ("server", "engine"),
        # Opt-in approval queue registers as ApprovalProvider and routes decisions (ADR-067).
        ("server", "governance"),
        ("server", "install_hints"),
        ("server", "integrations"),
        ("server", "langchain"),
        ("server", "logging_config"),
        # ApprovalQueue masks secrets in pending tool arguments via SecretDetector (ADR-067).
        ("server", "middleware"),
        ("server", "models"),
        ("server", "scoring"),
        ("server", "security"),
        ("server", "settings"),
        ("server", "ui_settings"),
        ("server", "utils"),
        ("server", "workflows"),
        ("tools", "governance"),
        ("tools", "security"),
        ("tools", "settings"),
        ("tools", "utils"),
        ("workflows", "artifact_contracts"),
        ("workflows", "contracts"),
        ("workflows", "core"),
        ("workflows", "engine"),
        ("workflows", "evaluation"),
        ("workflows", "integrations"),
        ("workflows", "step_references"),
        ("workflows", "workflow_contract"),
    }
)

_ROOT_UNIT = "__init__"


def _is_type_checking(test: ast.expr) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    return isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING"


def _module_scope_imports(
    tree: ast.Module,
) -> Iterator[ast.Import | ast.ImportFrom]:
    """Yield imports that run at import time, outside ``TYPE_CHECKING`` blocks."""
    stack: list[ast.AST] = list(tree.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if isinstance(node, ast.If) and _is_type_checking(node.test):
            stack.extend(node.orelse)
            continue
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node
            continue
        stack.extend(ast.iter_child_nodes(node))


def _strip_root(module: str) -> str | None:
    """Return *module* relative to ``agentic_v2``, or None if it is outside."""
    if module == "agentic_v2":
        return ""
    if module.startswith("agentic_v2."):
        return module.removeprefix("agentic_v2.")
    return None


def _imported_modules(
    rel_path: PurePosixPath, node: ast.Import | ast.ImportFrom
) -> list[str]:
    """Return the ``agentic_v2`` modules *node* imports, relative to the root."""
    if isinstance(node, ast.Import):
        found = (_strip_root(alias.name) for alias in node.names)
        return [name for name in found if name]
    if node.level:
        parts = list(rel_path.with_suffix("").parts)
        package = parts[:-1]
        if node.level - 1 > len(package):
            return []
        base = package[: len(package) - (node.level - 1)]
        module = ".".join([*base, node.module] if node.module else base)
    else:
        stripped = _strip_root(node.module or "")
        if stripped is None:
            return []
        module = stripped
    if module:
        return [module]
    # ``from agentic_v2 import engine`` names the units themselves.
    return [alias.name for alias in node.names]


def _unit_of_file(rel_path: PurePosixPath) -> str:
    if len(rel_path.parts) > 1:
        return rel_path.parts[0]
    return rel_path.stem


def _units(root: Path) -> set[str]:
    return {
        path.name if path.is_dir() else path.stem
        for path in root.iterdir()
        if (path.is_dir() and (path / "__init__.py").exists())
        or (path.suffix == ".py" and path.stem != "__init__")
    }


def _unit_of_module(module: str, units: set[str]) -> str:
    head = module.split(".", 1)[0]
    return head if head in units else _ROOT_UNIT


def _cross_unit_imports(root: Path) -> list[tuple[str, int, str, str, str]]:
    """Return (file, line, module, importer unit, imported unit) per import."""
    units = _units(root)
    found = []
    for path in sorted(root.rglob("*.py")):
        rel_path = PurePosixPath(path.relative_to(root).as_posix())
        source_unit = _unit_of_file(rel_path)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in _module_scope_imports(tree):
            for module in _imported_modules(rel_path, node):
                target_unit = _unit_of_module(module, units)
                if target_unit != source_unit:
                    found.append(
                        (str(rel_path), node.lineno, module, source_unit, target_unit)
                    )
    return found


def _is_against_order(source_unit: str, target_unit: str) -> bool:
    if source_unit not in _LAYER_ORDER or target_unit not in _LAYER_ORDER:
        return False
    return _LAYER_ORDER[source_unit] < _LAYER_ORDER[target_unit]


def _observed_edges() -> dict[tuple[str, str], list[str]]:
    edges: dict[tuple[str, str], list[str]] = {}
    for file, line, module, source, target in _cross_unit_imports(_PACKAGE_ROOT):
        edges.setdefault((source, target), []).append(f"{file}:{line} {module}")
    return edges


def _observed_against_order() -> dict[tuple[str, str], int]:
    return {
        (file, module): line
        for file, line, module, source, target in _cross_unit_imports(_PACKAGE_ROOT)
        if _is_against_order(source, target)
    }


def test_no_new_module_scope_edges() -> None:
    new = {
        edge: sites
        for edge, sites in sorted(_observed_edges().items())
        if edge not in _ALLOWED_EDGES
    }
    details = "\n".join(
        f"  {source} -> {target}: {', '.join(sites)}"
        for (source, target), sites in new.items()
    )
    assert not new, (
        "New module-scope import between agentic_v2 units:\n"
        f"{details}\n"
        "If the dependency is intended, add the edge to _ALLOWED_EDGES in "
        "tests/test_layer_ratchet.py; if it runs against _LAYER_ORDER, also add "
        "the import to _AGAINST_ORDER_IMPORTS with the reason."
    )


def test_no_stale_allowed_edges() -> None:
    stale = sorted(_ALLOWED_EDGES - _observed_edges().keys())
    assert not stale, (
        "These edges no longer exist. Delete them from _ALLOWED_EDGES in "
        "tests/test_layer_ratchet.py so they cannot come back unnoticed: "
        + ", ".join(f"{source} -> {target}" for source, target in stale)
    )


def test_against_order_imports_are_listed() -> None:
    new = {
        key: line
        for key, line in sorted(_observed_against_order().items())
        if key not in _AGAINST_ORDER_IMPORTS
    }
    assert not new, (
        "These module-scope imports run against _LAYER_ORDER:\n"
        + "\n".join(f"  {file}:{line} {module}" for (file, module), line in new.items())
        + "\nPoint the dependency down instead, or add the import to "
        "_AGAINST_ORDER_IMPORTS in tests/test_layer_ratchet.py with a one-line reason."
    )


def test_no_stale_against_order_imports() -> None:
    stale = sorted(_AGAINST_ORDER_IMPORTS.keys() - _observed_against_order().keys())
    assert not stale, (
        "These against-order imports no longer exist. Delete them from "
        "_AGAINST_ORDER_IMPORTS in tests/test_layer_ratchet.py: "
        + ", ".join(f"{file} -> {module}" for file, module in stale)
    )


def test_against_order_entries_are_explained() -> None:
    units = _units(_PACKAGE_ROOT)
    for (file, module), reason in _AGAINST_ORDER_IMPORTS.items():
        source = _unit_of_file(PurePosixPath(file))
        target = _unit_of_module(module, units)
        assert _is_against_order(source, target), f"{file} -> {module} is in order"
        assert (source, target) in _ALLOWED_EDGES
        assert reason.strip(), f"{file} -> {module} needs a reason"


def test_layer_order_names_real_units() -> None:
    assert set(_LAYER_ORDER) <= _units(_PACKAGE_ROOT)


# -- the collector itself -----------------------------------------------------


def _collect(source: str, rel_path: str = "core/example.py") -> list[str]:
    path = PurePosixPath(rel_path)
    return [
        module
        for node in _module_scope_imports(ast.parse(source))
        for module in _imported_modules(path, node)
    ]


def test_collector_skips_type_checking_blocks_but_not_their_else() -> None:
    source = (
        "import typing\n"
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    from ..engine import step\n"
        "else:\n"
        "    from ..models import client\n"
        "if typing.TYPE_CHECKING:\n"
        "    from ..server import app\n"
    )
    assert _collect(source) == ["models"]


def test_collector_skips_function_level_imports() -> None:
    source = (
        "def build():\n"
        "    from ..engine import step\n"
        "class Holder:\n"
        "    async def run(self):\n"
        "        from ..server import app\n"
    )
    assert _collect(source) == []


def test_collector_keeps_guarded_module_scope_imports() -> None:
    source = (
        "try:\n"
        "    from ..engine.context import ExecutionContext\n"
        "except ImportError:\n"
        "    ExecutionContext = None\n"
    )
    assert _collect(source) == ["engine.context"]


def test_collector_resolves_relative_and_absolute_imports() -> None:
    assert _collect("from . import tenant\n") == ["core"]
    assert _collect("from .errors import AgenticError\n") == ["core.errors"]
    assert _collect("from .. import engine, settings\n") == ["engine", "settings"]
    assert _collect("from ...workflows.loader import X\n", "adapters/native/a.py") == [
        "workflows.loader"
    ]
    assert _collect("import agentic_v2.engine.context\n") == ["engine.context"]
    assert _collect("from agentic_v2.contracts import StepResult\n") == ["contracts"]


def test_collector_ignores_imports_outside_the_package() -> None:
    source = (
        "import os\n"
        "import agentic_v2_eval.interfaces\n"
        "from agentic_v2_eval import Evaluator\n"
        "from .... import outside\n"
    )
    assert _collect(source) == []
