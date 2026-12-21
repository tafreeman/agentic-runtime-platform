"""Step inputs written as a list or map resolve every expression inside them.

The native engine used to resolve only whole-string ``${...}`` inputs, so a
step that takes a map (``challenge_analysis`` in ``app_improvement_review``)
got the expression text instead of the earlier steps' findings.
"""

from __future__ import annotations

from typing import Any

from agentic_v2.engine import ExecutionContext, StepDefinition, StepExecutor


async def _run_consumer(finding: str, **inputs: Any) -> dict[str, Any]:
    """Run a producer returning ``finding``, then a step with ``inputs``."""
    ctx = ExecutionContext(workflow_id="nested-inputs")
    executor = StepExecutor()

    async def produce(_ctx: ExecutionContext) -> dict[str, Any]:
        return {"finding": finding}

    seen: dict[str, Any] = {}

    async def consume(child: ExecutionContext) -> dict[str, Any]:
        seen.update({name: await child.get(name) for name in inputs})
        return {}

    await executor.execute(
        StepDefinition(name="lens", func=produce).with_output(finding="finding"), ctx
    )
    result = await executor.execute(
        StepDefinition(name="judge", func=consume).with_input(**inputs), ctx
    )
    assert result.is_success
    assert result.input_data == seen
    return seen


async def test_map_and_list_inputs_resolve_at_every_depth() -> None:
    ref = "${steps.lens.outputs.finding}"
    seen = await _run_consumer(
        "slow query",
        lens_findings={"architecture": ref, "all": [ref, {"again": ref}], "limit": 3},
    )

    assert seen["lens_findings"] == {
        "architecture": "slow query",
        "all": ["slow query", {"again": "slow query"}],
        "limit": 3,
    }


async def test_plain_text_inside_a_map_stays_text() -> None:
    seen = await _run_consumer("x", settings={"mode": "finding"})

    assert seen["settings"] == {"mode": "finding"}


async def test_step_output_that_looks_like_an_expression_is_not_evaluated() -> None:
    from agentic_v2.engine.agent_resolver import TIER0_REGISTRY

    ctx = ExecutionContext(workflow_id="nested-inputs")
    await ctx.set("secret", "leaked")
    executor = StepExecutor()

    async def produce(_ctx: ExecutionContext) -> dict[str, Any]:
        return {"verdict": "${ctx.secret}"}

    await executor.execute(
        StepDefinition(name="reviewer", func=produce).with_output(verdict="verdict"),
        ctx,
    )
    result = await executor.execute(
        StepDefinition(name="vote", func=TIER0_REGISTRY["tier0_consensus"]).with_input(
            samples=["${steps.reviewer.outputs.verdict}"]
        ),
        ctx,
    )

    assert result.output_data["winner"] == "${ctx.secret}"
