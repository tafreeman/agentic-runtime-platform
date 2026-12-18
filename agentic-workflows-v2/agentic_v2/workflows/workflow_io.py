"""Workflow input/output contract shared by every execution engine.

Validates supplied inputs against a parsed workflow, seeds them into an
:class:`ExecutionContext`, and resolves declared outputs once a run finishes.
:class:`~agentic_v2.workflows.runner.WorkflowRunner` and the native adapter
both call these helpers; keeping them out of ``runner`` means an engine adapter
never has to import the high-level runner that dispatches to it.

:func:`validate_workflow_inputs` is the single input validator for both
engines. It lives in :mod:`agentic_v2.workflow_contract`, below both engines,
and is re-exported here with :class:`WorkflowValidationError` and the
structural protocols it is typed against.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from ..contracts import WorkflowResult
from ..engine.context import ExecutionContext
from ..engine.expressions import ExpressionEvaluator
from ..workflow_contract import WorkflowInputSpec as WorkflowInputSpec
from ..workflow_contract import WorkflowInputsSpec as WorkflowInputsSpec
from ..workflow_contract import WorkflowValidationError as WorkflowValidationError
from ..workflow_contract import validate_workflow_inputs as validate_workflow_inputs
from .loader import WorkflowDefinition

logger = logging.getLogger(__name__)

__all__ = [
    "WorkflowInputSpec",
    "WorkflowInputsSpec",
    "WorkflowValidationError",
    "resolve_workflow_outputs",
    "seed_workflow_inputs",
    "validate_workflow_inputs",
]


def seed_workflow_inputs(
    ctx: ExecutionContext,
    validated: Mapping[str, Any],
) -> None:
    """Seed validated values under the namespace used by shipped YAML files."""
    ctx.set_sync("inputs", dict(validated))


def _resolve_workflow_output_expr(
    evaluator: ExpressionEvaluator,
    from_expr: Any,
) -> Any:
    """Resolve a workflow output expression, including nested mappings/lists."""
    if isinstance(from_expr, str):
        expr = from_expr.strip()
        if expr.startswith("${") and expr.endswith("}"):
            expr = expr[2:-1].strip()
        return evaluator.resolve_variable(expr)

    if isinstance(from_expr, dict):
        return {
            key: _resolve_workflow_output_expr(evaluator, value)
            for key, value in from_expr.items()
        }

    if isinstance(from_expr, list):
        return [_resolve_workflow_output_expr(evaluator, item) for item in from_expr]

    return from_expr


def resolve_workflow_outputs(
    definition: WorkflowDefinition,
    ctx: ExecutionContext,
    result: WorkflowResult,
) -> dict[str, Any]:
    """Resolve a workflow's declared outputs from its completed native context."""
    outputs: dict[str, Any] = {}
    unresolved_required_outputs: list[str] = []
    step_results = {step.step_name: step for step in result.steps}
    evaluator = ExpressionEvaluator(ctx, step_results)

    for name, output_def in definition.outputs.items():
        from_expr = output_def.from_expr
        if from_expr in ("", None):
            continue

        try:
            value = _resolve_workflow_output_expr(evaluator, from_expr)
            outputs[name] = value
            if value is None and not output_def.optional:
                unresolved_required_outputs.append(name)
                logger.warning(
                    "Required output '%s' resolved to None from '%s'",
                    name,
                    from_expr,
                )
        except Exception:
            if not output_def.optional:
                unresolved_required_outputs.append(name)
                logger.warning(
                    "Failed to resolve required output '%s' from '%s'",
                    name,
                    from_expr,
                )
            outputs[name] = None

    if unresolved_required_outputs:
        result.metadata["unresolved_required_outputs"] = sorted(
            set(unresolved_required_outputs)
        )
    else:
        result.metadata.pop("unresolved_required_outputs", None)

    return outputs
