#!/usr/bin/env python3
"""Deterministic, key-free scored-eval CI gate over a committed golden dataset.

Audit FIX #3. Reads a committed dataset manifest (e.g.
``datasets/default/golden_cases.json``), and for each case:

1. loads the referenced golden workflow-result JSON,
2. deterministically derives the rubric's criterion floats from stable
   structural fields (no LLM, no network, no wall-clock, no ids),
3. scores them with the real runtime ``CriterionScorer`` + ``load_rubric``,
4. asserts every rubric criterion was supplied (``missing_criteria == []`` is a
   hard fail even when the remaining criteria clear the threshold),
5. compares ``weighted_score`` to the per-case / global threshold.

Exits non-zero when any case scores below threshold, leaks a rubric criterion,
or cannot be loaded. Safe to run with ``AGENTIC_NO_LLM=1`` and zero credentials;
the scoring path never constructs a model.

Usage::

    AGENTIC_NO_LLM=1 python scripts/eval_gate.py \\
        --cases datasets/default/golden_cases.json --threshold 0.80

Exit codes:
    0  All cases passed at or above threshold (or ``--live`` was skipped for
       lack of provider credentials without ``--require-live`` -- see below).
    1  One or more cases failed, a dataset/golden load error occurred, or a
       ``--live --require-live`` run was skipped.

``--live`` mode
----------------
``--live`` replaces the mocked golden-file comparison with a REAL run of each
case's workflow through ``agentic_v2.workflows.run_workflow`` (the platform's
existing engine, itself backed by ``SmartModelRouter`` / the shared model
client). Each case runs 3x and the MEDIAN of the 3 ``weighted_score`` values is
used, to damp single-call variance from a live model -- a single unlucky or
lucky sample never flips the gate on its own. A run in which any step returned
the ``llm_unavailable`` placeholder (every model in its tier chain failed) fails
the case outright: the step still reports success, and the structural score
alone would pass it.

``--live`` degrades cleanly rather than crashing: if ``AGENTIC_NO_LLM`` is
truthy, or none of the canonical provider key env vars (``ANTHROPIC_API_KEY``,
``OPENAI_API_KEY``, ``GEMINI_API_KEY``, ``AZURE_OPENAI_API_KEY``,
``AZURE_FOUNDRY_API_KEY``, ``OLLAMA_API_KEY``) are CONFIGURED, the gate prints a
clear message and exits 0 (collected-but-skipped) without importing the workflow
engine or attempting a call. ``--require-live`` turns that skip into exit 1, so a
scheduled CI run that was meant to call a model cannot report a pass without
having called one; under GitHub Actions the skip is also written to the job
summary (``$GITHUB_STEP_SUMMARY``) either way. This is a presence
check, not a validity check (it does not authenticate the key), and it reads
through the platform's own secret resolver, which also honours a ``.env``
file -- a repo with a stale/expired key in ``.env`` will NOT be classified as
"no key" and --live will proceed to call the real provider(s), surfacing
their errors per-run rather than as a skip. Never run --live ad hoc against an
unknown environment's credentials; ARP-4's label/nightly CI gating (not this
presence check) is the actual guard against invoking it unintentionally. The
mocked path above is completely unaffected by ``--live``; it remains the
every-commit, key-free floor.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import math
import os
import statistics
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from agentic_v2.scoring.criterion_aggregation import (
    CriterionScorer,
    CriterionScoreSummary,
)
from agentic_v2.scoring.rubrics import load_rubric

_REPO_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT_CASES = _REPO_ROOT / "datasets" / "default" / "golden_cases.json"
_DEFAULT_THRESHOLD = 0.80

# Required code_metrics keys that the parse_code step must expose. Code Quality
# scores on key PRESENCE (schema), not value magnitude -- the golden's metrics
# are legitimately 0 for empty input code.
_REQUIRED_METRIC_KEYS = frozenset(
    {"chars", "lines", "function_count", "class_count", "import_count"}
)

# Default expected step names for the code_review workflow, overridable per case
# via expected_criteria.expected_step_names.
_DEFAULT_EXPECTED_STEPS = (
    "parse_code",
    "style_check",
    "complexity_analysis",
    "review_code",
    "generate_summary",
)

# Canonical cloud-provider API key env vars this platform recognises (mirrors
# agentic_v2.models.backends._register_cloud_backends). --live is skipped,
# never crashed, when none of these are configured -- see NoProviderConfiguredError
# in agentic_v2.core.errors for the same message shown to interactive users.
_LIVE_PROVIDER_KEY_NAMES = (
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "AZURE_FOUNDRY_API_KEY",
    # Ollama Cloud: with this key set, an ``ollama:`` id that is not pulled on a
    # local daemon is routed to ollama.com (ADR-051) -- the path the scheduled
    # eval-live-gate uses, since a CI runner has no local daemon.
    "OLLAMA_API_KEY",
)

# Number of independent live runs per case; the gate scores the MEDIAN
# weighted_score across these to damp single-call variance from a real model.
_LIVE_RUNS_PER_CASE = 3

# skip_reason the step executor records when a step's own ``when:`` is false.
_CONDITION_SKIP_REASON = "conditions not met"

# Longest per-step error detail the live report prints for a failing case.
_STEP_PROBLEM_MAX_CHARS = 300


def _load_json(path: Path) -> Any:
    """Load and return parsed JSON from ``path``."""
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _safe_float(value: Any) -> float:
    """Coerce a numeric value, rejecting malformed/nonfinite inputs."""
    if value is None:
        raise ValueError("score input must be numeric")
    if isinstance(value, bool):
        raise ValueError("boolean is not a numeric score")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("score input must be finite")
    return number


def _validate_threshold(value: Any) -> float:
    """Reject invalid pass bars before comparisons or live execution."""
    if value is None:
        raise ValueError("threshold must be a finite number in [0, 1]")
    threshold = _safe_float(value)
    if not 0.0 <= threshold <= 1.0:
        raise ValueError("threshold must be in [0, 1]")
    return threshold


def _skipped_by_condition(step: dict[str, Any]) -> bool:
    """True when ``step`` was skipped because its own ``when:`` was false.

    The native step executor records that skip with ``skip_reason``
    :data:`_CONDITION_SKIP_REASON` (``agentic_v2.engine.step``); skips cascaded
    from a failed dependency, a timeout or a deadlock carry other reasons.
    """
    if step.get("status") != "skipped":
        return False
    metadata = step.get("metadata")
    return (
        isinstance(metadata, dict)
        and metadata.get("skip_reason") == _CONDITION_SKIP_REASON
    )


def _step_problems(golden: dict[str, Any]) -> list[str]:
    """Describe each step of a run that neither succeeded nor was condition-skipped.

    One line per step: its name, status, and the error type and message (or
    skip reason), cut to :data:`_STEP_PROBLEM_MAX_CHARS` so a long provider
    error cannot flood the job log. This is what names the cause of a live
    case that scores below its bar.
    """
    problems: list[str] = []
    for step in golden.get("steps") or []:
        if not isinstance(step, dict) or step.get("status") == "success":
            continue
        if _skipped_by_condition(step):
            continue
        metadata = step.get("metadata")
        detail = " ".join(
            str(part)
            for part in (
                step.get("error_type"),
                step.get("error")
                or (
                    metadata.get("skip_reason") if isinstance(metadata, dict) else None
                ),
            )
            if part
        )
        if len(detail) > _STEP_PROBLEM_MAX_CHARS:
            detail = detail[: _STEP_PROBLEM_MAX_CHARS - 3] + "..."
        line = f"{step.get('step_name', '<unnamed>')} [{step.get('status')}]"
        problems.append(f"{line}: {detail}" if detail else line)
    return problems


def _correctness_score(
    golden: dict[str, Any],
    steps: list[dict[str, Any]],
    condition_skipped: set[Any],
) -> float:
    """Correctness: normalized step success rate, over the steps that ran."""
    correctness = _safe_float(golden.get("success_rate", 0.0)) / 100.0
    ran = len(steps) - len(condition_skipped)
    if condition_skipped and ran > 0:
        successes = sum(1 for s in steps if s.get("status") == "success")
        correctness = successes / ran
    return correctness


def _completeness_score(
    steps: list[dict[str, Any]],
    condition_skipped: set[Any],
    expected_names: tuple[str, ...],
    incomplete_steps: frozenset[str] = frozenset(),
) -> float:
    """Completeness: fraction of expected steps that completed as "success"
    or were skipped by their own condition.

    A step in ``incomplete_steps`` does not count even when it reports
    success: the live path passes the steps that left a declared output empty
    or produced code that does not compile.
    """
    succeeded = {
        s.get("step_name")
        for s in steps
        if s.get("status") == "success" and s.get("step_name") not in incomplete_steps
    }
    succeeded |= condition_skipped
    return (
        sum(1 for name in expected_names if name in succeeded) / len(expected_names)
        if expected_names
        else 0.0
    )


def _code_quality_score(steps: list[dict[str, Any]]) -> float:
    """Code Quality: fraction of required code_metrics keys present on parse_code."""
    parse_step = next((s for s in steps if s.get("step_name") == "parse_code"), None)
    code_quality = 0.0
    if parse_step is not None:
        output_data = parse_step.get("output_data")
        metrics = (
            output_data.get("code_metrics") if isinstance(output_data, dict) else None
        )
        if isinstance(metrics, dict):
            present = _REQUIRED_METRIC_KEYS & metrics.keys()
            code_quality = len(present) / len(_REQUIRED_METRIC_KEYS)
    return code_quality


def _efficiency_score(
    golden: dict[str, Any], expected_criteria: dict[str, Any]
) -> float:
    """Efficiency: retry penalty. 0 retries -> 1.0; degrade linearly toward
    max_retries + 1. Both clamped to >= 0 so a malformed negative value can't
    make retry_budget 0 and divide by zero."""
    total_retries = max(0, int(_safe_float(golden.get("total_retries", 0))))
    retry_budget = max(0, int(_safe_float(expected_criteria.get("max_retries", 0)))) + 1
    return max(0.0, 1.0 - (total_retries / retry_budget))


def derive_criteria(
    golden: dict[str, Any],
    case: dict[str, Any],
    incomplete_steps: frozenset[str] = frozenset(),
) -> dict[str, float]:
    """Derive ``code`` rubric criterion floats from a golden workflow result.

    Pure, deterministic, key-free. Criterion names match ``rubrics/code.yaml``:
    Correctness, Completeness, Code Quality, Efficiency, Security. All values
    are normalized to ``[0.0, 1.0]``. ``incomplete_steps`` (live path only)
    names succeeded steps that Completeness must not count; the mocked path
    leaves it empty, so its scores are unchanged.
    """
    # Defensive throughout: a golden may be malformed (null/wrong-typed fields).
    # The gate must fail with a clear score, never a traceback.
    expected_criteria = case.get("expected_criteria", {})
    if not isinstance(expected_criteria, dict):
        raise ValueError("expected_criteria must be an object")

    raw_steps = golden.get("steps", [])
    if not isinstance(raw_steps, list) or any(
        not isinstance(step, dict) or not isinstance(step.get("step_name"), str)
        for step in raw_steps
    ):
        raise ValueError("steps must be a list of objects with string step_name")
    steps: list[dict[str, Any]] = [
        s
        for s in (raw_steps if isinstance(raw_steps, list) else [])
        if isinstance(s, dict)
    ]

    # A step whose own ``when:`` condition was false did what the workflow
    # asked of it: fullstack_generation skips its rework path when the review
    # approves. Neither criterion below counts it as a miss. A step skipped
    # because a dependency failed carries another reason and still counts.
    condition_skipped = {s.get("step_name") for s in steps if _skipped_by_condition(s)}

    correctness = _correctness_score(golden, steps, condition_skipped)

    # Validate expected_step_names here; _completeness_score only counts.
    raw_names = expected_criteria.get("expected_step_names")
    if raw_names is not None and (
        not isinstance(raw_names, (list, tuple))
        or any(not isinstance(name, str) for name in raw_names)
    ):
        raise ValueError("expected_step_names must be a list of strings")
    expected_names = (
        tuple(raw_names)
        if isinstance(raw_names, (list, tuple))
        else _DEFAULT_EXPECTED_STEPS
    )
    completeness = _completeness_score(
        steps, condition_skipped, expected_names, incomplete_steps
    )

    code_quality = _code_quality_score(steps)
    efficiency = _efficiency_score(golden, expected_criteria)

    # Security -- 1.0 unless any step leaks a non-empty error_type. Tolerate the
    # key being absent or explicitly null (both mean "no error surfaced").
    has_error_leak = any(s.get("error_type") not in (None, "") for s in steps)
    security = 0.0 if has_error_leak else 1.0

    return {
        "Correctness": correctness,
        "Completeness": completeness,
        "Code Quality": code_quality,
        "Efficiency": efficiency,
        "Security": security,
    }


def _error_result(case_id: str, threshold: float, message: str) -> dict[str, Any]:
    """Build the common failure-shaped result dict for a case that can't be scored."""
    return {
        "case_id": case_id,
        "passed": False,
        "error": message,
        "weighted_score": 0.0,
        "threshold": threshold,
        "missing_criteria": [],
        "criterion_scores": {},
    }


def _resolve_case_threshold(case: dict[str, Any], global_threshold: float) -> float:
    """Resolve the effective pass threshold for a case.

    Both bars must clear: the global (``--threshold``) and the case's own bar.
    The global can tighten a case but never loosen it below its committed
    value -- so a case's own ``threshold`` field can only ever raise the bar
    relative to what ``--threshold`` passes on the command line.
    """
    global_threshold = _validate_threshold(global_threshold)
    if case.get("threshold") is None:
        return global_threshold
    return max(global_threshold, _validate_threshold(case["threshold"]))


def _score_criteria(
    case_id: str,
    rubric_name: str,
    criteria: dict[str, float],
    threshold: float,
) -> dict[str, Any]:
    """Score already-derived criteria against ``rubric_name`` and assemble a result.

    Shared tail for both the mocked (golden-file) and ``--live`` (real-model)
    paths -- both produce a ``criteria`` dict via :func:`derive_criteria` and
    hand it here so the ``CriterionScorer`` invocation and pass/fail assembly are never
    duplicated.
    """
    try:
        threshold = _validate_threshold(threshold)
    except (TypeError, ValueError, OverflowError) as err:
        return _error_result(case_id, _DEFAULT_THRESHOLD, f"invalid threshold: {err}")
    try:
        scorer = CriterionScorer(load_rubric(rubric_name))
        for value in criteria.values():
            _safe_float(value)
        result: CriterionScoreSummary = scorer.score(criteria)
    except (TypeError, ValueError, OSError, OverflowError) as err:
        return _error_result(case_id, threshold, str(err))

    # Guard the silent-skip footgun: every rubric criterion must be supplied.
    missing = list(result.missing_criteria)
    passed = not missing and result.weighted_score >= threshold

    return {
        "case_id": case_id,
        "rubric": rubric_name,
        "weighted_score": result.weighted_score,
        "total_score": result.total_score,
        "criterion_scores": dict(result.criterion_scores),
        "missing_criteria": missing,
        "threshold": threshold,
        "passed": passed,
        "error": None,
    }


def score_case(
    case: dict[str, Any], cases_dir: Path, global_threshold: float
) -> dict[str, Any]:
    """Score a single dataset case against its committed golden file.

    Mocked path: no LLM, no network. Behavior is unchanged by ``--live``.
    """
    if not isinstance(case, dict):
        return _error_result(
            "<invalid>",
            _DEFAULT_THRESHOLD,
            f"case is not a JSON object: {type(case).__name__}",
        )

    case_id = str(case.get("case_id", "<unnamed>"))
    rubric_name = str(case.get("rubric", "code"))
    try:
        threshold = _resolve_case_threshold(case, global_threshold)
    except (TypeError, ValueError, OverflowError) as err:
        return _error_result(case_id, _DEFAULT_THRESHOLD, f"invalid threshold: {err}")

    try:
        golden_path = Path(case.get("golden_output_path", ""))
    except (TypeError, ValueError) as err:
        return _error_result(case_id, threshold, f"invalid golden path: {err}")
    if not golden_path.is_absolute():
        golden_path = (cases_dir / golden_path).resolve()

    if not golden_path.exists():
        return _error_result(
            case_id, threshold, f"golden file not found: {golden_path}"
        )

    try:
        golden = _load_json(golden_path)
    except (json.JSONDecodeError, OSError) as err:
        return _error_result(
            case_id, threshold, f"failed to load or parse golden file: {err}"
        )
    if not isinstance(golden, dict):
        return _error_result(
            case_id, threshold, f"golden file is not a JSON object: {golden_path}"
        )

    try:
        criteria = derive_criteria(golden, case)
    except (TypeError, ValueError, OverflowError) as err:
        return _error_result(case_id, threshold, f"invalid golden input: {err}")
    return _score_criteria(case_id, rubric_name, criteria, threshold)


def _has_live_provider_credentials() -> bool:
    """Return True when a real cloud-provider API key is CONFIGURED (present).

    This is a presence check, not a validity check -- it does not verify the
    key actually authenticates. Deliberately checks the environment directly
    (via the platform's own ``get_secret`` resolver, so any configured
    ``SecretProvider`` chain -- including a ``.env`` file -- not just raw
    process env vars, is honoured) rather than attempting a live model call
    and catching the failure: --live must never depend on network behavior to
    decide whether to run at all. If a configured key is stale/invalid,
    per-run failures inside :func:`score_case_live`'s try/except still report
    cleanly rather than crash; they just won't be classified as
    "skipped for lack of a key" -- see ARP-4's label/nightly CI gating for the
    actual guard against running --live unintentionally.
    """
    from agentic_v2.models.secrets import get_secret

    return any(get_secret(name) for name in _LIVE_PROVIDER_KEY_NAMES)


_PLACEHOLDER_STATUS = "llm_unavailable"
# Keys agent_resolver._build_placeholder_output always writes as strings.
_PLACEHOLDER_STR_KEYS = ("agent", "description", "note")


def _is_placeholder_output(output: object) -> bool:
    """True when ``output`` has the resolver's full no-model placeholder shape.

    ``status`` alone is not enough: a model may legitimately emit a ``status``
    field, so the payload must also carry the resolver's ``agent`` /
    ``description`` / ``note`` strings.
    """
    if not isinstance(output, dict) or output.get("status") != _PLACEHOLDER_STATUS:
        return False
    return all(isinstance(output.get(key), str) for key in _PLACEHOLDER_STR_KEYS)


def _placeholder_steps(result: dict[str, Any]) -> list[str]:
    """Return the names of steps whose output is the no-model placeholder.

    ``agent_resolver._build_placeholder_output`` builds that payload when
    every model in a tier's chain failed (see :func:`_is_placeholder_output`).
    """
    names: list[str] = []
    for step in result.get("steps") or []:
        if not isinstance(step, dict):
            continue
        if _is_placeholder_output(step.get("output_data")):
            names.append(str(step.get("step_name", "<unnamed>")))
    return names


# --- Live-run output and issue checks --------------------------------------
#
# A live step that ran without error reports SUCCESS even when the model never
# produced the outputs the workflow wires downstream, or produced code that
# does not compile. The checks below look at what each run actually returned,
# so the live gate scores and reports that instead of step structure alone.

# Generated-file suffixes the build check can verify without a toolchain.
_BUILD_CHECKED_SUFFIXES = (".py", ".json")

# Longest issue line the live report prints, like _STEP_PROBLEM_MAX_CHARS.
_ISSUE_MAX_CHARS = 300

# Warnings the runtime logs while a live run executes, by logger name and the
# start of the message template. Matching the template (not the rendered
# text) keeps the check off the model's own words.
_APPROVAL_LOGGER = "agentic_v2.governance.approval"
_RESOLVER_LOGGER = "agentic_v2.engine.agent_resolver"
_DENIED_TEMPLATE = "Tool %r requires approval but no ApprovalProvider"
_LOOP_MAXED_TEMPLATE = "Tool loop maxed out for agent"
_MISSING_KEYS_TEMPLATE = "LLM step '%s' (tier %s) is missing output keys"
# Index of the ``end`` dict among that warning's arguments.
_MISSING_KEYS_END_ARG = 8


def _clip(text: str) -> str:
    """Cut ``text`` to :data:`_ISSUE_MAX_CHARS` for the report."""
    if len(text) > _ISSUE_MAX_CHARS:
        return text[: _ISSUE_MAX_CHARS - 3] + "..."
    return text


def declared_output_groups(workflow_name: str) -> dict[str, list[tuple[str, ...]]]:
    """Map each step of ``workflow_name`` to the outputs it must produce.

    A step's ``outputs:`` may name several keys for one context variable
    (``migrations`` and ``db_migrations`` both feed ``db_migrations``, read
    downstream through ``coalesce``). Those keys form one group, met when any
    of them is present. Outputs whose contract says ``required: false`` are
    left out. Returns ``{}`` when the workflow cannot be loaded, so a case
    naming an unknown workflow is scored on structure alone.
    """
    try:
        from agentic_v2.workflows.loader import WorkflowLoader, WorkflowLoadError
    except ImportError:
        # Only when run_workflow is stubbed without its package (unit tests).
        return {}

    try:
        definition = WorkflowLoader().load(workflow_name)
    except (WorkflowLoadError, OSError, ValueError):
        return {}
    groups: dict[str, list[tuple[str, ...]]] = {}
    for name, step in definition.dag.steps.items():
        optional = {
            key
            for key, contract in step.output_contracts.items()
            if not contract.required
        }
        by_variable: dict[str, list[str]] = {}
        for key, variable in step.output_mapping.items():
            by_variable.setdefault(variable, []).append(key)
        required = [
            tuple(keys) for keys in by_variable.values() if not set(keys) <= optional
        ]
        if required:
            groups[name] = required
    return groups


def _has_output(output: dict[str, Any], key: str) -> bool:
    """True when ``output`` carries ``key`` with a value.

    Missing, ``None`` and blank strings are empty. An empty list or dict is a
    real answer (a linter that found no issues), so it counts.
    """
    if key not in output:
        return False
    value = output[key]
    if value is None:
        return False
    return not (isinstance(value, str) and not value.strip())


def output_gaps(
    result: dict[str, Any], declared: dict[str, list[tuple[str, ...]]]
) -> dict[str, list[str]]:
    """Return, per succeeded step, the declared outputs it left empty.

    Each gap is named by its key group joined with ``/``. Steps that did not
    succeed are reported by :func:`_step_problems` instead.
    """
    gaps: dict[str, list[str]] = {}
    for step in result.get("steps") or []:
        if not isinstance(step, dict) or step.get("status") != "success":
            continue
        name = step.get("step_name")
        if not isinstance(name, str) or name not in declared:
            continue
        output = step.get("output_data")
        output = output if isinstance(output, dict) else {}
        missing = [
            "/".join(group)
            for group in declared[name]
            if not any(_has_output(output, key) for key in group)
        ]
        if missing:
            gaps[name] = missing
    return gaps


def _is_file_map(value: object) -> bool:
    """True when ``value`` is a non-empty relative-path-to-source map."""
    return (
        isinstance(value, dict)
        and bool(value)
        and all(
            isinstance(path, str) and isinstance(source, str) and "." in path
            for path, source in value.items()
        )
    )


def _check_generated_file(path: str, source: str) -> str | None:
    """Return why ``source`` does not build, or ``None`` when it does.

    Python is compiled (never run) and JSON parsed. Other suffixes need a
    toolchain this check does not have, so they pass unchecked.
    """
    if path.endswith(".py"):
        try:
            compile(source, path, "exec", dont_inherit=True)
        except (SyntaxError, ValueError) as err:
            line = getattr(err, "lineno", None)
            where = f"{path}:{line}" if line else path
            return f"{where}: {getattr(err, 'msg', None) or err}"
    elif path.endswith(".json"):
        try:
            json.loads(source)
        except json.JSONDecodeError as err:
            return f"{path}:{err.lineno}: {err.msg}"
    return None


def build_errors(result: dict[str, Any]) -> dict[str, list[str]]:
    """Return, per succeeded step, the generated files that do not build.

    Looks at every output that is a path-to-source file map and checks the
    files whose suffix is in :data:`_BUILD_CHECKED_SUFFIXES`. A file reported
    by an earlier step is not reported again for a later one that passes it
    through unchanged.
    """
    errors: dict[str, list[str]] = {}
    seen: set[tuple[str, str]] = set()
    for step in result.get("steps") or []:
        if not isinstance(step, dict) or step.get("status") != "success":
            continue
        output = step.get("output_data")
        if not isinstance(output, dict):
            continue
        name = str(step.get("step_name", "<unnamed>"))
        for key, value in output.items():
            if not _is_file_map(value):
                continue
            for path, source in value.items():
                if not path.endswith(_BUILD_CHECKED_SUFFIXES):
                    continue
                problem = _check_generated_file(path, source)
                if problem is None or (path, source) in seen:
                    continue
                seen.add((path, source))
                errors.setdefault(name, []).append(f"{key} {problem}")
    return errors


class LiveIssueCollector(logging.Handler):
    """Collect the runtime warnings that explain a weak live run.

    Counts tool calls the approval gate denied (no ``ApprovalProvider`` is
    registered in the gate's process), agents whose tool loop hit its round
    limit, and LLM steps whose answer was cut off at ``max_tokens`` before it
    produced its declared outputs.
    """

    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.denied_tools: Counter[str] = Counter()
        self.loop_maxed: Counter[str] = Counter()
        self.truncated: Counter[str] = Counter()

    def emit(self, record: logging.LogRecord) -> None:
        """Count ``record`` when it is one of the warnings above."""
        template = record.msg
        args = record.args
        if not isinstance(template, str) or not isinstance(args, tuple) or not args:
            return
        if template.startswith(_DENIED_TEMPLATE):
            self.denied_tools[str(args[0])] += 1
        elif template.startswith(_LOOP_MAXED_TEMPLATE):
            self.loop_maxed[str(args[0])] += 1
        elif (
            template.startswith(_MISSING_KEYS_TEMPLATE)
            and len(args) > _MISSING_KEYS_END_ARG
        ):
            end = args[_MISSING_KEYS_END_ARG]
            if isinstance(end, dict) and "length" in (
                end.get("done_reason"),
                end.get("finish_reason"),
            ):
                self.truncated[str(args[0])] += 1

    def lines(self) -> list[str]:
        """Describe what was collected, one report line per kind."""

        def counted(counter: Counter[str]) -> str:
            return ", ".join(f"{name} x{n}" for name, n in sorted(counter.items()))

        lines: list[str] = []
        if self.denied_tools:
            lines.append(
                "tool calls denied (no ApprovalProvider registered): "
                + counted(self.denied_tools)
            )
        if self.loop_maxed:
            lines.append("tool loop hit its round limit: " + counted(self.loop_maxed))
        if self.truncated:
            lines.append(
                "answer cut off at max_tokens before its outputs: "
                + counted(self.truncated)
            )
        return [_clip(line) for line in lines]


@contextlib.contextmanager
def _collect_live_issues() -> Iterator[LiveIssueCollector]:
    """Attach a :class:`LiveIssueCollector` to the runtime loggers it reads."""
    collector = LiveIssueCollector()
    loggers = [logging.getLogger(_APPROVAL_LOGGER), logging.getLogger(_RESOLVER_LOGGER)]
    for logger in loggers:
        logger.addHandler(collector)
    try:
        yield collector
    finally:
        for logger in loggers:
            logger.removeHandler(collector)


def _run_issue_lines(
    run_index: int, gaps: dict[str, list[str]], broken: dict[str, list[str]]
) -> list[str]:
    """Describe one live run's output gaps and build errors."""
    lines = [
        f"run {run_index + 1}: {step} left declared output(s) empty: "
        + ", ".join(missing)
        for step, missing in gaps.items()
    ]
    for step, problems in broken.items():
        lines.extend(
            f"run {run_index + 1}: {step} generated code that does not build: "
            + problem
            for problem in problems
        )
    return [_clip(line) for line in lines]


_ADAPTERS = ("native", "langchain")


def _live_runner(adapter: str) -> Any:
    """Return the ``run(workflow_name, **inputs)`` coroutine for *adapter*.

    ``native`` is ``agentic_v2.workflows.run_workflow`` (the DAG executor).
    ``langchain`` is the LangGraph runner the server uses for named YAML
    workflows, so a run started from the dashboard is scored on the same
    engine. Both return a ``WorkflowResult``.
    """
    if adapter == "langchain":
        from agentic_v2.langchain import WorkflowRunner as LangChainRunner

        return LangChainRunner().run
    from agentic_v2.workflows import run_workflow

    return run_workflow


def _save_live_run_log(
    log_dir: Path,
    live_result: Any,
    case: dict[str, Any],
    live_inputs: dict[str, Any],
    run_index: int,
) -> None:
    """Save one live run's per-step log, as the app does for its own runs."""
    from agentic_v2.workflows.run_logger import RunLogger

    try:
        RunLogger(log_dir).log(
            live_result,
            workflow_inputs=live_inputs,
            extra={
                "source": "eval_gate",
                "case_id": case.get("case_id"),
                "live_run": run_index + 1,
            },
        )
    except (AttributeError, OSError, TypeError, ValueError) as err:
        print(f"WARNING: live run log not saved: {err}", file=sys.stderr)


async def score_case_live(
    case: dict[str, Any],
    global_threshold: float,
    adapter: str = "native",
    log_dir: Path | None = None,
) -> dict[str, Any]:
    """Score a single dataset case by running its workflow against a REAL model.

    Runs ``case['workflow_name']`` with ``case['live_inputs']`` on *adapter*
    (see :func:`_live_runner`; both engines use ``SmartModelRouter`` / the
    shared model client) ``_LIVE_RUNS_PER_CASE`` times
    and scores the MEDIAN ``weighted_score`` across the runs, to damp
    single-call variance from a live model. Uses the exact same
    :func:`derive_criteria` + :func:`_score_criteria` path as the mocked gate,
    so the two are directly comparable.

    Never calls a real provider itself -- that happens inside
    ``run_workflow``/the model client, gated by :func:`_has_live_provider_credentials`
    at the call site in :func:`main`.
    """
    run_workflow = _live_runner(adapter)

    if not isinstance(case, dict):
        return _error_result(
            "<invalid>",
            _DEFAULT_THRESHOLD,
            f"case is not a JSON object: {type(case).__name__}",
        )

    case_id = str(case.get("case_id", "<unnamed>"))
    rubric_name = str(case.get("rubric", "code"))
    try:
        threshold = _resolve_case_threshold(case, global_threshold)
    except (TypeError, ValueError, OverflowError) as err:
        return _error_result(case_id, _DEFAULT_THRESHOLD, f"invalid threshold: {err}")

    workflow_name = case.get("workflow_name")
    if not isinstance(workflow_name, str) or not workflow_name:
        return _error_result(
            case_id, threshold, "case is missing a string 'workflow_name'"
        )

    live_inputs = case.get("live_inputs")
    if live_inputs is None:
        live_inputs = {}
    if not isinstance(live_inputs, dict):
        return _error_result(
            case_id, threshold, "case 'live_inputs' must be a JSON object"
        )

    try:
        scorer = CriterionScorer(load_rubric(rubric_name))
    except (TypeError, ValueError, OSError) as err:
        return _error_result(case_id, threshold, f"invalid rubric: {err}")
    declared = declared_output_groups(workflow_name)
    expected_steps = _expected_step_names(case)
    per_run: list[CriterionScoreSummary] = []
    run_problems: list[list[str]] = []
    run_issues: list[str] = []
    run_expected_gaps: list[list[str]] = []
    with _collect_live_issues() as collector:
        for run_index in range(_LIVE_RUNS_PER_CASE):
            outcome = await _score_live_run(
                run_index,
                run_workflow,
                workflow_name,
                live_inputs,
                case,
                scorer,
                declared,
                expected_steps,
                log_dir,
            )
            if isinstance(outcome, str):
                return _error_result(case_id, threshold, outcome)
            summary, problems, issues, expected_gaps = outcome
            per_run.append(summary)
            run_problems.append(problems)
            run_issues.extend(issues)
            run_expected_gaps.append(expected_gaps)
    run_issues = collector.lines() + run_issues

    # The MEDIAN weighted_score across the _LIVE_RUNS_PER_CASE runs, to damp
    # single-call variance from a live model.
    run_scores = [r.weighted_score for r in per_run]
    median_score = statistics.median(run_scores)

    # Report the criterion breakdown from the run that produced the median
    # score, so criterion_scores/missing_criteria trace back to an actual
    # observed run rather than an interpolated, never-observed blend. For the
    # odd run count this module always uses, statistics.median() returns one
    # of the sampled values exactly, so this lookup always finds a match.
    median_index = next(
        (i for i, r in enumerate(per_run) if r.weighted_score == median_score), 0
    )
    median_result = per_run[median_index]

    missing = list(median_result.missing_criteria)
    # An expected step that left a declared output empty, or generated code
    # that does not build, in the median run fails the case whatever its
    # score: the structural criteria alone cannot see it.
    unfinished = run_expected_gaps[median_index]
    passed = not missing and not unfinished and median_score >= threshold
    return {
        "case_id": case_id,
        "rubric": rubric_name,
        "weighted_score": median_score,
        "total_score": median_result.total_score,
        "criterion_scores": dict(median_result.criterion_scores),
        "missing_criteria": missing,
        "threshold": threshold,
        "passed": passed,
        "error": None,
        "live_run_scores": run_scores,
        # The median run's unfinished steps, so a failing report says why.
        "step_problems": [] if passed else run_problems[median_index],
        "unfinished_steps": unfinished,
        # Every run's issues, reported pass or fail.
        "issues": run_issues,
    }


def _expected_step_names(case: dict[str, Any]) -> tuple[str, ...]:
    """Return the case's ``expected_step_names``, or the code_review default."""
    expected_criteria = case.get("expected_criteria")
    names = (
        expected_criteria.get("expected_step_names")
        if isinstance(expected_criteria, dict)
        else None
    )
    if isinstance(names, (list, tuple)) and all(isinstance(n, str) for n in names):
        return tuple(names)
    return _DEFAULT_EXPECTED_STEPS


async def _score_live_run(
    run_index: int,
    run_workflow: Any,
    workflow_name: str,
    live_inputs: dict[str, Any],
    case: dict[str, Any],
    scorer: CriterionScorer,
    declared: dict[str, list[tuple[str, ...]]],
    expected_steps: tuple[str, ...],
    log_dir: Path | None = None,
) -> tuple[CriterionScoreSummary, list[str], list[str], list[str]] | str:
    """Run and score one live run of a case.

    Returns ``(score, step problems, issue lines, unfinished expected steps)``,
    or an error message when the run cannot be scored.
    """
    label = f"live run {run_index + 1}/{_LIVE_RUNS_PER_CASE} of '{workflow_name}'"
    try:
        live_result = await run_workflow(workflow_name, **live_inputs)
    except Exception as err:
        # Deliberately broad: a live model call can fail in arbitrarily
        # many provider-specific ways (timeouts, rate limits, malformed
        # responses); the gate must report which run failed rather than
        # crash the whole dataset scoring loop.
        return f"{label} failed: {err}"
    if log_dir is not None:
        _save_live_run_log(log_dir, live_result, case, live_inputs, run_index)
    try:
        golden = live_result.model_dump(mode="json")
        unserved = _placeholder_steps(golden)
        if unserved:
            # A step whose model call failed still reports SUCCESS with a
            # placeholder payload (agent_resolver._build_placeholder_output),
            # and derive_criteria scores step structure -- so without this
            # check a run that never reached a model can clear the bar.
            return (
                f"{label} reached no model: placeholder output "
                f"from step(s) {', '.join(unserved)}"
            )
        gaps = output_gaps(golden, declared)
        broken = build_errors(golden)
        incomplete = frozenset(gaps) | frozenset(broken)
        criteria = derive_criteria(golden, case, incomplete)
        unfinished = [name for name in expected_steps if name in incomplete]
        return (
            scorer.score(criteria),
            _step_problems(golden),
            _run_issue_lines(run_index, gaps, broken),
            unfinished,
        )
    except (AttributeError, TypeError, ValueError, OverflowError) as err:
        return f"invalid live result: {err}"


async def _score_all_live(
    cases: list[dict[str, Any]],
    threshold: float,
    adapter: str = "native",
    log_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Score every case in ``cases`` via :func:`score_case_live`, sequentially.

    Sequential (not ``asyncio.gather``) is deliberate: live runs consume real
    provider rate limits / spend, and a clear per-case progress log is more
    useful than concurrent, interleaved output for a gate a human will read
    when it fails.
    """
    results = []
    for case in cases:
        results.append(await score_case_live(case, threshold, adapter, log_dir))
    return results


def _report_and_exit(scored: list[dict[str, Any]], global_threshold: float) -> int:
    """Print the per-case + aggregate report shared by the mocked and --live paths, and
    return the process exit code (0 pass, 1 fail)."""
    any_failed = False
    for result in scored:
        status = "PASS" if result["passed"] else "FAIL"
        print(
            f"[{status}] {result['case_id']}  "
            f"score={result['weighted_score']:.4f}  "
            f"threshold={result['threshold']:.4f}"
        )
        if result.get("live_run_scores"):
            formatted = ", ".join(f"{s:.4f}" for s in result["live_run_scores"])
            print(f"       live run scores (median reported above): [{formatted}]")
        if result.get("error"):
            print(f"       error: {result['error']}", file=sys.stderr)
        _print_issues(result)
        if not result["passed"]:
            any_failed = True
            print(f"       criterion_scores: {result.get('criterion_scores', {})}")
            problems = result.get("step_problems") or []
            if problems:
                print("       steps that did not succeed (median run):")
                for problem in problems:
                    print(f"         - {problem}")
            if result.get("missing_criteria"):
                print(
                    f"       missing criteria: {result['missing_criteria']}",
                    file=sys.stderr,
                )

    _write_issue_summary(scored)
    scores = [r["weighted_score"] for r in scored]
    aggregate = sum(scores) / len(scores) if scores else 0.0
    print(
        f"\nAggregate weighted_score: {aggregate:.4f}  "
        f"(global threshold: {global_threshold:.4f})"
    )

    if any_failed:
        print(
            "\nEVAL GATE FAILED -- one or more cases below threshold or missing "
            "criteria.",
            file=sys.stderr,
        )
        return 1

    print("\nEVAL GATE PASSED.")
    return 0


def _print_issues(result: dict[str, Any]) -> None:
    """Print a live case's unfinished expected steps and run issues."""
    unfinished = result.get("unfinished_steps") or []
    if unfinished:
        print(
            "       expected step(s) without their outputs or with broken code "
            f"(median run): {', '.join(unfinished)}"
        )
    issues = result.get("issues") or []
    if issues:
        print("       issues (all runs):")
        for issue in issues:
            print(f"         - {issue}")


def _write_issue_summary(scored: list[dict[str, Any]]) -> None:
    """Append live cases' issues to the GitHub job summary, when there is one.

    A passing live run can still hide denied tools or empty outputs; the job
    summary puts them on the run page instead of only in the log.
    """
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    with_issues = [r for r in scored if r.get("issues") or r.get("unfinished_steps")]
    if not summary_path or not with_issues:
        return
    parts = ["### Live eval gate: issues\n"]
    for result in with_issues:
        status = "PASS" if result["passed"] else "FAIL"
        parts.append(
            f"\n**{result['case_id']}** ({status}, "
            f"score {result['weighted_score']:.4f})\n\n"
        )
        unfinished = result.get("unfinished_steps") or []
        if unfinished:
            parts.append(
                "- expected step(s) without their outputs or with broken code: "
                + ", ".join(f"`{name}`" for name in unfinished)
                + "\n"
            )
        parts.extend(f"- {issue}\n" for issue in result.get("issues") or [])
    try:
        with open(summary_path, "a", encoding="utf-8") as summary:
            summary.write("".join(parts))
    except OSError as err:
        print(f"WARNING: could not write job summary: {err}", file=sys.stderr)


def _skip_live(reason: str, *, require_live: bool) -> int:
    """Report a skipped --live run and return its exit code.

    Prints the reason and, under GitHub Actions, appends it to the job summary
    so a skipped live gate is visible on the run page rather than reading as an
    ordinary green job. Returns 1 when ``require_live`` is set, else 0.
    """
    verdict = "FAILED (--require-live)" if require_live else "SKIPPED"
    message = f"{verdict}: {reason}"
    print(message, file=sys.stderr if require_live else sys.stdout)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        try:
            with open(summary_path, "a", encoding="utf-8") as summary:
                summary.write(f"### Live eval gate: {verdict}\n\n{reason}\n")
        except OSError as err:
            print(f"WARNING: could not write job summary: {err}", file=sys.stderr)
    return 1 if require_live else 0


def main(argv: list[str] | None = None) -> int:
    """Entry point.

    Returns 0 (all cases pass, or --live was skipped without
    ``--require-live``) or 1 (any fail / load error, or a skipped --live
    run under ``--require-live``).
    """
    parser = argparse.ArgumentParser(
        prog="eval_gate",
        description=(
            "Deterministic, key-free scored-eval gate over a committed golden dataset."
        ),
    )
    parser.add_argument(
        "--cases",
        type=Path,
        default=_DEFAULT_CASES,
        help=(
            "Path to the dataset manifest JSON "
            "(default: datasets/default/golden_cases.json)."
        ),
    )
    parser.add_argument(
        "--threshold",
        default=_DEFAULT_THRESHOLD,
        dest="threshold",
        help=(
            "Global weighted_score pass threshold in [0, 1]; a case may override "
            f"it with its own 'threshold' field (default {_DEFAULT_THRESHOLD})."
        ),
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help=(
            "Run each case's workflow against a REAL model "
            f"({_LIVE_RUNS_PER_CASE}x per case, scored by median weighted_score) "
            "instead of comparing to the committed golden file. Requires a "
            "configured provider API key and AGENTIC_NO_LLM unset/false; "
            "otherwise this gate is collected-but-skipped (exit 0) rather than "
            "failing for lack of a key. The mocked path (no --live) is "
            "completely unaffected and remains the every-commit, key-free floor."
        ),
    )
    parser.add_argument(
        "--adapter",
        choices=_ADAPTERS,
        default="native",
        help=(
            "With --live: the engine to run each case on. 'native' (default) is "
            "the DAG executor; 'langchain' is the LangGraph engine the server and "
            "dashboard use for named workflows."
        ),
    )
    parser.add_argument(
        "--require-live",
        action="store_true",
        help=(
            "With --live: exit 1 instead of 0 when the live run is skipped "
            "(AGENTIC_NO_LLM set, or no provider key configured). For CI runs "
            "that exist to call a real model, so a skip cannot read as a pass."
        ),
    )
    parser.add_argument(
        "--log-dir",
        type=Path,
        default=None,
        help=(
            "With --live: save a JSON log of every run here, with each step's "
            "input, output, model and errors."
        ),
    )
    args = parser.parse_args(argv)

    try:
        args.threshold = _validate_threshold(args.threshold)
    except (TypeError, ValueError, OverflowError) as err:
        print(f"ERROR: invalid threshold: {err}", file=sys.stderr)
        return 1

    cases_path: Path = args.cases.resolve()
    if not cases_path.exists():
        print(f"ERROR: cases file not found: {cases_path}", file=sys.stderr)
        return 1

    try:
        loaded = _load_json(cases_path)
    except (json.JSONDecodeError, OSError) as err:
        print(f"ERROR: failed to load or parse cases file: {err}", file=sys.stderr)
        return 1
    if not isinstance(loaded, list) or not loaded:
        print(
            f"ERROR: dataset must be a non-empty JSON list: {cases_path}",
            file=sys.stderr,
        )
        return 1

    # Validate every case's own bar up front so a live-mode skip (no key, or
    # AGENTIC_NO_LLM) cannot hide a malformed threshold behind exit 0.
    for index, case in enumerate(loaded):
        if isinstance(case, dict) and case.get("threshold") is not None:
            try:
                _validate_threshold(case["threshold"])
            except (TypeError, ValueError, OverflowError) as err:
                case_id = case.get("id", f"#{index}")
                print(
                    f"ERROR: case {case_id}: invalid threshold: {err}",
                    file=sys.stderr,
                )
                return 1

    if args.live:
        from agentic_v2.settings import is_agentic_no_llm_enabled

        if is_agentic_no_llm_enabled():
            return _skip_live(
                "--live requested but AGENTIC_NO_LLM is set -- refusing "
                "to run a 'live' gate against the placeholder backend. Unset "
                "AGENTIC_NO_LLM (and configure a provider key) to run this gate "
                "for real.",
                require_live=args.require_live,
            )
        if not _has_live_provider_credentials():
            key_list = ", ".join(_LIVE_PROVIDER_KEY_NAMES)
            return _skip_live(
                "--live requested but no provider API key is configured "
                f"(checked: {key_list}). This is expected in environments with no "
                "credentials -- the mocked eval-golden-gate remains the "
                "every-commit floor.",
                require_live=args.require_live,
            )

        print(
            f"--live: running {len(loaded)} case(s) x {_LIVE_RUNS_PER_CASE} "
            f"on the {args.adapter} engine against a real model (this calls a "
            "real provider and consumes real spend)."
        )
        scored = asyncio.run(
            _score_all_live(loaded, args.threshold, args.adapter, args.log_dir)
        )
        return _report_and_exit(scored, args.threshold)

    cases_dir = cases_path.parent
    scored = [score_case(case, cases_dir, args.threshold) for case in loaded]
    return _report_and_exit(scored, args.threshold)


if __name__ == "__main__":
    sys.exit(main())
