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
import json
import math
import os
import statistics
import sys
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
) -> float:
    """Completeness: fraction of expected steps that completed as "success"
    or were skipped by their own condition."""
    succeeded = {s.get("step_name") for s in steps if s.get("status") == "success"}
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


def derive_criteria(golden: dict[str, Any], case: dict[str, Any]) -> dict[str, float]:
    """Derive ``code`` rubric criterion floats from a golden workflow result.

    Pure, deterministic, key-free. Criterion names match ``rubrics/code.yaml``:
    Correctness, Completeness, Code Quality, Efficiency, Security. All values
    are normalized to ``[0.0, 1.0]``.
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
    completeness = _completeness_score(steps, condition_skipped, expected_names)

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


async def score_case_live(
    case: dict[str, Any], global_threshold: float
) -> dict[str, Any]:
    """Score a single dataset case by running its workflow against a REAL model.

    Runs ``case['workflow_name']`` with ``case['live_inputs']`` through the
    platform's existing engine (``agentic_v2.workflows.run_workflow``, backed by
    ``SmartModelRouter`` / the shared model client) ``_LIVE_RUNS_PER_CASE`` times
    and scores the MEDIAN ``weighted_score`` across the runs, to damp
    single-call variance from a live model. Uses the exact same
    :func:`derive_criteria` + :func:`_score_criteria` path as the mocked gate,
    so the two are directly comparable.

    Never calls a real provider itself -- that happens inside
    ``run_workflow``/the model client, gated by :func:`_has_live_provider_credentials`
    at the call site in :func:`main`.
    """
    from agentic_v2.workflows import run_workflow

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
    per_run: list[CriterionScoreSummary] = []
    run_problems: list[list[str]] = []
    for run_index in range(_LIVE_RUNS_PER_CASE):
        try:
            live_result = await run_workflow(workflow_name, **live_inputs)
        except Exception as err:
            # Deliberately broad: a live model call can fail in arbitrarily
            # many provider-specific ways (timeouts, rate limits, malformed
            # responses); the gate must report which run failed rather than
            # crash the whole dataset scoring loop.
            return _error_result(
                case_id,
                threshold,
                f"live run {run_index + 1}/{_LIVE_RUNS_PER_CASE} of "
                f"'{workflow_name}' failed: {err}",
            )
        try:
            golden = live_result.model_dump(mode="json")
            unserved = _placeholder_steps(golden)
            if unserved:
                # A step whose model call failed still reports SUCCESS with a
                # placeholder payload (agent_resolver._build_placeholder_output),
                # and derive_criteria scores step structure -- so without this
                # check a run that never reached a model can clear the bar.
                return _error_result(
                    case_id,
                    threshold,
                    f"live run {run_index + 1}/{_LIVE_RUNS_PER_CASE} of "
                    f"'{workflow_name}' reached no model: placeholder output "
                    f"from step(s) {', '.join(unserved)}",
                )
            criteria = derive_criteria(golden, case)
            per_run.append(scorer.score(criteria))
            run_problems.append(_step_problems(golden))
        except (AttributeError, TypeError, ValueError, OverflowError) as err:
            return _error_result(case_id, threshold, f"invalid live result: {err}")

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
    passed = not missing and median_score >= threshold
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
    }


async def _score_all_live(
    cases: list[dict[str, Any]], threshold: float
) -> list[dict[str, Any]]:
    """Score every case in ``cases`` via :func:`score_case_live`, sequentially.

    Sequential (not ``asyncio.gather``) is deliberate: live runs consume real
    provider rate limits / spend, and a clear per-case progress log is more
    useful than concurrent, interleaved output for a gate a human will read
    when it fails.
    """
    results = []
    for case in cases:
        results.append(await score_case_live(case, threshold))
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
        "--require-live",
        action="store_true",
        help=(
            "With --live: exit 1 instead of 0 when the live run is skipped "
            "(AGENTIC_NO_LLM set, or no provider key configured). For CI runs "
            "that exist to call a real model, so a skip cannot read as a pass."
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
            "against a real model (this calls a real provider and consumes "
            "real spend)."
        )
        scored = asyncio.run(_score_all_live(loaded, args.threshold))
        return _report_and_exit(scored, args.threshold)

    cases_dir = cases_path.parent
    scored = [score_case(case, cases_dir, args.threshold) for case in loaded]
    return _report_and_exit(scored, args.threshold)


if __name__ == "__main__":
    sys.exit(main())
