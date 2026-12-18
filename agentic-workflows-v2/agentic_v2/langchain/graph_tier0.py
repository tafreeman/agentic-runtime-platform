"""Deterministic tier-0 step implementations for the LangChain graph.

Split out of ``graph_wiring`` (re-exported there); behaviour unchanged.
"""

from __future__ import annotations

import ast as python_ast
import json
import logging
import os
from pathlib import Path
from typing import Any

from ..artifact_overlay import overlay_code_artifacts
from ..engine.consensus import coerce_min_agreement, majority_vote
from .state import WorkflowState

# Logger name kept identical to the pre-split module so existing log
# filters and ``caplog`` targets keep matching.
logger = logging.getLogger("agentic_v2.langchain.graph_wiring")


# ---------------------------------------------------------------------------
# Tier-0 deterministic step implementations
# ---------------------------------------------------------------------------


def _coerce_text_input(value: Any) -> str:
    """Normalize workflow text inputs for deterministic tier-0 handlers."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


def _tier0_process_text(state: WorkflowState) -> dict[str, Any]:
    """Deterministically echo the provided text for first-run smoke tests."""
    ctx = dict(state.get("context", {}))
    inputs = state.get("inputs", {})
    text = _coerce_text_input(ctx.get("text") or inputs.get("input_text"))

    result = {"result": text}
    return {
        "context": {**ctx, **result},
        "steps": {
            **state.get("steps", {}),
            "__current__": {"status": "success", "outputs": result},
        },
    }


def _tier0_count_text(state: WorkflowState) -> dict[str, Any]:
    """Count characters in the provided text without any LLM involvement."""
    ctx = dict(state.get("context", {}))
    inputs = state.get("inputs", {})
    text = _coerce_text_input(ctx.get("text") or inputs.get("input_text"))

    result = {"count": len(text)}
    return {
        "context": {**ctx, **result},
        "steps": {
            **state.get("steps", {}),
            "__current__": {"status": "success", "outputs": result},
        },
    }


def _tier0_consensus(state: WorkflowState) -> dict[str, Any]:
    """Majority-vote resolved samples with the native tier-0 semantics."""
    ctx = dict(state.get("context", {}))
    samples = ctx.get("samples")
    if not isinstance(samples, (list, tuple)):
        samples = [] if samples is None else [samples]

    mode = ctx.get("mode") or "majority"
    if mode != "majority":
        logger.warning("Unknown consensus mode '%s'; using majority vote.", mode)

    result = majority_vote(
        samples,
        min_agreement=coerce_min_agreement(ctx.get("min_agreement")),
    )
    output = {
        "winner": result.winner,
        "agreement": result.agreement,
        "votes": result.votes,
        "tied": result.tied,
        "meets_threshold": result.meets_threshold,
        "total_samples": result.total_samples,
    }
    return {
        "context": {**ctx, **output},
        "steps": {
            **state.get("steps", {}),
            "__current__": {"status": "success", "outputs": output},
        },
    }


def _tier0_overlay(state: WorkflowState) -> dict[str, Any]:
    """Overlay reworked code artifacts on the originals (native semantics)."""
    ctx = dict(state.get("context", {}))
    base = ctx.get("base")
    override = ctx.get("override")
    merged, overridden = overlay_code_artifacts(
        base if isinstance(base, dict) else {},
        override if isinstance(override, dict) else {},
    )
    output = {**merged, "overridden": overridden}
    return {
        "context": ctx,
        "steps": {
            **state.get("steps", {}),
            "__current__": {"status": "success", "outputs": output},
        },
    }


def _tier0_parse_code(state: WorkflowState) -> dict[str, Any]:
    """Deterministic code parsing (no LLM)."""
    ctx = dict(state.get("context", {}))
    file_path = ctx.get("file_path") or state.get("inputs", {}).get("code_file", "")

    result: dict[str, Any] = {
        "parsed_ast": "{}",
        "code_metrics": "{}",
    }

    if not file_path:
        return {
            "context": {**ctx, **result},
            "steps": {
                **state.get("steps", {}),
                "__current__": {"status": "success", "outputs": result},
            },
        }

    p = Path(file_path)
    # os.path.exists, not Path.exists: inline code longer than a file name
    # makes stat() raise ENAMETOOLONG, which only the former maps to False.
    if os.path.exists(file_path) and p.suffix == ".py":
        try:
            code = p.read_text(encoding="utf-8")
            tree = python_ast.parse(code)
            functions = [
                n.name
                for n in python_ast.walk(tree)
                if isinstance(n, python_ast.FunctionDef | python_ast.AsyncFunctionDef)
            ]
            classes = [
                n.name
                for n in python_ast.walk(tree)
                if isinstance(n, python_ast.ClassDef)
            ]
            result["parsed_ast"] = json.dumps(
                {"functions": functions, "classes": classes}
            )
            result["code_metrics"] = json.dumps(
                {"lines": len(code.splitlines()), "functions": len(functions)}
            )
        except Exception as e:
            result["parsed_ast"] = json.dumps({"error": str(e)})

    return {
        "context": {**ctx, **result},
        "steps": {
            **state.get("steps", {}),
            "__current__": {"status": "success", "outputs": result},
        },
    }


def _tier0_integrity(state: WorkflowState) -> dict[str, Any]:
    """Deterministic integrity audit (diff guard + trajectory audit, no LLM)."""
    from ..engine.integrity_step import run_integrity_audit

    ctx = dict(state.get("context", {}))
    inputs = dict(state.get("inputs", {}))

    def _pick(*keys: str, default: Any = None) -> Any:
        for key in keys:
            val = ctx.get(key)
            if val is not None:
                return val
            val = inputs.get(key)
            if val is not None:
                return val
        return default

    run_id = str(_pick("workflow_run_id", default="") or "")
    instance_id = str(_pick("instance_id", "sample_id", default=run_id or "unknown"))
    preflight = _pick("preflight_checks", default=())
    output = run_integrity_audit(
        run_id=run_id,
        instance_id=instance_id,
        patch=str(_pick("patch", default="") or ""),
        original_source=str(_pick("original_source", "source_code", default="") or ""),
        patched_source=str(_pick("patched_source", default="") or ""),
        code_file=str(_pick("code_file", "file_path", default="") or ""),
        tool_calls_path=_pick("tool_calls_path"),
        tool_calls=_pick("tool_calls"),
        repo=_pick("repo"),
        solution_shas=_pick("solution_shas"),
        protected_paths=_pick("protected_paths"),
        expected_outputs=_pick("expected_outputs"),
        graded_paths=_pick("graded_paths"),
        restored_paths=_pick("restored_paths"),
        confine_to=_pick("confine_to"),
        max_changed_lines=_pick("max_changed_lines"),
        preflight_checks=preflight if isinstance(preflight, (list, tuple)) else (),
    )
    return {
        "context": {**ctx, **output},
        "steps": {
            **state.get("steps", {}),
            "__current__": {"status": "success", "outputs": output},
        },
    }


_TIER0_REGISTRY: dict[str, Any] = {
    "tier0_parser": _tier0_parse_code,
    "tier0_process": _tier0_process_text,
    "tier0_counter": _tier0_count_text,
    "tier0_consensus": _tier0_consensus,
    "tier0_overlay": _tier0_overlay,
    "tier0_integrity": _tier0_integrity,
}
