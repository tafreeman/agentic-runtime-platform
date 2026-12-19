"""Compatibility shim: the LLM output parser moved to ``agentic_v2.llm_output_parsing``.

The parser has no engine dependencies, and ``artifact_contracts`` and
``artifact_overlay`` need it, so it now sits at the package root below
``engine``. Every name that callers imported from this path is re-exported
here, so ``engine.llm_output_parsing.name is llm_output_parsing.name``.
"""

from __future__ import annotations

from ..llm_output_parsing import (
    FILE_BLOCK_RE,
    _repair_json_object,
    extract_files_from_artifact,
    extract_json_candidates,
    normalize_expected_structure,
    parse_json_step_output,
    parse_llm_json_output,
    parse_sentinel_output,
    select_json_dict,
)

__all__ = [
    "FILE_BLOCK_RE",
    "_repair_json_object",
    "extract_files_from_artifact",
    "extract_json_candidates",
    "normalize_expected_structure",
    "parse_json_step_output",
    "parse_llm_json_output",
    "parse_sentinel_output",
    "select_json_dict",
]
