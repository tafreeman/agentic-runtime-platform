"""Workflow input/output contract shared by every execution engine.

Validates supplied inputs against a parsed workflow, seeds them into an
:class:`ExecutionContext`, and resolves declared outputs once a run finishes.
:class:`~agentic_v2.workflows.runner.WorkflowRunner` and the native adapter
both call these helpers; keeping them out of ``runner`` means an engine adapter
never has to import the high-level runner that dispatches to it.

:func:`validate_workflow_inputs` is the single input validator for both
engines: the native engine passes a
:class:`~agentic_v2.workflows.loader.WorkflowDefinition`, the LangGraph engine a
:class:`~agentic_v2.langchain.config.WorkflowConfig`. It is typed against the
structural :class:`WorkflowInputsSpec` protocol so it depends on neither class.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from ..contracts import WorkflowResult
from ..engine.context import ExecutionContext
from ..engine.expressions import ExpressionEvaluator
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


class WorkflowValidationError(ValueError):
    """Raised when workflow inputs fail validation."""

    def __init__(self, workflow: str, errors: list[str]):
        """Initialize with the workflow name and list of validation errors."""
        msg = f"Validation failed for workflow '{workflow}': " + "; ".join(errors)
        super().__init__(msg)
        self.workflow = workflow
        self.errors = errors


class WorkflowInputSpec(Protocol):
    """One declared workflow input, as either engine's loader parses it."""

    @property
    def required(self) -> bool:
        """Whether the input must be supplied (or defaulted)."""
        ...

    @property
    def enum(self) -> Sequence[Any] | None:
        """Allowed values, or ``None`` for any value."""
        ...

    @property
    def default(self) -> Any:
        """Value applied when the input is omitted; ``None`` for no default."""
        ...


class WorkflowInputsSpec(Protocol):
    """The part of a parsed workflow that input validation reads."""

    @property
    def name(self) -> str:
        """Workflow name, used in the validation error message."""
        ...

    @property
    def inputs(self) -> Mapping[str, WorkflowInputSpec]:
        """Declared inputs keyed by input name."""
        ...


def validate_workflow_inputs(
    definition: WorkflowInputsSpec,
    supplied: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate supplied values and apply defaults from a parsed workflow.

    Returns a new dict of the declared inputs: supplied values, plus defaults
    for omitted inputs. Undeclared keys in *supplied* are not copied.

    Raises:
        WorkflowValidationError: listing every violation (a required input
            missing, ``None`` or blank, or a value outside its ``enum``), so a
            caller can reject a run before it starts.
    """
    validated: dict[str, Any] = {}
    errors: list[str] = []

    for name, input_def in definition.inputs.items():
        if name in supplied:
            value = supplied[name]
            # A required input supplied as None or a blank string is missing.
            if input_def.required and (
                value is None or (isinstance(value, str) and not value.strip())
            ):
                errors.append(f"Required input '{name}' must not be empty")
                continue
            if input_def.enum and value not in input_def.enum:
                errors.append(
                    f"Input '{name}' must be one of {input_def.enum}, got '{value}'"
                )
            validated[name] = value
        elif input_def.default is not None:
            validated[name] = input_def.default
        elif input_def.required:
            errors.append(f"Missing required input '{name}'")

    if errors:
        raise WorkflowValidationError(definition.name, errors)

    return validated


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
