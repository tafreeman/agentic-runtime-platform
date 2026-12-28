"""
Engine module - Workflow execution infrastructure.

Exports:
- Context: ExecutionContext, ServiceContainer
- Steps: StepDefinition, StepExecutor, step decorator
- Pipeline: Pipeline, PipelineBuilder, PipelineExecutor
- Executor: WorkflowExecutor, ExecutionConfig
- Utilities: execute, run, get_executor
"""

from __future__ import annotations

import importlib
import sys
from types import ModuleType
from typing import TYPE_CHECKING, Any

__all__ = [
    # Context
    "EventType",
    "ServiceContainer",
    "ExecutionContext",
    "get_context",
    "set_context",
    "reset_context",
    # Steps
    "RetryStrategy",
    "RetryConfig",
    "StepDefinition",
    "StepExecutor",
    "step",
    "run_step",
    # Pipeline
    "PipelineStatus",
    "ParallelGroup",
    "ConditionalBranch",
    "Pipeline",
    "PipelineBuilder",
    "PipelineExecutor",
    "run_pipeline",
    # Protocol (ADR-001)
    "ExecutionEngine",
    "SupportsStreaming",
    "SupportsCheckpointing",
    # DAG
    "DAG",
    "MissingDependencyError",
    "CycleDetectedError",
    "DAGExecutor",
    # Expressions
    "ExpressionEvaluator",
    # Consensus / voting
    "ConsensusResult",
    "canonical_key",
    "majority_vote",
    "self_consistency",
    # Step State
    "StepState",
    "StepStateManager",
    # Runtime
    "IsolatedTaskRuntime",
    "RuntimeExecutionResult",
    "RuntimeExecutionError",
    "SubprocessRuntime",
    "DockerRuntime",
    "create_runtime",
    # Executor
    "ExecutorEvent",
    "ExecutionConfig",
    "ExecutionHistory",
    "WorkflowExecutor",
    "get_executor",
    "reset_executor",
    "execute",
    "run",
]

# Public name -> defining submodule. Each name is imported on first access
# (PEP 562 module ``__getattr__``), so importing one leaf module of this package
# does not load every submodule this package re-exports.
_LAZY_EXPORTS: dict[str, str] = {
    "ConsensusResult": ".consensus",
    "canonical_key": ".consensus",
    "majority_vote": ".consensus",
    "self_consistency": ".consensus",
    "EventType": ".context",
    "ExecutionContext": ".context",
    "ServiceContainer": ".context",
    "get_context": ".context",
    "reset_context": ".context",
    "set_context": ".context",
    "DAG": ".dag",
    "CycleDetectedError": ".dag",
    "MissingDependencyError": ".dag",
    "DAGExecutor": ".dag_executor",
    "ExecutionConfig": ".executor",
    "ExecutionHistory": ".executor",
    "ExecutorEvent": ".executor",
    "WorkflowExecutor": ".executor",
    "execute": ".executor",
    "get_executor": ".executor",
    "reset_executor": ".executor",
    "run": ".executor",
    "ExpressionEvaluator": ".expressions",
    "ConditionalBranch": ".pipeline",
    "ParallelGroup": ".pipeline",
    "Pipeline": ".pipeline",
    "PipelineBuilder": ".pipeline",
    "PipelineExecutor": ".pipeline",
    "PipelineStatus": ".pipeline",
    "run_pipeline": ".pipeline",
    "ExecutionEngine": "..core.protocols",
    "SupportsCheckpointing": "..core.protocols",
    "SupportsStreaming": "..core.protocols",
    "DockerRuntime": ".runtime",
    "IsolatedTaskRuntime": ".runtime",
    "RuntimeExecutionError": ".runtime",
    "RuntimeExecutionResult": ".runtime",
    "SubprocessRuntime": ".runtime",
    "create_runtime": ".runtime",
    "RetryConfig": ".step",
    "RetryStrategy": ".step",
    "StepDefinition": ".step",
    "StepExecutor": ".step",
    "run_step": ".step",
    "step": ".step",
    "StepState": ".step_state",
    "StepStateManager": ".step_state",
}


class _EnginePackage(ModuleType):
    """Module type for this package that keeps ``step`` bound to the decorator.

    ``step`` names both the public decorator and the ``engine.step`` submodule.
    Importing a submodule makes the import system set the package attribute of
    the same name to the module. The eager ``__init__`` imported the submodule
    first and then re-bound ``step`` to the decorator. With lazy re-exports the
    submodule can be imported later by any code, so this class binds the
    decorator whenever the import system sets ``step`` to the module.
    ``agentic_v2.engine.step`` stays importable as a module.
    """

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "step" and isinstance(value, ModuleType):
            value = value.step
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _EnginePackage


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
    from ..core.protocols import (
        ExecutionEngine,
        SupportsCheckpointing,
        SupportsStreaming,
    )
    from .consensus import (
        ConsensusResult,
        canonical_key,
        majority_vote,
        self_consistency,
    )
    from .context import (
        EventType,
        ExecutionContext,
        ServiceContainer,
        get_context,
        reset_context,
        set_context,
    )
    from .dag import DAG, CycleDetectedError, MissingDependencyError
    from .dag_executor import DAGExecutor
    from .executor import (
        ExecutionConfig,
        ExecutionHistory,
        ExecutorEvent,
        WorkflowExecutor,
        execute,
        get_executor,
        reset_executor,
        run,
    )
    from .expressions import ExpressionEvaluator
    from .pipeline import (
        ConditionalBranch,
        ParallelGroup,
        Pipeline,
        PipelineBuilder,
        PipelineExecutor,
        PipelineStatus,
        run_pipeline,
    )
    from .runtime import (
        DockerRuntime,
        IsolatedTaskRuntime,
        RuntimeExecutionError,
        RuntimeExecutionResult,
        SubprocessRuntime,
        create_runtime,
    )
    from .step import (
        RetryConfig,
        RetryStrategy,
        StepDefinition,
        StepExecutor,
        run_step,
        step,
    )
    from .step_state import StepState, StepStateManager
