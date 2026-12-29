"""Shared server-side file path containment validation for workflow inputs."""

from __future__ import annotations

import re
from collections.abc import Mapping
from enum import Enum, auto
from typing import Any

from fastapi import HTTPException

from ..engine.code_parsing import file_path_in
from ..settings import get_settings
from ..utils.path_safety import is_within_base

# Names the parser looks up itself, whatever its step declares.
PARSER_INPUT_NAMES: frozenset[str] = frozenset({"file_path", "code_file"})
_INPUT_REFERENCE_RE = re.compile(r"\binputs\.(\w+)")


class _Unset(Enum):
    """Sentinel distinguishing an omitted ``base_dir`` from an explicit ``None``."""

    VALUE = auto()


def reject_files_outside_base(
    workflow_def: Any | None,
    inputs: Mapping[str, Any],
    *,
    base_dir: str | _Unset | None = _Unset.VALUE,
) -> None:
    """Refuse an input that names a file the file tools could not read.

    A ``tier0_parser`` step hands the whole file to the model and the run
    record, so an API caller is held to ``AGENTIC_FILE_BASE_DIR`` like every
    file tool. Inline code and files the server wrote itself are unaffected.
    The disk is not consulted, so the answer never says whether a file exists.

    When *workflow_def* is ``None``, ``PARSER_INPUT_NAMES`` (``file_path`` and
    ``code_file``) are still checked fail-closed.
    """
    if workflow_def is None:
        names: frozenset[str] = PARSER_INPUT_NAMES
    else:
        parsers = [step for step in workflow_def.steps if step.agent == "tier0_parser"]
        if not parsers:
            return
        names = PARSER_INPUT_NAMES.union(
            *(_INPUT_REFERENCE_RE.findall(str(step.inputs)) for step in parsers)
        )

    resolved_base: str | None = (
        get_settings().agentic_file_base_dir
        if isinstance(base_dir, _Unset)
        else base_dir
    )
    for name in sorted(names & inputs.keys()):
        value = inputs[name]
        path = file_path_in(str(value)) if value else None
        if path is None:
            continue
        if resolved_base:
            try:
                if is_within_base(path, resolved_base):
                    continue
            except ValueError:
                pass
        raise HTTPException(
            status_code=422,
            detail=(
                f"Input '{name}' names a file outside AGENTIC_FILE_BASE_DIR. Set it "
                "to the folder that holds the file, or send the code itself."
            ),
        )
