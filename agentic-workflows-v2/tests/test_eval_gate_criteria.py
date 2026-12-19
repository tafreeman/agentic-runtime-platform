"""Pin the per-criterion helpers behind ``eval_gate.derive_criteria``."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def gate():
    spec = importlib.util.spec_from_file_location(
        "gate_criteria_test", ROOT / "scripts/eval_gate.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(name, status="success", **extra):
    return {"step_name": name, "status": status, **extra}


def _cond_skip(gate, name):
    return _step(name, "skipped", metadata={"skip_reason": gate._CONDITION_SKIP_REASON})


def test_correctness_uses_success_rate_when_nothing_was_condition_skipped(gate):
    steps = [_step("a"), _step("b", "failed")]
    assert gate._correctness_score({"success_rate": 50}, steps, set()) == 0.5


def test_correctness_counts_only_steps_that_ran(gate):
    steps = [_step("a"), _step("b", "failed"), _cond_skip(gate, "c")]
    score = gate._correctness_score({"success_rate": 0}, steps, {"c"})
    assert score == 0.5


def test_correctness_keeps_success_rate_when_every_step_was_condition_skipped(gate):
    steps = [_cond_skip(gate, "c")]
    assert gate._correctness_score({"success_rate": 40}, steps, {"c"}) == 0.4


def test_completeness_counts_success_and_condition_skips(gate):
    steps = [_step("a"), _step("b", "failed"), _cond_skip(gate, "c")]
    score = gate._completeness_score(steps, {"c"}, ("a", "b", "c", "d"))
    assert score == 0.5


def test_completeness_is_zero_with_no_expected_names(gate):
    assert gate._completeness_score([_step("a")], set(), ()) == 0.0


def test_code_quality_is_fraction_of_required_metric_keys(gate):
    keys = sorted(gate._REQUIRED_METRIC_KEYS)
    metrics = {k: 1 for k in keys[:2]}
    steps = [_step("parse_code", output_data={"code_metrics": metrics})]
    assert gate._code_quality_score(steps) == 2 / len(keys)


@pytest.mark.parametrize(
    "steps",
    [
        [],
        [_step("other")],
        [_step("parse_code")],
        [_step("parse_code", output_data="text")],
        [_step("parse_code", output_data={"code_metrics": []})],
    ],
)
def test_code_quality_is_zero_without_usable_metrics(gate, steps):
    assert gate._code_quality_score(steps) == 0.0


@pytest.mark.parametrize(
    ("retries", "max_retries", "expected"),
    [(0, 0, 1.0), (1, 3, 0.75), (5, 0, 0.0), (-2, -1, 1.0)],
)
def test_efficiency_degrades_with_retries(gate, retries, max_retries, expected):
    golden = {"total_retries": retries}
    assert gate._efficiency_score(golden, {"max_retries": max_retries}) == expected


def test_derive_criteria_pins_full_output_and_key_order(gate):
    metrics = {k: 1 for k in sorted(gate._REQUIRED_METRIC_KEYS)[:2]}
    golden = {
        "success_rate": 50,
        "total_retries": 1,
        "steps": [
            _step("parse_code", output_data={"code_metrics": metrics}),
            _step("review", "failed"),
            _cond_skip(gate, "rework"),
        ],
    }
    case = {
        "expected_criteria": {
            "expected_step_names": ["parse_code", "review", "rework"],
            "max_retries": 3,
        }
    }
    result = gate.derive_criteria(golden, case)
    assert list(result) == [
        "Correctness",
        "Completeness",
        "Code Quality",
        "Efficiency",
        "Security",
    ]
    assert result == {
        "Correctness": 0.5,
        "Completeness": 2 / 3,
        "Code Quality": 0.4,
        "Efficiency": 0.75,
        "Security": 1.0,
    }


def test_derive_criteria_scores_zero_security_on_error_leak(gate):
    golden = {"steps": [_step("a", error_type="Boom")]}
    case = {"expected_criteria": {"expected_step_names": []}}
    assert gate.derive_criteria(golden, case) == {
        "Correctness": 0.0,
        "Completeness": 0.0,
        "Code Quality": 0.0,
        "Efficiency": 1.0,
        "Security": 0.0,
    }


@pytest.mark.parametrize(
    ("golden", "case", "message"),
    [
        ({}, {"expected_criteria": []}, "expected_criteria must be an object"),
        ({"steps": [{"status": "success"}]}, {}, "steps must be a list"),
        ({"steps": "x"}, {}, "steps must be a list"),
        (
            {},
            {"expected_criteria": {"expected_step_names": [1]}},
            "expected_step_names must be a list of strings",
        ),
        (
            {},
            {"expected_criteria": {"expected_step_names": "abc"}},
            "expected_step_names must be a list of strings",
        ),
    ],
)
def test_derive_criteria_rejects_malformed_input(gate, golden, case, message):
    with pytest.raises(ValueError, match=message):
        gate.derive_criteria(golden, case)
