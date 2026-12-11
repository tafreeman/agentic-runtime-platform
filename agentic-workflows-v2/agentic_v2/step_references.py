"""Check step inputs that read another step's output.

A step input written as a pure reference, such as
``${steps.parse_code.outputs.ast}``, resolves to ``None`` at run time when the
value is absent, and the consuming step then runs on missing data.

Two cases are told apart, because only one of them is certain:

* **Unknown step.** The reference names a step the workflow does not have. It
  can never resolve, so both engines' YAML loaders refuse the workflow and the
  linter reports an error (:func:`find_unknown_step_references`).
* **Undeclared output.** The producer exists and declares ``outputs``, but not
  the key being read. This is usually a typo or a stale name, as in the old
  ``code_review`` workflow, but it can resolve: the native engine exposes every
  key an agent returns, not only the mapped ones (the built-in parser returns
  both ``parsed_ast`` and ``code_metrics``), a model may return extra keys, and
  model steps always carry ``raw_response``. So the linter reports a warning
  and the loaders log one, and the workflow still loads
  (:func:`find_undeclared_output_references`).

References that are never reported: ``coalesce(...)`` fallbacks, producers
that declare no outputs, contract aliases, ``raw_response``, and deeper paths
under a declared key.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

# ${steps.<step>.outputs.<key>} with an optional deeper path, and nothing else.
# coalesce(...) and other expressions contain "(" or spaces and never match.
_PURE_STEP_OUTPUT_REF = re.compile(
    r"^\$\{\s*steps\.(?P<step>[A-Za-z_][\w-]*)\.outputs\.(?P<key>[A-Za-z_][\w-]*)"
    r"(?:[.\[][^}(\s]*)?\s*\}$"
)


def parse_step_output_reference(expr: Any) -> tuple[str, str] | None:
    """Return ``(step, key)`` for a pure ``${steps.X.outputs.K...}`` reference.

    Returns ``None`` for anything else: literals, ``${inputs...}``,
    ``coalesce()`` calls, templates and non-string values.
    """
    if not isinstance(expr, str):
        return None
    match = _PURE_STEP_OUTPUT_REF.match(expr.strip())
    if match is None:
        return None
    return match.group("step"), match.group("key")


def _declared_outputs(step: Mapping[str, Any]) -> set[str]:
    """Return a raw step's declared output keys plus their contract aliases."""
    declared: set[str] = set()
    outputs = step.get("outputs")
    if isinstance(outputs, Mapping):
        declared.update(str(key) for key in outputs)
    contracts = step.get("output_contracts")
    if isinstance(contracts, Mapping):
        for contract in contracts.values():
            aliases = contract.get("aliases") if isinstance(contract, Mapping) else None
            if isinstance(aliases, list):
                declared.update(str(alias) for alias in aliases)
    return declared


#: Output keys the runtime adds to model-backed steps whether or not the YAML
#: declares them. The LangGraph adapter always sets ``raw_response`` to the
#: model's text, and the authoring guide shows reading it downstream.
RUNTIME_OUTPUT_KEYS = frozenset({"raw_response"})


def _iter_step_output_references(
    raw_steps: Iterable[Any],
) -> Iterator[tuple[str, str, str, str, Mapping[str, Any] | None]]:
    """Yield ``(location, expr, producer, key, producer_step)`` per pure ref."""
    steps = {
        str(step["name"]): step
        for step in raw_steps
        if isinstance(step, Mapping) and step.get("name")
    }
    for consumer_name, consumer in steps.items():
        inputs = consumer.get("inputs")
        if not isinstance(inputs, Mapping):
            continue
        for input_name, expr in inputs.items():
            ref = parse_step_output_reference(expr)
            if ref is None:
                continue
            producer_name, key = ref
            yield (
                f"steps.{consumer_name}.inputs.{input_name}",
                expr.strip(),
                producer_name,
                key,
                steps.get(producer_name),
            )


def find_unknown_step_references(raw_steps: Iterable[Any]) -> list[str]:
    """Return one message per step input that reads a step that doesn't exist.

    Args:
        raw_steps: The workflow's ``steps`` list as parsed from YAML.

    Returns:
        Human-readable problems, empty when every pure step-output reference
        names a step in the workflow.
    """
    return [
        f"{location}: {expr} references unknown step '{producer}'"
        for location, expr, producer, _key, step in _iter_step_output_references(
            raw_steps
        )
        if step is None
    ]


def find_undeclared_output_references(raw_steps: Iterable[Any]) -> list[str]:
    """Return one message per step input that reads an output not declared.

    Only producers that declare ``outputs`` are checked, and keys the runtime
    always provides (:data:`RUNTIME_OUTPUT_KEYS`) are never reported. A
    reported reference may still resolve at run time; see the module notes.

    Args:
        raw_steps: The workflow's ``steps`` list as parsed from YAML.

    Returns:
        Human-readable warnings, empty when every reference names a declared
        output.
    """
    problems: list[str] = []
    for location, expr, producer, key, step in _iter_step_output_references(raw_steps):
        if step is None or key in RUNTIME_OUTPUT_KEYS:
            continue
        declared = _declared_outputs(step)
        if declared and key not in declared:
            problems.append(
                f"{location}: {expr} reads output '{key}', but step "
                f"'{producer}' declares only {sorted(declared)}; it resolves to "
                "null unless the agent returns that key"
            )
    return problems
