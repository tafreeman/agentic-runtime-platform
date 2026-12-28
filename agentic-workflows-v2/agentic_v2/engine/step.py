"""Step definition and execution."""

from __future__ import annotations

import asyncio
import logging
import math
import re
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
<<<<<<< HEAD
from enum import Enum, StrEnum
=======
from enum import Enum
>>>>>>> origin/main
from typing import TYPE_CHECKING, Any, TypeVar

if TYPE_CHECKING:
    from ..contracts.verification import VerificationPolicy

from ..artifact_contracts import (
    ArtifactContract,
    ArtifactContractError,
    describe_rejection,
    enforced_contracts,
    validate_and_normalize_artifacts,
)
from ..contracts import ReviewStatus, StepResult, StepStatus
from ..models import ModelTier
from .context import ExecutionContext
from .llm_placeholder import LLM_UNAVAILABLE_STATUS

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Where a retry finds why the step's previous answer broke its contract. Kept in
# the child context's metadata, so it never becomes a workflow variable.
REJECTED_ANSWER_KEY = "rejected_answer"


class RetryStrategy(StrEnum):
    """Retry backoff strategies."""

    NONE = "none"
    FIXED = "fixed"
    EXPONENTIAL = "exponential"
    LINEAR = "linear"


@dataclass
class RetryConfig:
    """Configuration for step retry behaviour."""

    max_retries: int = 3
    strategy: RetryStrategy = RetryStrategy.EXPONENTIAL
    base_delay_seconds: float = 1.0
    max_delay_seconds: float = 60.0
    jitter: float = 0.1

    retry_on: tuple[type[Exception], ...] = (Exception,)
    no_retry_on: tuple[type[Exception], ...] = ()

    def get_delay(self, attempt: int) -> float:
        """Calculate backoff delay for attempt (1-indexed, with jitter)."""
        import random

        if self.strategy == RetryStrategy.NONE:
            return 0
        elif self.strategy == RetryStrategy.FIXED:
            base = self.base_delay_seconds
        elif self.strategy == RetryStrategy.LINEAR:
            base = self.base_delay_seconds * attempt
        else:  # EXPONENTIAL
            base = self.base_delay_seconds * (2 ** (attempt - 1))

        # Apply cap
        delay = min(base, self.max_delay_seconds)

        # Apply jitter
        jitter_range = delay * self.jitter
        delay += random.uniform(-jitter_range, jitter_range)

        return max(0, delay)

    def should_retry(self, error: Exception) -> bool:
        """Check if error should trigger a retry (no_retry_on has priority)."""
        if isinstance(error, self.no_retry_on):
            return False
        return isinstance(error, self.retry_on)


# Type for step functions. Implementations are ``async def`` coroutines, so the
# return type is ``Coroutine`` (not the broader ``Awaitable``) — this lets
# ``asyncio.create_task`` accept ``func(ctx)`` without a cast.
StepFunction = Callable[[ExecutionContext], Coroutine[Any, Any, dict[str, Any]]]
HookFunction = Callable[[ExecutionContext, "StepDefinition"], Awaitable[None]]
ConditionFunction = Callable[[ExecutionContext], bool]


def _validate_timeout_seconds(
    seconds: float | None, name: str = "timeout_seconds"
) -> None:
    """Reject a timeout that is not a finite number above zero.

    ``None`` means no timeout. ``seconds <= 0`` alone lets NaN through, because
    every ordered comparison with NaN is false; an infinite timeout never
    fires, which is what ``None`` is for.
    """
    if seconds is not None and not (seconds > 0 and math.isfinite(seconds)):
        raise ValueError(
            f"{name} must be a finite number > 0 or None (no timeout), "
            f"got {seconds!r}"
        )


@dataclass
class StepDefinition:
    """Declarative step definition for workflow DAGs with fluent builder API."""

    name: str
    description: str = ""

    # Execution
    func: StepFunction | None = None
    tier: ModelTier = ModelTier.TIER_0
    timeout_seconds: float | None = None

    # Retry configuration
    retry: RetryConfig = field(default_factory=RetryConfig)

    # Conditions
    when: ConditionFunction | None = None  # Run only if True
    unless: ConditionFunction | None = None  # Skip if True

    # Loop control (R5)
    # When set, the step re-executes until this expression evaluates to True,
    # or until loop_max iterations have been reached.
    # Example YAML:  loop_until: "${review_report.overall_status} in ['APPROVED']"
    loop_until: str | None = None
    loop_max: int = 3

    # Dependencies
    depends_on: list[str] = field(default_factory=list)

    # I/O mapping
    input_mapping: dict[str, Any] = field(
        default_factory=dict
    )  # step_input -> context_var
    output_mapping: dict[str, str] = field(
        default_factory=dict
    )  # step_output -> context_var
    input_contracts: dict[str, ArtifactContract] = field(default_factory=dict)
    output_contracts: dict[str, ArtifactContract] = field(default_factory=dict)

    # Hooks
    pre_hooks: list[HookFunction] = field(default_factory=list)
    post_hooks: list[HookFunction] = field(default_factory=list)
    error_hooks: list[HookFunction] = field(default_factory=list)

    # Verification policy (optional)
    verify: VerificationPolicy | None = None

    # Metadata
    tags: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _validate_timeout_seconds(self.timeout_seconds)

    def should_run(self, ctx: ExecutionContext) -> bool:
        """Check if step is eligible to run (dependencies met, when/unless
        satisfied)."""
        # Check dependencies
        for dep in self.depends_on:
            if not ctx.is_step_complete(dep):
                return False
            if ctx.is_step_failed(dep):
                return False

        # Check when condition
        if self.when is not None and not self.when(ctx):
            return False

        # Check unless condition
        if self.unless is not None and self.unless(ctx):
            return False

        return True

    def with_retry(
        self,
        max_retries: int = 3,
        strategy: RetryStrategy = RetryStrategy.EXPONENTIAL,
        base_delay: float = 1.0,
    ) -> StepDefinition:
        """Fluent builder: Configure retry."""
        self.retry = RetryConfig(
            max_retries=max_retries, strategy=strategy, base_delay_seconds=base_delay
        )
        return self

    def with_timeout(self, seconds: float) -> StepDefinition:
        """Fluent builder: Set timeout."""
        _validate_timeout_seconds(seconds)
        self.timeout_seconds = seconds
        return self

    def with_dependency(self, *step_names: str) -> StepDefinition:
        """Fluent builder: Add dependencies."""
        self.depends_on.extend(step_names)
        return self

    def with_input(self, **mapping: str) -> StepDefinition:
        """Fluent builder: Map context variables to step inputs."""
        self.input_mapping.update(mapping)
        return self

    def with_output(self, **mapping: str) -> StepDefinition:
        """Fluent builder: Map step outputs to context variables."""
        self.output_mapping.update(mapping)
        return self

    def with_pre_hook(self, hook: HookFunction) -> StepDefinition:
        """Fluent builder: Add pre-execution hook."""
        self.pre_hooks.append(hook)
        return self

    def with_post_hook(self, hook: HookFunction) -> StepDefinition:
        """Fluent builder: Add post-execution hook."""
        self.post_hooks.append(hook)
        return self

    def with_verify(self, policy: VerificationPolicy) -> StepDefinition:
        """Fluent builder: Set verification policy for self-correction loops."""
        self.verify = policy
        return self


def step(
    name: str,
    description: str = "",
    tier: ModelTier = ModelTier.TIER_0,
    timeout: float | None = None,
    depends_on: list[str] | None = None,
    retry: RetryConfig | None = None,
) -> Callable[[StepFunction], StepDefinition]:
    """Decorator to define a step from an async function."""

    def decorator(func: StepFunction) -> StepDefinition:
        return StepDefinition(
            name=name,
            description=description or func.__doc__ or "",
            func=func,
            tier=tier,
            timeout_seconds=timeout,
            depends_on=depends_on or [],
            retry=retry or RetryConfig(),
        )

    return decorator


class _AttemptOutcome(Enum):
    """Control-flow directive returned by a single execution attempt.

    Lets attempt-handling helpers steer the retry loop in :meth:`StepExecutor.execute`
    without owning ``continue``/``break``/``return`` themselves:

    - ``RETRY``  -> re-run the loop body (``continue``).
    - ``BREAK``  -> leave the loop, then fall through to ``result.mark_complete``.
    - ``RETURN`` -> return ``result`` immediately, skipping ``mark_complete``.
    """

    RETRY = "retry"
    BREAK = "break"
    RETURN = "return"


class StepExecutor:
    """Executes StepDefinition instances with full lifecycle management."""

    def __init__(self) -> None:
        # Keyed by (run_id, step_name): one StepExecutor is shared by concurrent
        # runs, so a bare step name would let same-named steps collide.
        self._running_tasks: dict[tuple[str, str], asyncio.Task[dict[str, Any]]] = {}

    async def execute(
        self, step_def: StepDefinition, ctx: ExecutionContext
    ) -> StepResult:
        """Execute a step through the full lifecycle pipeline."""
        result = StepResult(
            step_name=step_def.name,
            status=StepStatus.PENDING,
            tier=(
                step_def.tier.value
                if isinstance(step_def.tier, ModelTier)
                else step_def.tier
            ),
        )

        # Check conditions
        if not step_def.should_run(ctx):
            result.status = StepStatus.SKIPPED
            result.metadata["skip_reason"] = "conditions not met"
            return result

        # Validate function exists
        if step_def.func is None:
            result.status = StepStatus.FAILED
            result.error = "No function defined for step"
            return result

        # Mark step as running
        result.status = StepStatus.RUNNING
        await ctx.mark_step_start(step_def.name)

        # Run pre-hooks
        if not await self._run_pre_hooks(step_def, ctx, result):
            return result

        # Prepare inputs
        try:
            child_ctx = await self._prepare_inputs(step_def, ctx, result)
        except ArtifactContractError as error:
            await self._fail_input_contract(step_def, ctx, result, error)
            return result

        # Execute with retry
        attempt = 0

        while attempt <= step_def.retry.max_retries:
            attempt += 1
            result.retry_count = attempt - 1

            outcome = await self._run_attempt(step_def, ctx, child_ctx, result, attempt)
            if outcome is _AttemptOutcome.RETRY:
                # A loop_until refinement round (status left RUNNING by
                # _should_loop_again) is distinct from an error retry (status
                # RETRYING set by _handle_exception):
                #   * re-resolve inputs so feedback the step just produced —
                #     e.g. coalesce() over its own prior outputs — flows into
                #     the next round instead of going stale; and
                #   * don't spend the error-retry budget on it, so loop_max
                #     (not retry.max_retries) bounds the number of rounds.
                if step_def.loop_until and result.status == StepStatus.RUNNING:
                    try:
                        child_ctx = await self._prepare_inputs(step_def, ctx, result)
                    except ArtifactContractError as error:
                        await self._fail_input_contract(
                            step_def,
                            ctx,
                            result,
                            error,
                        )
                        return result
                    attempt -= 1
                continue  # re-run the step body
            if outcome is _AttemptOutcome.RETURN:
                return result  # verification gate aborted; skip mark_complete
            break

        result.mark_complete(result.status == StepStatus.SUCCESS, result.error)
        return result

    async def _run_attempt(
        self,
        step_def: StepDefinition,
        ctx: ExecutionContext,
        child_ctx: ExecutionContext,
        result: StepResult,
        attempt: int,
    ) -> _AttemptOutcome:
        """Run one attempt of the step body and report how the loop should proceed."""
        # func is guaranteed non-None by execute()'s None-guard before the retry loop.
        func = step_def.func
        assert func is not None
        from .tool_recording import recording_step

        deadline: asyncio.Timeout | None = None
        try:
            timeout = step_def.timeout_seconds
            with recording_step(step_def.name):
                if timeout is not None:
                    async with asyncio.timeout(timeout) as deadline:
                        output = await self._execute_with_timeout(
                            func, child_ctx, step_def.name
                        )
                    if deadline.expired():
                        # The function suppressed the cancellation and returned, so
                        # asyncio.timeout raised nothing. It still ran past its
                        # deadline: that is a timeout, not a success.
                        raise TimeoutError
                else:
                    output = await self._execute_with_timeout(
                        func, child_ctx, step_def.name
                    )
            return await self._handle_success(step_def, ctx, result, output)
        except asyncio.CancelledError:
            return await self._handle_cancelled(step_def, ctx, result)
        except TimeoutError:
            return await self._handle_timeout(step_def, ctx, result)
        except Exception as e:
            if deadline is not None and deadline.expired():
                # Raised while unwinding from the deadline's cancellation.
                # Timeouts do not retry, whatever the function raised.
                return await self._handle_timeout(step_def, ctx, result)
            if (
                isinstance(e, ArtifactContractError)
                and result.output_data.get("status") != LLM_UNAVAILABLE_STATUS
            ):
                child_ctx.metadata[REJECTED_ANSWER_KEY] = describe_rejection(
                    item.as_dict() for item in e.diagnostics
                )
            return await self._handle_exception(step_def, ctx, result, e, attempt)

    async def _handle_success(
        self,
        step_def: StepDefinition,
        ctx: ExecutionContext,
        result: StepResult,
        output: dict[str, Any] | None,
    ) -> _AttemptOutcome:
        """Finalize a successful execution: map outputs, run hooks, gate, and loop."""
        result.output_data = output or {}

        self._extract_meta(result)
        self._salvage_review_report(step_def, result)
        self._normalize_review_report(result)
        result.output_data = validate_and_normalize_artifacts(
            result.output_data,
            enforced_contracts(step_def.output_contracts),
        )
        missing = self._missing_tier0_outputs(step_def, result)
        if missing:
            return await self._handle_missing_outputs(step_def, ctx, result, missing)
        result.error = None
        result.error_type = None
        result.metadata.pop("contract_diagnostics", None)
        result.status = StepStatus.SUCCESS
        await self._map_outputs(step_def, ctx, result)
        await self._store_step_view(step_def, ctx, result)

        # Run post-hooks
        for hook in step_def.post_hooks:
            await hook(ctx, step_def)

        # Run verification gate if configured
        if not await self._run_verification_gate(step_def, ctx, result):
            return _AttemptOutcome.RETURN

        # Loop-until logic (R5): re-execute until condition is satisfied
        if self._should_loop_again(step_def, ctx, result):
            return _AttemptOutcome.RETRY

        await ctx.mark_step_complete(step_def.name)
        return _AttemptOutcome.BREAK

    @staticmethod
    def _missing_tier0_outputs(
        step_def: StepDefinition,
        result: StepResult,
    ) -> list[str]:
        """Return declared outputs a deterministic (tier-0) step did not produce.

        Tier-0 steps run fixed code, so a declared output key they never
        return is a wiring error in the workflow definition. Left alone it
        resolves to null and downstream steps run on missing data. An output
        whose contract is ``required: false`` may be absent, as contract
        validation already allows.
        """
        if step_def.tier != ModelTier.TIER_0 or step_def.func is None:
            return []
        optional = {
            name
            for name, contract in step_def.output_contracts.items()
            if not contract.required
        }
        return [
            key
            for key in step_def.output_mapping
            if key not in result.output_data and key not in optional
        ]

    async def _handle_missing_outputs(
        self,
        step_def: StepDefinition,
        ctx: ExecutionContext,
        result: StepResult,
        missing: list[str],
    ) -> _AttemptOutcome:
        """Fail a tier-0 step that did not produce its declared outputs."""
        produced = sorted(k for k in result.output_data if not k.startswith("_"))
        result.status = StepStatus.FAILED
        result.error = (
            f"Step '{step_def.name}' declares output(s) {missing} but produced "
            f"{produced}; check the step's outputs mapping in the workflow"
        )
        result.error_type = "MissingStepOutputError"
        await self._store_step_view(step_def, ctx, result)
        await self._run_error_hooks(step_def, ctx)
        await ctx.mark_step_failed(step_def.name, result.error)
        return _AttemptOutcome.BREAK

    async def _handle_cancelled(
        self,
        step_def: StepDefinition,
        ctx: ExecutionContext,
        result: StepResult,
    ) -> _AttemptOutcome:
        """Record a cancelled step as a FAILED result instead of re-raising.

        NOTE: SonarQube python:S7497 suggests re-raising CancelledError.
        We intentionally do NOT here: a cancelled step is converted into a
        recorded FAILED StepResult so WorkflowExecutor can report per-step
        status (e.g. on global timeout). Re-raising would drop this step's
        result from result.steps and break global-timeout semantics
        (see tests/test_engine.py::test_global_timeout).
        """
        result.status = StepStatus.FAILED
        result.error = "Step was cancelled"
        result.error_type = "CancelledError"
        await ctx.mark_step_failed(step_def.name, result.error)
        return _AttemptOutcome.BREAK

    async def _handle_timeout(
        self,
        step_def: StepDefinition,
        ctx: ExecutionContext,
        result: StepResult,
    ) -> _AttemptOutcome:
        """Record a timed-out step as a FAILED result (timeouts do not retry)."""
        result.status = StepStatus.FAILED
        result.error = f"Step timed out after {step_def.timeout_seconds}s"
        result.error_type = "TimeoutError"

        # Timeout typically shouldn't retry
        await ctx.mark_step_failed(step_def.name, result.error)
        return _AttemptOutcome.BREAK

    async def _handle_exception(
        self,
        step_def: StepDefinition,
        ctx: ExecutionContext,
        result: StepResult,
        error: Exception,
        attempt: int,
    ) -> _AttemptOutcome:
        """Handle a step failure: retry if eligible, else run error hooks and fail."""
        result.error = str(error)
        result.error_type = type(error).__name__
        # Kept when a later attempt succeeds, so the run log says why it took
        # more than one.
        result.metadata.setdefault("attempt_errors", []).append(
            {
                "attempt": attempt,
                "error": result.error,
                "error_type": result.error_type,
            }
        )
        if isinstance(error, ArtifactContractError):
            result.output_data = {}
            result.metadata["contract_diagnostics"] = [
                item.as_dict() for item in error.diagnostics
            ]

        # Check if should retry
        if attempt <= step_def.retry.max_retries and step_def.retry.should_retry(error):
            result.status = StepStatus.RETRYING
            delay = step_def.retry.get_delay(attempt)
            result.metadata[f"retry_{attempt}_delay"] = delay
            await asyncio.sleep(delay)
            return _AttemptOutcome.RETRY

        await self._run_error_hooks(step_def, ctx)

        result.status = StepStatus.FAILED
        await ctx.mark_step_failed(step_def.name, result.error)
        return _AttemptOutcome.BREAK

    async def _fail_input_contract(
        self,
        step_def: StepDefinition,
        ctx: ExecutionContext,
        result: StepResult,
        error: ArtifactContractError,
    ) -> None:
        """Fail before invocation or during loop refresh with diagnostics."""
        result.error_type = type(error).__name__
        result.output_data = {}
        result.metadata["contract_diagnostics"] = [
            item.as_dict() for item in error.diagnostics
        ]
        await self._run_error_hooks(step_def, ctx)
        result.mark_complete(False, str(error))
        await ctx.mark_step_failed(step_def.name, str(error))

    @staticmethod
    async def _run_error_hooks(
        step_def: StepDefinition,
        ctx: ExecutionContext,
    ) -> None:
        """Run error hooks, swallowing any hook failures."""
        for hook in step_def.error_hooks:
            try:
                await hook(ctx, step_def)
            except Exception as exc:
                logger.debug("Error hook %r failed (ignored): %s", hook, exc)

    async def _run_pre_hooks(
        self,
        step_def: StepDefinition,
        ctx: ExecutionContext,
        result: StepResult,
    ) -> bool:
        """Run pre-hooks; return False (and mark failure) if any hook fails."""
        try:
            for hook in step_def.pre_hooks:
                await hook(ctx, step_def)
        except Exception as e:
            result.status = StepStatus.FAILED
            result.error = f"Pre-hook failed: {e}"
            await ctx.mark_step_failed(step_def.name, result.error)
            return False
        return True

    async def _prepare_inputs(
        self,
        step_def: StepDefinition,
        ctx: ExecutionContext,
        result: StepResult,
    ) -> ExecutionContext:
        """Resolve input mappings into a child context and record input_data."""
        child_ctx = ctx.child(step_def.name)
        mapped_inputs: dict[str, Any] = {}
        null_inputs: dict[str, Any] = {}
        for step_input, ctx_var in step_def.input_mapping.items():
            mapped_inputs[step_input] = self._resolve_input_mapping_value(ctx, ctx_var)
        result.input_data = mapped_inputs

        validated_inputs = validate_and_normalize_artifacts(
            mapped_inputs,
            enforced_contracts(step_def.input_contracts),
        )
        if validated_inputs != mapped_inputs:
            result.input_data = validated_inputs
        # Populate the child context (and the null-input warning below) only
        # from the validated inputs: an alias normalized away by a contract
        # must never become visible to the step (native steps build prompts
        # from ctx.all_variables()), and a None canonical successfully
        # resolved via an alias is not a null input.
        for step_input, value in validated_inputs.items():
            await child_ctx.set(step_input, value)
            if value is None:
                null_inputs[step_input] = step_def.input_mapping.get(step_input)
        # A normalized-away alias may also exist in the parent scope under
        # the same name (legacy checkpoint keys); mask it so the merged
        # variable view the step sees stays canonical-only.
        for dropped in mapped_inputs.keys() - validated_inputs.keys():
            await child_ctx.mask_inherited(dropped)

        if null_inputs:
            logger.warning(
                "Step %s will run with null input(s) %s (source mapping: %s); "
                "the step will receive missing data for these keys",
                step_def.name,
                list(null_inputs.keys()),
                null_inputs,
            )

        return child_ctx

    @staticmethod
    def _extract_meta(result: StepResult) -> None:
        """Extract _meta injected by LLM step for model tracking."""
        meta = result.output_data.pop("_meta", None)
        if isinstance(meta, dict):
            result.model_used = meta.get("model_used")
            if meta.get("tokens_used"):
                result.metadata["tokens_used"] = meta["tokens_used"]

    @staticmethod
    def _salvage_review_report(step_def: StepDefinition, result: StepResult) -> None:
        """Salvage review_report from raw_response when reviewer output is text.

        Reviewer outputs sometimes arrive as raw_response (e.g. fenced/truncated
        JSON).  Ensures gating conditions can still evaluate
        ``${steps.<review>.outputs.review_report.overall_status}``.
        """
        if (
            "review_report" not in step_def.output_mapping
            and not step_def.name.startswith("review")
        ) or "review_report" in result.output_data:
            return

        raw_text = str(result.output_data.get("raw_response", ""))
        status_match = re.search(
            # Allow spaces so multi-word variants survive (e.g.
            # "APPROVED WITH NOTES", "CONDITIONAL APPROVAL") before
            # ReviewStatus.normalize() maps them.
            r'"?overall_status"?\s*[:=]\s*"?([A-Za-z_ \-]+)"?',
            raw_text,
            flags=re.IGNORECASE,
        )
        approved_match = re.search(
            r'"?approved"?\s*[:=]\s*(true|false)',
            raw_text,
            flags=re.IGNORECASE,
        )

        if status_match:
            raw_status = status_match.group(1).strip()
        elif approved_match:
            raw_status = (
                "APPROVED" if approved_match.group(1).lower() == "true" else None
            )
        else:
            raw_status = None  # normalize() defaults to NEEDS_FIXES

        result.output_data["review_report"] = {
            "overall_status": ReviewStatus.normalize(raw_status).value
        }

    @staticmethod
    def _normalize_review_report(result: StepResult) -> None:
        """Normalize review_report.overall_status when it IS present."""
        if isinstance(result.output_data.get("review_report"), dict):
            rr = result.output_data["review_report"]
            if "overall_status" in rr:
                rr["overall_status"] = ReviewStatus.normalize(
                    rr["overall_status"]
                ).value

    @staticmethod
    async def _map_outputs(
        step_def: StepDefinition,
        ctx: ExecutionContext,
        result: StepResult,
    ) -> None:
        """Map declared step outputs into context variables."""
        for step_output, ctx_var in step_def.output_mapping.items():
            if step_output in result.output_data:
                await ctx.set(ctx_var, result.output_data[step_output])

    @staticmethod
    async def _store_step_view(
        step_def: StepDefinition,
        ctx: ExecutionContext,
        result: StepResult,
    ) -> None:
        """Store step result in context for expression resolution.

        This enables ``${steps.<name>.outputs.<key>}`` in when conditions.
        """
        step_view: dict[str, Any] = {
            "status": result.status.value,
            "outputs": result.output_data,
        }
        # Store under a shared nested "steps" namespace so expressions like
        # ${steps.review_code.outputs.foo} resolve correctly. The read-modify-write
        # is held under one lock so concurrent steps (max_concurrency > 1) don't
        # lose each other's entries.
        await ctx.merge_step_view(step_def.name, step_view)

    async def _run_verification_gate(
        self,
        step_def: StepDefinition,
        ctx: ExecutionContext,
        result: StepResult,
    ) -> bool:
        """Run the verification gate if configured.

        Returns False when a blocking verification failure should abort
        the step (result already marked FAILED); True otherwise.
        """
        if step_def.verify is None or not step_def.verify.enabled:
            return True

        from .verification import (
            VerificationGate,
        )
        from .verification import VerificationStatus as VStatus

        gate = VerificationGate()
        v_status, failing = await gate.run_checks(
            step_def.verify.verification_commands,
            stop_on_first_failure=step_def.verify.stop_on_first_failure,
        )
        result.metadata["verification_status"] = v_status.value
        if failing:
            result.metadata["verification_failing_checks"] = list(failing)
        if v_status != VStatus.PASSED:
            strategy = step_def.verify.escalation_strategy
            if strategy == "block":
                result.status = StepStatus.FAILED
                result.error = f"Verification failed: {', '.join(failing)}"
                await ctx.mark_step_failed(step_def.name, result.error)
                return False
            # "report" and "ask" just log and continue
            logger.warning(
                "Verification failed for step %r (strategy=%s): %s",
                step_def.name,
                strategy,
                ", ".join(failing),
            )
        return True

    @staticmethod
    def _resolve_loop_max(step_def: StepDefinition, ctx: ExecutionContext) -> int:
        """Resolve the loop-iteration budget, deferring to a runtime expression.

        The loader converts an expression-valued ``loop_max`` (e.g.
        ``${inputs.max_review_rounds}`` in ``iterative_review.yaml``) to the
        sentinel ``0`` and stores the real expression in
        ``metadata["loop_max_expr"]``.  Resolve it here so the native engine
        bounds iteration the same way the LangGraph path does (see
        ``langchain.graph_wiring.resolve_loop_max``), falling back to the
        parsed default when the expression is absent, fails to resolve, or does
        not yield an int.
        """
        loop_max_expr = step_def.metadata.get("loop_max_expr")
        if isinstance(loop_max_expr, str) and loop_max_expr:
            from .expressions import ExpressionEvaluator

            evaluator = ExpressionEvaluator(ctx, {})
            match = evaluator.VARIABLE_PATTERN.fullmatch(loop_max_expr.strip())
            resolved: Any = (
                evaluator.resolve_variable(match.group(1).strip())
                if match
                else loop_max_expr
            )
            try:
                return max(1, int(resolved))
            except (TypeError, ValueError):
                logger.warning(
                    "Step %s loop_max expression %r did not resolve to an "
                    "integer; using parsed fallback %s.",
                    step_def.name,
                    loop_max_expr,
                    step_def.loop_max,
                )
        return max(1, step_def.loop_max or 3)

    @staticmethod
    def _should_loop_again(
        step_def: StepDefinition,
        ctx: ExecutionContext,
        result: StepResult,
    ) -> bool:
        """Loop-until logic (R5): re-execute until condition is satisfied.

        Returns True when the step body should re-run (loop condition
        not yet satisfied and iteration budget remains).
        """
        if not step_def.loop_until:
            return False

        loop_iteration = result.metadata.get("loop_iteration", 1)
        if loop_iteration < StepExecutor._resolve_loop_max(step_def, ctx):
            from .expressions import ExpressionEvaluator

            satisfied = ExpressionEvaluator(ctx, {}).evaluate(step_def.loop_until)
            if not satisfied:
                result.metadata["loop_iteration"] = loop_iteration + 1
                result.status = StepStatus.RUNNING
                result.retry_count = 0
                return True

        result.metadata.setdefault("loop_iteration", loop_iteration)
        return False

    async def _execute_with_timeout(
        self,
        func: StepFunction,
        ctx: ExecutionContext,
        step_name: str,
    ) -> dict[str, Any]:
        """Execute func with task tracking.

        The timeout scope is owned by the caller (see :meth:`_run_attempt`), which
        wraps this call in an ``asyncio.timeout`` context manager when a timeout is
        configured.
        """
        key = (ctx.run_id, step_name)
        task = asyncio.create_task(func(ctx))
        self._running_tasks[key] = task

        try:
            return await task
        finally:
            if self._running_tasks.get(key) is task:
                del self._running_tasks[key]

    async def cancel(self, step_name: str, run_id: str | None = None) -> bool:
        """Cancel running steps named ``step_name`` (True if any was cancelled).

        With ``run_id`` only that run's step is cancelled; without it every
        run's step of that name is.
        """
        cancelled = False
        for (task_run_id, name), task in list(self._running_tasks.items()):
            if name != step_name or (run_id is not None and task_run_id != run_id):
                continue
            if not task.done():
                task.cancel()
                cancelled = True
        return cancelled

    async def cancel_all(self, run_id: str | None = None) -> int:
        """Cancel running steps (returns count of cancelled tasks).

        With ``run_id`` only that run's steps are cancelled; without it every
        run sharing this executor is.
        """
        count = 0
        # Snapshot: cancelled tasks' finally blocks mutate _running_tasks.
        for (task_run_id, _name), task in list(self._running_tasks.items()):
            if run_id is not None and task_run_id != run_id:
                continue
            if not task.done():
                task.cancel()
                count += 1
        return count

    @staticmethod
    def _resolve_input_mapping_value(ctx: ExecutionContext, mapping_value: Any) -> Any:
        """Resolve input mapping value from context or expression.

        A top-level plain string names a context variable. Inside a map or
        list only ``${...}`` strings resolve; any other value is literal, as it
        is on the LangChain engine.
        """
        if isinstance(mapping_value, str) and not _is_expression(mapping_value):
            return ctx.get_sync(mapping_value)
        return _resolve_expressions(ctx, mapping_value)


def _is_expression(value: str) -> bool:
    """Whether the whole string is one ``${...}`` expression."""
    text = value.strip()
    return text.startswith("${") and text.endswith("}")


def _resolve_expressions(ctx: ExecutionContext, value: Any) -> Any:
    """Resolve every ``${...}`` string in ``value``, at any depth."""
    if isinstance(value, dict):
        return {key: _resolve_expressions(ctx, item) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve_expressions(ctx, item) for item in value]
    if not isinstance(value, str) or not _is_expression(value):
        return value

    from .expressions import ExpressionEvaluator

    return ExpressionEvaluator(ctx).resolve_variable(value.strip()[2:-1].strip())


# Convenience function for simple step execution
async def run_step(
    step_def: StepDefinition, ctx: ExecutionContext | None = None
) -> StepResult:
    """Run a single step with optional context."""
    from .context import get_context

    if ctx is None:
        ctx = get_context()

    executor = StepExecutor()
    return await executor.execute(step_def, ctx)
