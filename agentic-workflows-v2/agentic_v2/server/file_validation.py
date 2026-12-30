"""Shared server-side file path containment validation for workflow inputs."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from enum import Enum, auto
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from ..engine.code_parsing import file_path_in
from ..settings import get_settings
from ..utils.path_safety import is_within_base

# Names the parser looks up itself, whatever its step declares.
PARSER_INPUT_NAMES: frozenset[str] = frozenset({"file_path", "code_file"})
INTEGRITY_INPUT_NAMES: frozenset[str] = frozenset({"tool_calls_path"})
_INPUT_REFERENCE_RE = re.compile(r"\binputs\.(\w+)")
_STEP_OUTPUT_REFERENCE_RE = re.compile(r"\bsteps\.([\w-]+)\.outputs\.(\w+)")
_TEMPLATE_EXPR_RE = re.compile(r"\$\{\s*([^}]+?)\s*\}")


class _Unset(Enum):
    """Sentinel distinguishing an omitted ``base_dir`` from an explicit ``None``."""

    VALUE = auto()


def _is_path_allowed(path: str, allowed_dirs: tuple[str, ...]) -> bool:
    """Return True when *path* falls inside any directory in *allowed_dirs*."""
    for base in allowed_dirs:
        if not base:
            continue
        try:
            if is_within_base(path, base):
                return True
        except ValueError:
            continue
    return False


def _raise_outside_base(label: str) -> None:
    raise HTTPException(
        status_code=422,
        detail=(
            f"Input '{label}' names a file outside AGENTIC_FILE_BASE_DIR. Set it "
            "to the folder that holds the file, or send the code itself."
        ),
    )


def _check_candidate(
    label: str,
    value: Any,
    allowed_dirs: tuple[str, ...],
    *,
    treat_as_code_input: bool = True,
) -> None:
    """Validate a single candidate value against *allowed_dirs*."""
    if value is None:
        return
    raw = str(value)
    if not raw.strip():
        return
    if treat_as_code_input:
        path = file_path_in(raw)
        if path is None:
            return
    else:
        path = raw.strip()
    if _is_path_allowed(path, allowed_dirs):
        return
    _raise_outside_base(label)


def _resolve_template_value(
    raw: str,
    inputs: Mapping[str, Any],
    seeded_steps: Mapping[str, Mapping[str, Any]] | None,
) -> str | None:
    """Best-effort substitution of ``${inputs.*}`` and ``${steps.*.outputs.*}``."""
    unresolved = False

    def _replace(match: re.Match[str]) -> str:
        nonlocal unresolved
        expr = match.group(1).strip()
        if expr.startswith("inputs."):
            key = expr.removeprefix("inputs.")
            if key in inputs and inputs[key] is not None:
                return str(inputs[key])
            unresolved = True
            return match.group(0)
        step_match = _STEP_OUTPUT_REFERENCE_RE.fullmatch(expr)
        if step_match and seeded_steps is not None:
            s_name, out_key = step_match.group(1), step_match.group(2)
            entry = seeded_steps.get(s_name)
            outputs = entry.get("outputs") if isinstance(entry, Mapping) else None
            if (
                isinstance(outputs, Mapping)
                and out_key in outputs
                and outputs[out_key] is not None
            ):
                return str(outputs[out_key])
            unresolved = True
            return match.group(0)
        unresolved = True
        return match.group(0)

    resolved = _TEMPLATE_EXPR_RE.sub(_replace, raw)
    return None if unresolved else resolved


def _declared_input_defaults(workflow_def: Any) -> dict[str, Any]:
    """Extract non-None declared input defaults from *workflow_def*."""
    raw_inputs = getattr(workflow_def, "inputs", None)
    if not isinstance(raw_inputs, Mapping):
        return {}
    defaults: dict[str, Any] = {}
    for inp_name, inp_spec in raw_inputs.items():
        if isinstance(inp_spec, Mapping):
            default_val = inp_spec.get("default")
        else:
            default_val = getattr(inp_spec, "default", None)
        if default_val is not None:
            defaults[str(inp_name)] = default_val
    return defaults


def _validate_steps_for_agent(
    steps: list[Any],
    *,
    implicit_names: frozenset[str],
    inputs: Mapping[str, Any],
    seeded_steps: Mapping[str, Mapping[str, Any]] | None,
    allowed_dirs: tuple[str, ...],
    treat_as_code_input: bool,
) -> None:
    """Validate workflow inputs, literal step inputs, and seeded step outputs."""
    input_names = implicit_names.union(
        *(
            _INPUT_REFERENCE_RE.findall(str(getattr(step, "inputs", "")))
            for step in steps
        )
    )
    for name in sorted(input_names & inputs.keys()):
        _check_candidate(
            name,
            inputs[name],
            allowed_dirs,
            treat_as_code_input=treat_as_code_input,
        )

    for step in steps:
        step_inputs = getattr(step, "inputs", None)
        if not isinstance(step_inputs, Mapping):
            continue
        step_name = str(getattr(step, "name", "step"))
        for key, raw_value in step_inputs.items():
            if not isinstance(raw_value, str):
                continue
            if seeded_steps is not None:
                for ref_step, ref_key in _STEP_OUTPUT_REFERENCE_RE.findall(raw_value):
                    entry = seeded_steps.get(ref_step)
                    outputs = (
                        entry.get("outputs") if isinstance(entry, Mapping) else None
                    )
                    if isinstance(outputs, Mapping) and ref_key in outputs:
                        _check_candidate(
                            f"{ref_step}.{ref_key}",
                            outputs[ref_key],
                            allowed_dirs,
                            treat_as_code_input=treat_as_code_input,
                        )
            if key not in implicit_names:
                continue
            if "${" not in raw_value:
                _check_candidate(
                    f"{step_name}.{key}",
                    raw_value,
                    allowed_dirs,
                    treat_as_code_input=treat_as_code_input,
                )
            else:
                resolved = _resolve_template_value(raw_value, inputs, seeded_steps)
                if resolved is not None:
                    _check_candidate(
                        f"{step_name}.{key}",
                        resolved,
                        allowed_dirs,
                        treat_as_code_input=treat_as_code_input,
                    )

    if seeded_steps is not None:
        for s_name, entry in seeded_steps.items():
            outputs = entry.get("outputs") if isinstance(entry, Mapping) else None
            if not isinstance(outputs, Mapping):
                continue
            for name in sorted(implicit_names & outputs.keys()):
                _check_candidate(
                    f"{s_name}.{name}",
                    outputs[name],
                    allowed_dirs,
                    treat_as_code_input=treat_as_code_input,
                )


def reject_files_outside_base(
    workflow_def: Any | None,
    inputs: Mapping[str, Any],
    *,
    base_dir: str | _Unset | None = _Unset.VALUE,
    seeded_steps: Mapping[str, Mapping[str, Any]] | None = None,
    extra_allowed_dirs: Iterable[str | Path] = (),
    check_defaults: bool = True,
) -> None:
    """Refuse an input that names a file the file tools could not read.

    A ``tier0_parser`` step hands the whole file to the model and the run
    record, and ``tier0_integrity`` reads an explicit ``tool_calls_path``, so
    an API caller is held to ``AGENTIC_FILE_BASE_DIR`` like every file tool.
    Inline code and files the server wrote itself are unaffected. The disk is
    not consulted, so the answer never says whether a file exists.

    When *workflow_def* is ``None``, ``PARSER_INPUT_NAMES`` (``file_path`` and
    ``code_file``) are still checked fail-closed.
    """
    resolved_base: str | None = (
        get_settings().agentic_file_base_dir
        if isinstance(base_dir, _Unset)
        else base_dir
    )
    allowed_dirs = tuple(str(d) for d in (resolved_base, *extra_allowed_dirs) if d)

    if workflow_def is None:
        for name in sorted(PARSER_INPUT_NAMES & inputs.keys()):
            _check_candidate(name, inputs[name], allowed_dirs, treat_as_code_input=True)
        return

    steps = list(getattr(workflow_def, "steps", ()) or ())
    parsers = [step for step in steps if getattr(step, "agent", None) == "tier0_parser"]
    integrity_steps = [
        step for step in steps if getattr(step, "agent", None) == "tier0_integrity"
    ]
    if not parsers and not integrity_steps:
        return

    effective_inputs: Mapping[str, Any]
    if check_defaults:
        defaults = _declared_input_defaults(workflow_def)
        effective_inputs = {**defaults, **inputs} if defaults else inputs
    else:
        effective_inputs = inputs

    if parsers:
        _validate_steps_for_agent(
            parsers,
            implicit_names=PARSER_INPUT_NAMES,
            inputs=effective_inputs,
            seeded_steps=seeded_steps,
            allowed_dirs=allowed_dirs,
            treat_as_code_input=True,
        )

    if integrity_steps:
        _validate_steps_for_agent(
            integrity_steps,
            implicit_names=INTEGRITY_INPUT_NAMES,
            inputs=effective_inputs,
            seeded_steps=seeded_steps,
            allowed_dirs=allowed_dirs,
            treat_as_code_input=False,
        )
