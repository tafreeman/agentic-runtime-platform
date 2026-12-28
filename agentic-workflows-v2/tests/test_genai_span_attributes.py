"""The standard OpenTelemetry GenAI names on the engine's spans.

Runs the real native engine and trace adapter against an in-memory exporter.
"""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("opentelemetry.sdk.trace")

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from agentic_v2.engine import agent_resolver
from agentic_v2.engine.context import ExecutionContext
from agentic_v2.engine.dag import DAG
from agentic_v2.engine.dag_executor import DAGExecutor
from agentic_v2.engine.step import StepDefinition
from agentic_v2.integrations import otel
from agentic_v2.integrations.tracing import OtelTraceAdapter


@pytest.fixture
def exporter(monkeypatch: pytest.MonkeyPatch) -> InMemorySpanExporter:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setenv("AGENTIC_TRACING", "1")
    monkeypatch.setattr(otel, "_tracer_instance", provider.get_tracer("test"))
    return exporter


def _attributes(exporter: InMemorySpanExporter, span_name: str) -> dict[str, Any]:
    # A failed step is tried again, so the same span can appear more than once.
    spans = [s for s in exporter.get_finished_spans() if s.name == span_name]
    return dict(spans[0].attributes)


async def _run_agent_step(monkeypatch: pytest.MonkeyPatch, step: Any) -> None:
    monkeypatch.setattr(agent_resolver, "_execute_llm_step", step)
    dag = DAG(name="review")
    metadata = {"agent": "tier2_reviewer"}
    definition = StepDefinition(name="read", description="Read it", metadata=metadata)
    dag.add(agent_resolver.resolve_agent(definition))
    ctx = ExecutionContext()
    await ctx.set("text", "SECRET INPUT")
    await DAGExecutor().execute(dag, ctx=ctx)


async def test_a_native_run_names_the_workflow_and_the_agent(
    exporter: InMemorySpanExporter, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def answer(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"answer": "SECRET OUTPUT"}

    await _run_agent_step(monkeypatch, answer)
    assert _attributes(exporter, "engine.execute") == {
        "gen_ai.operation.name": "invoke_workflow",
        "gen_ai.workflow.name": "review",
        "workflow.name": "review",
    }
    assert _attributes(exporter, "agent.tier2_reviewer") == {
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.agent.name": "tier2_reviewer",
    }


@pytest.mark.parametrize("sensitive", [False, True])
async def test_a_failed_agent_names_the_error_type(
    sensitive: bool, exporter: InMemorySpanExporter, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise ValueError("SECRET OUTPUT")

    monkeypatch.setenv("AGENTIC_TRACE_SENSITIVE", "1" if sensitive else "0")
    await _run_agent_step(monkeypatch, fail)
    span = _attributes(exporter, "agent.tier2_reviewer")
    assert span["error.type"] == "ValueError"
    # An error message can quote model output, so it needs the same opt-in.
    spans = [s for s in exporter.get_finished_spans() if s.name.startswith("agent.")]
    assert not any(s.status.is_ok for s in spans)
    assert ("SECRET" in "".join(s.to_json() for s in spans)) is sensitive


def test_a_langgraph_run_names_the_workflow(exporter: InMemorySpanExporter) -> None:
    adapter = OtelTraceAdapter(tracer=otel.get_tracer())
    adapter.emit_workflow_start("review", "run-1", {"text": "SECRET INPUT"})
    adapter.emit_workflow_end("review", "run-1", "success", {})
    span = _attributes(exporter, "workflow_start")
    assert span["gen_ai.operation.name"] == "invoke_workflow"
    assert span["gen_ai.workflow.name"] == "review"
    assert "SECRET" not in str(span)
