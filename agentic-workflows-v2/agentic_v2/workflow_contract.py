"""Workflow-level contract shared by both execution engines (ADR-064).

Both engines run the same YAML definitions. This module owns the parts of the
contract both read the same way: the declared ``inputs`` and ``outputs`` and
their parsing, and input validation. The native loader
(:mod:`agentic_v2.workflows.loader`) and LangGraph's loader
(:mod:`agentic_v2.langchain.config`) both build their models from it, so a
rule changes in one place for both engines.

It sits below both engines and must stay engine-free: it imports nothing from
``engine``, ``adapters``, ``langchain`` or ``workflows``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

__all__ = [
    "WorkflowInput",
    "WorkflowInputSpec",
    "WorkflowInputsSpec",
    "WorkflowOutput",
    "WorkflowValidationError",
    "parse_workflow_inputs",
    "parse_workflow_outputs",
    "validate_workflow_inputs",
]


@dataclass
class WorkflowInput:
    """Input parameter definition for a workflow."""

    name: str
    type: str = "string"
    description: str = ""
    default: Any = None
    required: bool = True
    enum: list[str] | None = None


@dataclass
class WorkflowOutput:
    """Output definition for a workflow."""

    name: str
    from_expr: Any = ""
    optional: bool = False


def parse_workflow_inputs(raw_inputs: Mapping[str, Any]) -> dict[str, WorkflowInput]:
    """Parse a workflow's ``inputs`` block into :class:`WorkflowInput` objects.

    A mapping declares the input's fields. Any other value is shorthand for an
    optional input with that value as its default.
    """
    inputs: dict[str, WorkflowInput] = {}
    for input_name, input_def in raw_inputs.items():
        if isinstance(input_def, dict):
            inputs[input_name] = WorkflowInput(
                name=input_name,
                type=input_def.get("type", "string"),
                description=input_def.get("description", ""),
                default=input_def.get("default"),
                required=input_def.get("required", True),
                enum=input_def.get("enum"),
            )
        else:
            inputs[input_name] = WorkflowInput(
                name=input_name, default=input_def, required=False
            )
    return inputs


def parse_workflow_outputs(
    raw_outputs: Mapping[str, Any],
) -> dict[str, WorkflowOutput]:
    """Parse a workflow's ``outputs`` block into :class:`WorkflowOutput` objects.

    A mapping declares ``from`` and ``optional``. Any other value is the
    ``from`` expression of a required output.
    """
    outputs: dict[str, WorkflowOutput] = {}
    for output_name, output_def in raw_outputs.items():
        if isinstance(output_def, dict):
            outputs[output_name] = WorkflowOutput(
                name=output_name,
                from_expr=output_def.get("from", ""),
                optional=output_def.get("optional", False),
            )
        else:
            outputs[output_name] = WorkflowOutput(
                name=output_name, from_expr=output_def
            )
    return outputs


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
