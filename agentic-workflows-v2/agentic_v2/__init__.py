"""Agentic Workflows V2 - Tier-based multi-model orchestration."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

__version__ = "0.1.0"


__all__ = [
    "__version__",
    # Tools (Phase 0)
    "BaseTool",
    "ToolResult",
    "ToolSchema",
    "ToolRegistry",
    "get_registry",
    # Messages (Phase 1)
    "MessageType",
    "StepStatus",
    "AgentMessage",
    "StepResult",
    "WorkflowResult",
    # Schemas (Phase 1)
    "Severity",
    "IssueCategory",
    "TestType",
    "TaskInput",
    "TaskOutput",
    "CodeGenerationInput",
    "CodeGenerationOutput",
    "CodeIssue",
    "CodeReviewInput",
    "CodeReviewOutput",
    "TestCase",
    "TestGenerationInput",
    "TestGenerationOutput",
    # Model Stats (Phase 1)
    "CircuitState",
    "ModelStats",
    # Router (Phase 1)
    "ModelTier",
    "FallbackChain",
    "ModelRouter",
    "SmartModelRouter",
    "get_router",
    "get_smart_router",
    # Client (Phase 1)
    "LLMClientWrapper",
    "TokenBudget",
    "get_client",
    # Context (Phase 2)
    "EventType",
    "ServiceContainer",
    "ExecutionContext",
    "get_context",
    "reset_context",
    # Steps (Phase 2)
    "RetryStrategy",
    "RetryConfig",
    "StepDefinition",
    "StepExecutor",
    "step",
    "run_step",
    # Pipeline (Phase 2)
    "PipelineStatus",
    "ParallelGroup",
    "ConditionalBranch",
    "Pipeline",
    "PipelineBuilder",
    "PipelineExecutor",
    "run_pipeline",
    # DAG (Phase 4)
    "DAG",
    "DAGExecutor",
    "MissingDependencyError",
    "CycleDetectedError",
    "ExpressionEvaluator",
    "StepState",
    "StepStateManager",
    # Executor (Phase 2)
    "ExecutorEvent",
    "ExecutionConfig",
    "ExecutionHistory",
    "WorkflowExecutor",
    "get_executor",
    "reset_executor",
    "execute",
    "run",
    # Agent Base (Phase 3)
    "AgentConfig",
    "AgentEvent",
    "AgentState",
    "BaseAgent",
    "ConversationMemory",
    "ConversationMessage",
    "agent_to_step",
    # Capabilities (Phase 3)
    "Capability",
    "CapabilityMixin",
    "CapabilitySet",
    "CapabilityType",
    "CodeGenerationMixin",
    "CodeReviewMixin",
    "OrchestrationMixin",
    "TestGenerationMixin",
    "get_agent_capabilities",
    "requires_capabilities",
    # Agents (Phase 3)
    "CoderAgent",
    "ReviewerAgent",
    "OrchestratorAgent",
    "OrchestratorInput",
    "OrchestratorOutput",
    "SubTask",
]

# Public name -> defining submodule. Each name is imported on first access
# (PEP 562 module ``__getattr__``), so importing one leaf module of this package
# does not load every submodule this package re-exports.
_LAZY_EXPORTS: dict[str, str] = {
    "AgentConfig": ".agents",
    "AgentEvent": ".agents",
    "AgentState": ".agents",
    "BaseAgent": ".agents",
    "Capability": ".agents",
    "CapabilityMixin": ".agents",
    "CapabilitySet": ".agents",
    "CapabilityType": ".agents",
    "CodeGenerationMixin": ".agents",
    "CoderAgent": ".agents",
    "CodeReviewMixin": ".agents",
    "ConversationMemory": ".agents",
    "ConversationMessage": ".agents",
    "OrchestrationMixin": ".agents",
    "OrchestratorAgent": ".agents",
    "OrchestratorInput": ".agents",
    "OrchestratorOutput": ".agents",
    "ReviewerAgent": ".agents",
    "SubTask": ".agents",
    "TestGenerationMixin": ".agents",
    "agent_to_step": ".agents",
    "get_agent_capabilities": ".agents",
    "requires_capabilities": ".agents",
    "AgentMessage": ".contracts",
    "CodeGenerationInput": ".contracts",
    "CodeGenerationOutput": ".contracts",
    "CodeIssue": ".contracts",
    "CodeReviewInput": ".contracts",
    "CodeReviewOutput": ".contracts",
    "IssueCategory": ".contracts",
    "MessageType": ".contracts",
    "Severity": ".contracts",
    "StepResult": ".contracts",
    "StepStatus": ".contracts",
    "TaskInput": ".contracts",
    "TaskOutput": ".contracts",
    "TestCase": ".contracts",
    "TestGenerationInput": ".contracts",
    "TestGenerationOutput": ".contracts",
    "TestType": ".contracts",
    "WorkflowResult": ".contracts",
    "DAG": ".engine",
    "ConditionalBranch": ".engine",
    "CycleDetectedError": ".engine",
    "DAGExecutor": ".engine",
    "EventType": ".engine",
    "ExecutionConfig": ".engine",
    "ExecutionContext": ".engine",
    "ExecutionHistory": ".engine",
    "ExecutorEvent": ".engine",
    "ExpressionEvaluator": ".engine",
    "MissingDependencyError": ".engine",
    "ParallelGroup": ".engine",
    "Pipeline": ".engine",
    "PipelineBuilder": ".engine",
    "PipelineExecutor": ".engine",
    "PipelineStatus": ".engine",
    "RetryConfig": ".engine",
    "RetryStrategy": ".engine",
    "ServiceContainer": ".engine",
    "StepDefinition": ".engine",
    "StepExecutor": ".engine",
    "StepState": ".engine",
    "StepStateManager": ".engine",
    "WorkflowExecutor": ".engine",
    "execute": ".engine",
    "get_context": ".engine",
    "get_executor": ".engine",
    "reset_context": ".engine",
    "reset_executor": ".engine",
    "run": ".engine",
    "run_pipeline": ".engine",
    "run_step": ".engine",
    "step": ".engine",
    "CircuitState": ".models",
    "FallbackChain": ".models",
    "LLMClientWrapper": ".models",
    "ModelRouter": ".models",
    "ModelStats": ".models",
    "ModelTier": ".models",
    "SmartModelRouter": ".models",
    "TokenBudget": ".models",
    "get_client": ".models",
    "get_router": ".models",
    "get_smart_router": ".models",
    "BaseTool": ".tools.base",
    "ToolResult": ".tools.base",
    "ToolSchema": ".tools.base",
    "ToolRegistry": ".tools.registry",
    "get_registry": ".tools.registry",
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
    # Phase 3: Agents
    from .agents import (
        AgentConfig,
        AgentEvent,
        AgentState,
        BaseAgent,
        Capability,
        CapabilityMixin,
        CapabilitySet,
        CapabilityType,
        CodeGenerationMixin,
        CoderAgent,
        CodeReviewMixin,
        ConversationMemory,
        ConversationMessage,
        OrchestrationMixin,
        OrchestratorAgent,
        OrchestratorInput,
        OrchestratorOutput,
        ReviewerAgent,
        SubTask,
        TestGenerationMixin,
        agent_to_step,
        get_agent_capabilities,
        requires_capabilities,
    )

    # Phase 1: Contracts
    from .contracts import (
        AgentMessage,
        CodeGenerationInput,
        CodeGenerationOutput,
        CodeIssue,
        CodeReviewInput,
        CodeReviewOutput,
        IssueCategory,
        MessageType,
        Severity,
        StepResult,
        StepStatus,
        TaskInput,
        TaskOutput,
        TestCase,
        TestGenerationInput,
        TestGenerationOutput,
        TestType,
        WorkflowResult,
    )

    # Phase 2: Engine
    from .engine import (
        DAG,
        ConditionalBranch,
        CycleDetectedError,
        DAGExecutor,
        EventType,
        ExecutionConfig,
        ExecutionContext,
        ExecutionHistory,
        ExecutorEvent,
        ExpressionEvaluator,
        MissingDependencyError,
        ParallelGroup,
        Pipeline,
        PipelineBuilder,
        PipelineExecutor,
        PipelineStatus,
        RetryConfig,
        RetryStrategy,
        ServiceContainer,
        StepDefinition,
        StepExecutor,
        StepState,
        StepStateManager,
        WorkflowExecutor,
        execute,
        get_context,
        get_executor,
        reset_context,
        reset_executor,
        run,
        run_pipeline,
        run_step,
        step,
    )

    # Phase 1: Models
    from .models import (
        CircuitState,
        FallbackChain,
        LLMClientWrapper,
        ModelRouter,
        ModelStats,
        ModelTier,
        SmartModelRouter,
        TokenBudget,
        get_client,
        get_router,
        get_smart_router,
    )

    # Phase 0: Tools
    from .tools.base import BaseTool, ToolResult, ToolSchema
    from .tools.registry import ToolRegistry, get_registry
