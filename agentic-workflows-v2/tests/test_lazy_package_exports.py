"""Lazy package re-exports (PEP 562): every public name resolves, nothing heavy loads.

``agentic_v2``, ``agentic_v2.core``, ``agentic_v2.engine`` and
``agentic_v2.workflows`` resolve their re-exports on first access, so importing
a leaf module such as ``agentic_v2.core.errors`` no longer loads every package
those ``__init__`` files used to import eagerly.
"""

from __future__ import annotations

import ast
import importlib
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

LAZY_PACKAGES = (
    "agentic_v2",
    "agentic_v2.core",
    "agentic_v2.engine",
    "agentic_v2.workflows",
)

_HEAVY_PREFIXES = ("fastapi", "langchain", "langgraph", "agentic_v2.server")


@pytest.mark.parametrize("package_name", LAZY_PACKAGES)
def test_every_name_in_all_resolves(package_name: str) -> None:
    package = importlib.import_module(package_name)
    for name in package.__all__:
        value = getattr(package, name)
        assert not isinstance(value, ModuleType), f"{package_name}.{name}"
        assert name in dir(package)


@pytest.mark.parametrize("package_name", LAZY_PACKAGES)
def test_type_checking_imports_match_the_lazy_map(package_name: str) -> None:
    """The ``TYPE_CHECKING`` block mypy and IDEs read lists the same names."""
    package = importlib.import_module(package_name)
    tree = ast.parse(Path(package.__file__).read_text(encoding="utf-8"))
    type_checking_names: dict[str, str] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.If)
            and isinstance(node.test, ast.Name)
            and node.test.id == "TYPE_CHECKING"
        ):
            for stmt in node.body:
                assert isinstance(stmt, ast.ImportFrom)
                for alias in stmt.names:
                    module = "." * stmt.level + (stmt.module or "")
                    type_checking_names[alias.asname or alias.name] = module
    assert type_checking_names == package._LAZY_EXPORTS
    bound = {"__version__"} & set(package.__all__)
    assert set(package.__all__) == set(package._LAZY_EXPORTS) | bound


def test_unknown_attribute_raises_attribute_error() -> None:
    import agentic_v2.engine as engine

    with pytest.raises(AttributeError, match="no attribute 'not_a_name'"):
        _ = engine.not_a_name


@pytest.mark.parametrize(
    "import_order",
    [
        "import agentic_v2.engine.step\nfrom agentic_v2.engine import step",
        "from agentic_v2.engine import step\nimport agentic_v2.engine.step",
        "import agentic_v2.engine.dag_executor\nfrom agentic_v2.engine import step",
    ],
)
def test_engine_step_is_the_decorator_in_any_import_order(import_order: str) -> None:
    """``step`` names a decorator and a submodule; the package keeps the decorator."""
    code = (
        f"{import_order}\n"
        "import sys, types\n"
        "import agentic_v2.engine as engine\n"
        "assert callable(step) and not isinstance(step, types.ModuleType)\n"
        "assert engine.step is step\n"
        "assert isinstance(sys.modules['agentic_v2.engine.step'], types.ModuleType)\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


@pytest.mark.parametrize(
    "module_name", ["agentic_v2.contracts", "agentic_v2.core.errors"]
)
def test_leaf_import_loads_no_server_or_langchain(module_name: str) -> None:
    code = (
        f"import sys, {module_name}\n"
        f"heavy = sorted(m for m in sys.modules if m.startswith({_HEAVY_PREFIXES!r}))\n"
        "print('\\n'.join(heavy))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], check=True, capture_output=True, text=True
    )
    assert result.stdout.split() == []
