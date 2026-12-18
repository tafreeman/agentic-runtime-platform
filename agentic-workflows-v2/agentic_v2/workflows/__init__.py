"""Workflow definitions and orchestration."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

__all__ = [
    "RunLogger",
    "WorkflowDefinition",
    "WorkflowInput",
    "WorkflowLoadError",
    "WorkflowLoader",
    "WorkflowOutput",
    "WorkflowRunner",
    "WorkflowValidationError",
    "get_dag",
    "load_workflow",
    "run_workflow",
]

# Public name -> defining submodule. Each name is imported on first access
# (PEP 562 module ``__getattr__``), so importing one leaf module of this package
# does not load every submodule this package re-exports.
_LAZY_EXPORTS: dict[str, str] = {
    "WorkflowDefinition": ".loader",
    "WorkflowInput": ".loader",
    "WorkflowLoader": ".loader",
    "WorkflowLoadError": ".loader",
    "WorkflowOutput": ".loader",
    "get_dag": ".loader",
    "load_workflow": ".loader",
    "RunLogger": ".run_logger",
    "WorkflowRunner": ".runner",
    "WorkflowValidationError": ".runner",
    "run_workflow": ".runner",
}


def __getattr__(name: str) -> Any:
    """Import a re-exported name from its submodule on first access."""
    module_name = _LAZY_EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(module_name, __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    """List the lazy re-exports alongside the names already bound."""
    return sorted(set(globals()) | set(_LAZY_EXPORTS))


if TYPE_CHECKING:
    from .loader import (
        WorkflowDefinition,
        WorkflowInput,
        WorkflowLoader,
        WorkflowLoadError,
        WorkflowOutput,
        get_dag,
        load_workflow,
    )
    from .run_logger import RunLogger
    from .runner import (
        WorkflowRunner,
        WorkflowValidationError,
        run_workflow,
    )
