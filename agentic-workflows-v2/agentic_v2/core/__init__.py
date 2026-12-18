"""Core module — engine-agnostic protocols, contracts, and context.

This module provides the foundational abstractions that all execution
engines, adapters, agents, and tools build upon.  Import from here
rather than from ``engine/`` or ``contracts/`` for engine-agnostic code.

Exports:
- **Protocols**: :class:`ExecutionEngine`, :class:`SupportsStreaming`,
  :class:`SupportsCheckpointing`, :class:`AgentProtocol`,
  :class:`ToolProtocol`, :class:`MemoryStore`, :class:`MemoryStoreProtocol`.
- **Memory**: :class:`MemoryStoreProtocol`, :class:`InMemoryStore`.
- **Contracts**: Re-exports from ``contracts/`` — :class:`StepResult`,
  :class:`WorkflowResult`, :class:`StepStatus`, :class:`TaskInput`,
  :class:`TaskOutput`.
- **Errors**: Core exception hierarchy.
- **Tenant**: :class:`TenantContext` and request-header helpers.

``core`` sits below ``engine``: ``engine`` imports from ``core``, never the
reverse at module scope. Import ``ExecutionContext``, ``ServiceContainer`` and
``DAG`` from ``agentic_v2.engine`` (or its ``context`` / ``dag`` submodules).
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

__all__ = [
    # Protocols
    "ExecutionEngine",
    "SupportsStreaming",
    "SupportsCheckpointing",
    "AgentProtocol",
    "ToolProtocol",
    "MemoryStore",
    # Memory
    "MemoryStoreProtocol",
    "InMemoryStore",
    # Contracts
    "StepResult",
    "StepStatus",
    "WorkflowResult",
    "TaskInput",
    "TaskOutput",
    # Errors
    "AgenticError",
    "WorkflowError",
    "StepError",
    "SchemaValidationError",
    "AdapterError",
    "AdapterNotFoundError",
    "ToolError",
    "MemoryStoreError",
    "ConfigurationError",
    # Tenant
    "DEFAULT_TENANT_ID",
    "TENANT_HEADER",
    "TenantContext",
    "get_tenant_context",
]

# Public name -> defining submodule. Each name is imported on first access
# (PEP 562 module ``__getattr__``), so importing one leaf module of this package
# does not load every submodule this package re-exports.
_LAZY_EXPORTS: dict[str, str] = {
    "StepResult": "..contracts",
    "StepStatus": "..contracts",
    "TaskInput": "..contracts",
    "TaskOutput": "..contracts",
    "WorkflowResult": "..contracts",
    "AdapterError": ".errors",
    "AdapterNotFoundError": ".errors",
    "AgenticError": ".errors",
    "ConfigurationError": ".errors",
    "MemoryStoreError": ".errors",
    "SchemaValidationError": ".errors",
    "StepError": ".errors",
    "ToolError": ".errors",
    "WorkflowError": ".errors",
    "InMemoryStore": ".memory",
    "MemoryStoreProtocol": ".memory",
    "AgentProtocol": ".protocols",
    "ExecutionEngine": ".protocols",
    "MemoryStore": ".protocols",
    "SupportsCheckpointing": ".protocols",
    "SupportsStreaming": ".protocols",
    "ToolProtocol": ".protocols",
    "DEFAULT_TENANT_ID": ".tenant",
    "TENANT_HEADER": ".tenant",
    "TenantContext": ".tenant",
    "get_tenant_context": ".tenant",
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
    # Re-export contracts (canonical types used across all engines)
    from ..contracts import (
        StepResult,
        StepStatus,
        TaskInput,
        TaskOutput,
        WorkflowResult,
    )
    from .errors import (
        AdapterError,
        AdapterNotFoundError,
        AgenticError,
        ConfigurationError,
        MemoryStoreError,
        SchemaValidationError,
        StepError,
        ToolError,
        WorkflowError,
    )
    from .memory import InMemoryStore, MemoryStoreProtocol
    from .protocols import (
        AgentProtocol,
        ExecutionEngine,
        MemoryStore,
        SupportsCheckpointing,
        SupportsStreaming,
        ToolProtocol,
    )
    from .tenant import (
        DEFAULT_TENANT_ID,
        TENANT_HEADER,
        TenantContext,
        get_tenant_context,
    )
