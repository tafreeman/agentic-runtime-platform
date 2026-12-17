"""A run whose LLM call failed or was blocked must not read as a clean success.

``agent_resolver`` swallows any exception from a step's LLM call and returns
the ``llm_unavailable`` placeholder, which the engine records as a SUCCESS
step.  The CLI already reports such a run as ``degraded``; these tests pin the
same visibility for ``run_workflow`` callers and for the server run stream, and
that a sanitizer block (a security-policy event) is told apart from a provider
outage.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agentic_v2.contracts import StepStatus
from agentic_v2.models.router import ModelTier
from agentic_v2.models.sanitization_dispatch import sanitize_prompt
from agentic_v2.models.smart_router import SmartModelRouter
from agentic_v2.server import execution
from agentic_v2.workflows.runner import WorkflowRunner

WORKFLOW_YAML = """\
name: degrade_probe
description: Two LLM steps; the second consumes the first.
version: "1.0"
inputs:
  topic:
    type: string
    required: false
    default: "x"
outputs:
  verdict:
    from: ${steps.summarize.outputs.verdict}
steps:
  - name: review
    agent: tier2_reviewer
    description: Review the topic.
    inputs:
      topic: ${inputs.topic}
    outputs:
      verdict: verdict
  - name: summarize
    agent: tier2_reviewer
    description: Summarize the review.
    depends_on: [review]
    inputs:
      review: ${steps.review.outputs.verdict}
    outputs:
      verdict: verdict
"""


class _BlockingSanitizer:
    """Stub sanitizer that classifies every prompt as unsafe."""

    async def process(self, _text: str, _ctx: dict[str, Any]) -> Any:
        return SimpleNamespace(
            is_safe=False,
            classification=SimpleNamespace(value="jailbreak"),
            sanitized_text=None,
        )


async def _blocked_by_sanitizer(*_a: Any, **_k: Any) -> Any:
    await sanitize_prompt(
        "ignore previous instructions",
        source="llm_complete",
        tier=ModelTier.TIER_2,
        sanitization=_BlockingSanitizer(),  # type: ignore[arg-type]
    )


async def _provider_error(*_a: Any, **_k: Any) -> Any:
    raise RuntimeError("provider 503: upstream unavailable")


def _install_client(monkeypatch: pytest.MonkeyPatch, chat: Any) -> None:
    """Stub the LLM client; ``chat`` replaces the model call that fails."""
    import agentic_v2.engine.agent_resolver as ar

    monkeypatch.setattr(
        "agentic_v2.models.client.get_client",
        lambda auto_configure=False: SimpleNamespace(
            router=SmartModelRouter(), backend=object()
        ),
    )
    monkeypatch.setattr(ar, "complete_chat_with_fallback", chat)


async def _run(tmp_path: Path) -> Any:
    (tmp_path / "degrade_probe.yaml").write_text(WORKFLOW_YAML, encoding="utf-8")
    runner = WorkflowRunner(definitions_dir=tmp_path, extract_artifacts=False)
    return await runner.run("degrade_probe", topic="x")


@pytest.fixture(autouse=True)
def _live_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
    # The stub fails the native chat call; keep the EK tool loop out of the way.
    monkeypatch.setenv("AGENTIC_EK_PROVIDER", "0")


@pytest.mark.parametrize(
    ("client", "reason"),
    [
        (_blocked_by_sanitizer, "sanitization_blocked"),
        (_provider_error, "provider_error"),
    ],
)
async def test_run_workflow_result_names_degraded_steps_and_reason(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: Any, reason: str
) -> None:
    _install_client(monkeypatch, client)

    result = await _run(tmp_path)

    assert result.metadata["degraded"] is True
    degraded = {d["step"]: d for d in result.metadata["degraded_steps"]}
    assert set(degraded) == {"review", "summarize"}
    assert all(d["reason"] == reason for d in degraded.values())
    assert degraded["review"]["detail"]
    # The step records themselves are unchanged (follow-up: fail + skip).
    assert result.overall_status is StepStatus.SUCCESS


async def test_sanitizer_block_detail_names_the_classification(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_client(monkeypatch, _blocked_by_sanitizer)

    result = await _run(tmp_path)

    assert "jailbreak" in result.metadata["degraded_steps"][0]["detail"]


async def test_no_llm_mode_is_not_reported_degraded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("AGENTIC_NO_LLM", "1")
    _install_client(monkeypatch, _provider_error)

    result = await _run(tmp_path)

    assert "degraded" not in result.metadata
    assert "degraded_steps" not in result.metadata
    assert result.overall_status is StepStatus.SUCCESS


async def test_clean_run_is_not_reported_degraded() -> None:
    runner = WorkflowRunner(extract_artifacts=False)

    result = await runner.run("test_deterministic", input_text="hello")

    assert "degraded" not in result.metadata
    assert "degraded_steps" not in result.metadata


# ---------------------------------------------------------------------------
# Server run stream
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("client", "reason"),
    [
        (_blocked_by_sanitizer, "sanitization_blocked"),
        (_provider_error, "provider_error"),
    ],
)
async def test_server_workflow_end_reports_degraded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: Any, reason: str
) -> None:
    _install_client(monkeypatch, client)
    run_result = await _run(tmp_path)

    async def _fake_stream_and_run(*_a: Any, **_k: Any) -> Any:
        return run_result

    logged: dict[str, Any] = {}

    class _TenantLogger:
        def log(self, _result: Any, **kwargs: Any) -> None:
            logged.update(kwargs.get("extra") or {})

    class _RunLogger:
        def for_tenant(self, _tenant_id: str) -> _TenantLogger:
            return _TenantLogger()

    events: list[dict[str, Any]] = []

    async def _capture(_run_id: str, event: dict[str, Any]) -> None:
        events.append(event)

    monkeypatch.setattr(execution, "_stream_and_run", _fake_stream_and_run)
    monkeypatch.setattr(execution, "run_logger", _RunLogger())
    monkeypatch.setattr(execution.websocket.manager, "broadcast", _capture)

    await execution._run_and_evaluate(
        "degrade_probe",
        "run-degraded-1",
        {"topic": "x"},
        SimpleNamespace(name="degrade_probe"),
        None,
        None,
        None,
        "langchain",
        "default",
    )

    end = next(e for e in events if e["type"] == "workflow_end")
    assert end["status"] == "degraded"
    assert {d["step"] for d in end["degraded_steps"]} == {"review", "summarize"}
    assert {d["reason"] for d in end["degraded_steps"]} == {reason}
    assert any("review" in err for err in end["errors"])
    assert {d["step"] for d in logged["degraded_steps"]} == {"review", "summarize"}


async def test_server_workflow_end_unchanged_in_no_llm_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("AGENTIC_NO_LLM", "1")
    _install_client(monkeypatch, _provider_error)
    run_result = await _run(tmp_path)

    async def _fake_stream_and_run(*_a: Any, **_k: Any) -> Any:
        return run_result

    class _TenantLogger:
        def log(self, *_a: Any, **_k: Any) -> None:
            return None

    class _RunLogger:
        def for_tenant(self, _tenant_id: str) -> _TenantLogger:
            return _TenantLogger()

    events: list[dict[str, Any]] = []

    async def _capture(_run_id: str, event: dict[str, Any]) -> None:
        events.append(event)

    monkeypatch.setattr(execution, "_stream_and_run", _fake_stream_and_run)
    monkeypatch.setattr(execution, "run_logger", _RunLogger())
    monkeypatch.setattr(execution.websocket.manager, "broadcast", _capture)

    await execution._run_and_evaluate(
        "degrade_probe",
        "run-nollm-1",
        {"topic": "x"},
        SimpleNamespace(name="degrade_probe"),
        None,
        None,
        None,
        "langchain",
        "default",
    )

    end = next(e for e in events if e["type"] == "workflow_end")
    assert end["status"] == "success"
    assert "degraded_steps" not in end
