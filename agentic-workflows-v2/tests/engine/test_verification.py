"""The verification gate and the bounded correction loop around a step."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from agentic_v2.contracts import StepResult, StepStatus
from agentic_v2.contracts.verification import (
    CorrectionOutcome,
    VerificationPolicy,
    VerificationResult,
    VerificationStatus,
)
from agentic_v2.engine.context import ExecutionContext
from agentic_v2.engine.verification import VerificationGate, VerificationLoop
from agentic_v2.models.client import TokenBudget

PASSED, FAILED = VerificationStatus.PASSED, VerificationStatus.FAILED


@pytest.fixture
def check(tmp_path: Path):
    """Build a check command that runs *code* in this Python."""

    def build(name: str, code: str) -> str:
        script = tmp_path / f"{name}.py"
        script.write_text(code)
        return f"{sys.executable} {script}"

    return build


class TestGate:
    async def test_lists_every_failing_command(self, check) -> None:
        good, bad, worse = check("a", ""), check("b", "exit(1)"), check("c", "exit(2)")
        gate = VerificationGate()
        assert await gate.run_checks([good]) == (PASSED, ())
        assert await gate.run_checks([bad, good, worse]) == (FAILED, (bad, worse))
        stopped = await gate.run_checks([bad, worse], stop_on_first_failure=True)
        assert stopped == (FAILED, (bad,))

    @pytest.mark.parametrize("command", ["", "true && true", "echo hi > out"])
    async def test_a_command_that_needs_a_shell_fails(self, command: str) -> None:
        assert await VerificationGate().run_checks([command]) == (FAILED, (command,))

    async def test_a_missing_program_is_an_error_not_a_failed_check(self) -> None:
        status, failing = await VerificationGate().run_checks(["no-such-program"])
        assert (status, failing) == (VerificationStatus.ERROR, ("no-such-program",))

    async def test_a_command_past_its_time_limit_fails(self, check) -> None:
        slow = check("slow", "import time; time.sleep(30)")
        result = await VerificationGate().run_checks([slow], timeout_seconds=0.2)
        assert result == (FAILED, (slow,))


class _Step:
    """A step whose work passes the check once it has run *good_after* times."""

    def __init__(self, good_after: int, status: StepStatus = StepStatus.SUCCESS):
        self.good_after, self.status, self.runs = good_after, status, 0

    async def __call__(self, _ctx: ExecutionContext) -> StepResult:
        self.runs += 1
        return StepResult(step_name="write", status=self.status)


async def _verify(
    step: _Step, budget: TokenBudget | None = None, **policy: object
) -> VerificationResult:
    """Run the loop with a gate that names a new failing check each time."""
    loop = VerificationLoop(
        VerificationPolicy(verification_commands=("check",), **policy), budget
    )

    class Gate:
        async def run_checks(self, *_args: object, **_kwargs: object):
            if step.runs >= step.good_after:
                return PASSED, ()
            return FAILED, (f"check {step.runs}",)

    loop._gate = Gate()
    _, result = await loop.execute_with_verification(step, ExecutionContext())
    return result


class TestLoop:
    async def test_passes_without_a_correction(self) -> None:
        step = _Step(good_after=1)
        result = await _verify(step)
        assert (result.final_status, result.attempt_count, step.runs) == (PASSED, 0, 1)

    async def test_runs_the_step_again_until_the_check_passes(self) -> None:
        step = _Step(good_after=3)
        result = await _verify(step, max_retries=3)
        assert (result.final_status, step.runs) == (PASSED, 3)
        assert [attempt.correction_outcome for attempt in result.attempts] == [
            CorrectionOutcome.NOT_FIXED,
            CorrectionOutcome.FIXED,
        ]

    @pytest.mark.parametrize(
        ("strategy", "escalated"), [("report", False), ("block", True), ("ask", True)]
    )
    async def test_stops_after_the_last_retry(
        self, strategy: str, escalated: bool
    ) -> None:
        step = _Step(good_after=99)
        result = await _verify(step, max_retries=2, escalation_strategy=strategy)
        assert result.final_status == VerificationStatus.MAX_RETRIES_EXCEEDED
        assert (step.runs, result.escalated) == (3, escalated)

    async def test_stops_when_a_correction_changes_nothing(self, check) -> None:
        step = _Step(good_after=99)
        policy = VerificationPolicy(
            verification_commands=(check("bad", "exit(1)"),), max_retries=3
        )
        _, result = await VerificationLoop(policy).execute_with_verification(
            step, ExecutionContext()
        )
        assert step.runs == 2
        assert "same failures" in result.attempts[-1].error_summary

    async def test_a_correction_function_gets_the_failing_checks(self, check) -> None:
        seen: list[tuple[str, ...]] = []
        bad = check("bad", "exit(1)")

        async def correct(failing: tuple[str, ...], _ctx: object) -> StepResult:
            seen.append(failing)
            Path(bad.split()[1]).write_text("")
            return StepResult(step_name="write", status=StepStatus.SUCCESS)

        step = _Step(good_after=0)
        policy = VerificationPolicy(verification_commands=(bad,))
        _, result = await VerificationLoop(policy).execute_with_verification(
            step, ExecutionContext(), correction_func=correct
        )
        assert (result.final_status, seen, step.runs) == (PASSED, [(bad,)], 1)

    async def test_stops_when_the_budget_allows_no_correction(self) -> None:
        budget = TokenBudget(max_tokens=2)
        result = await _verify(
            _Step(good_after=99), budget, min_token_floor=0, token_budget_pct=0.1
        )
        assert (
            result.attempts[-1].correction_outcome == CorrectionOutcome.BUDGET_EXHAUSTED
        )

    async def test_skips_the_check_when_it_cannot_help(self) -> None:
        skipped = VerificationStatus.SKIPPED
        step = _Step(good_after=99)
        assert (await _verify(step, enabled=False)).final_status == skipped
        low = TokenBudget(max_tokens=10)
        assert (await _verify(step, low, min_token_floor=11)).final_status == skipped
        failed = _Step(good_after=99, status=StepStatus.FAILED)
        assert (await _verify(failed)).final_status == skipped
        assert failed.runs == 1
