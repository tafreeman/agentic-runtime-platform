"""Reject step inputs that read an output the producing step never declares.

A step input written as a pure reference, such as
``${steps.parse_code.outputs.ast}``, resolves to ``None`` at run time when the
key is absent, and the consuming step then runs on missing data. When the key
is not even among the producing step's declared ``outputs`` (or the aliases of
its ``output_contracts``), the reference can never resolve: it is a typo or a
stale name, and the workflow should not load.

Both engines' YAML loaders call :func:`find_dangling_step_references` and
refuse the workflow when it reports anything. Together with the run-time check
that a deterministic (tier-0) step returns every output it declares, this
closes the path by which ``code_review`` handed null parser output to its
downstream steps.

What stays allowed, because it is legitimate at run time:

* ``coalesce(...)`` fallbacks over alternative keys;
* references to a producer that declares no outputs at all;
* a deeper path under a declared key (``outputs.report.score``), since a model
  may omit nested fields;
* a declared key that a model step fails to return. That still resolves to
  ``None`` with a warning; failing it would also fail every run whose model
  reply could not be parsed, including the ``AGENTIC_NO_LLM=1`` offline mode.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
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


def find_dangling_step_references(raw_steps: Iterable[Any]) -> list[str]:
    """Return one message per step input that reads an undeclared output.

    Args:
        raw_steps: The workflow's ``steps`` list as parsed from YAML.

    Returns:
        Human-readable problems, empty when every pure step-output reference
        in a step's ``inputs`` names a known step and one of its declared
        outputs.
    """
    steps = {
        str(step["name"]): step
        for step in raw_steps
        if isinstance(step, Mapping) and step.get("name")
    }
    problems: list[str] = []
    for consumer_name, consumer in steps.items():
        inputs = consumer.get("inputs")
        if not isinstance(inputs, Mapping):
            continue
        for input_name, expr in inputs.items():
            ref = parse_step_output_reference(expr)
            if ref is None:
                continue
            producer_name, key = ref
            location = f"steps.{consumer_name}.inputs.{input_name}"
            producer = steps.get(producer_name)
            if producer is None:
                problems.append(
                    f"{location}: {expr.strip()} references unknown step "
                    f"'{producer_name}'"
                )
                continue
            declared = _declared_outputs(producer)
            if declared and key not in declared and key not in RUNTIME_OUTPUT_KEYS:
                problems.append(
                    f"{location}: {expr.strip()} reads output '{key}', but step "
                    f"'{producer_name}' declares only {sorted(declared)}"
                )
    return problems
