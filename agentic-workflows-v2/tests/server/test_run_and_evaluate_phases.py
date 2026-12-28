"""Characterization tests for ``execution._run_and_evaluate``.

Pin the observable lifecycle (event types and order, ``workflow_end`` payload,
run-log ``extra``, failure and cancellation handling) for the run, degraded,
evaluation-disabled, evaluation-enabled and evaluation-error paths.

Deterministic and key-free: ``_stream_and_run``, ``score_workflow_result``,
``LLMJudge``, broadcast and the run logger are all patched.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from agentic_v2.contracts import StepStatus
from agentic_v2.scoring.evaluation_scoring import JudgeRequiredError
from agentic_v2.server import execution
from agentic_v2.ui_settings import ModelPack

_SCORE_KEYS = (
    "rubric",
    "rubric_id",
    "rubric_version",
    "weighted_score",
    "overall_score",
    "grade",
    "passed",
    "pass_threshold",
    "criteria",
    "hard_gates",
    "hard_gate_failures",
    "step_scores",
    "judge_skipped",
    "judge_skip_reason",
    "judge_skip_code",
    "expected_text_present",
)


def _step(
    name: str,
    *,
    status: StepStatus = StepStatus.SUCCESS,
    error: str | None = None,
    output: dict[str, Any] | None = None,
    model: str | None = None,
    tier: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        step_name=name,
        status=status,
        error=error,
        output_data=output or {},
        model_used=model,
        tier=tier,
    )


def _placeholder(reason: str = "provider_error") -> dict[str, Any]:
    return {
        "status": "llm_unavailable",
        "agent": "a",
        "description": "d",
        "note": "no model reachable",
        "reason": reason,
    }


def _result(
    steps: list[Any] | None = None,
    metadata: dict[str, Any] | None = None,
    status: str = "success",
    duration: float | None = 2500.0,
) -> SimpleNamespace:
    return SimpleNamespace(
        overall_status=SimpleNamespace(value=status),
        steps=steps or [],
        metadata=metadata if metadata is not None else {},
        final_output={"out": 1},
        total_duration_ms=duration,
    )


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.events: list[dict[str, Any]] = []
        self.logged: list[dict[str, Any]] = []
        self.tenant: list[str] = []


@pytest.fixture
def rec(monkeypatch: pytest.MonkeyPatch) -> _Recorder:
    r = _Recorder()

    async def _broadcast(_run_id: str, event: dict[str, Any]) -> None:
        r.calls.append(f"broadcast:{event['type']}")
        r.events.append(event)

    class _TenantLogger:
        def log(self, result: Any, **kwargs: Any) -> None:
            r.calls.append("log")
            r.logged.append({"result": result, **kwargs})

    class _Logger:
        def for_tenant(self, tenant_id: str) -> _TenantLogger:
            r.tenant.append(tenant_id)
            return _TenantLogger()

    monkeypatch.setattr(execution.websocket.manager, "broadcast", _broadcast)
    monkeypatch.setattr(execution, "run_logger", _Logger())
    monkeypatch.setattr(
        execution.websocket.manager,
        "bind_run_tenant",
        lambda run_id, tenant: r.calls.append(f"bind:{run_id}:{tenant}"),
    )
    return r


def _stream(monkeypatch: pytest.MonkeyPatch, result: Any) -> None:
    async def _fake(*_a: Any, **_k: Any) -> Any:
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr(execution, "_stream_and_run", _fake)


def _evaluation(**over: Any) -> SimpleNamespace:
    base = {
        "enabled": True,
        "rubric_id": "rid",
        "rubric": "r",
        "enforce_hard_gates": True,
    }
    base.update(over)
    return SimpleNamespace(**base)


async def _run(
    evaluation: Any = None,
    *,
    model_pack: ModelPack | None = None,
    tenant: str = "t1",
) -> None:
    await execution._run_and_evaluate(
        "wf",
        "run-1",
        {"in": 1},
        SimpleNamespace(name="wf"),
        evaluation,
        {"sample": 1},
        {"meta": 1},
        "langchain",
        tenant,
        model_pack=model_pack,
        model_pack_source="run",
    )


def _types(rec: _Recorder) -> list[str]:
    return [e["type"] for e in rec.events]


async def test_clean_run_without_evaluation(
    monkeypatch: pytest.MonkeyPatch, rec: _Recorder
) -> None:
    _stream(monkeypatch, _result([_step("s1", model="openai:gpt", tier="tier_2")]))
    await _run()

    assert rec.calls == [
        "bind:run-1:t1",
        "broadcast:workflow_start",
        "broadcast:workflow_end",
        "log",
    ]
    end = rec.events[1]
    assert end["status"] == "success"
    assert end["outputs"] == {"out": 1}
    assert end["elapsed_seconds"] == 2.5
    assert end["errors"] == []
    assert end["evaluation_enabled"] is False
    assert "degraded_steps" not in end
    assert rec.tenant == ["t1"]
    logged = rec.logged[0]
    assert logged["dataset_meta"] == {"meta": 1}
    assert logged["workflow_inputs"] == {"in": 1}
    extra = logged["extra"]
    assert extra["evaluation_requested"] is False
    assert extra["evaluation"] is None
    assert "degraded_steps" not in extra
    assert "evaluation_error" not in extra
    assert extra["routing"] == {
        "source": "run",
        "requested_model_override": None,
        "pack": None,
        "resolved_steps": [
            {
                "step": "s1",
                "tier": "tier_2",
                "model": "openai:gpt",
                "provider": "openai",
            }
        ],
    }


async def test_routing_provider_none_without_colon_and_none_duration(
    monkeypatch: pytest.MonkeyPatch, rec: _Recorder
) -> None:
    _stream(
        monkeypatch,
        _result([_step("s1", model="bare"), _step("s2")], duration=None),
    )
    await _run()
    assert rec.events[1]["elapsed_seconds"] == 0.0
    steps = rec.logged[0]["extra"]["routing"]["resolved_steps"]
    assert [s["provider"] for s in steps] == [None, None]


async def test_pack_is_serialised_in_routing(
    monkeypatch: pytest.MonkeyPatch, rec: _Recorder
) -> None:
    _stream(monkeypatch, _result())
    pack = ModelPack(id="p", name="P", tiers={})
    await _run(model_pack=pack)
    routing = rec.logged[0]["extra"]["routing"]
    assert routing["pack"] == pack.model_dump(mode="json")
    assert routing["source"] == "run"


async def test_degraded_run_is_reported_in_event_log_and_metadata(
    monkeypatch: pytest.MonkeyPatch, rec: _Recorder
) -> None:
    monkeypatch.delenv("AGENTIC_NO_LLM", raising=False)
    result = _result(
        [
            _step("ok"),
            _step("bad", status=StepStatus.FAILED, error="boom"),
            _step("blocked", output=_placeholder("sanitization_blocked")),
        ],
        metadata={"errors": ["meta-err", ""]},
    )
    _stream(monkeypatch, result)
    await _run()

    expected_degraded = [
        {
            "step": "blocked",
            "reason": "sanitization_blocked",
            "detail": "no model reachable",
        }
    ]
    end = rec.events[1]
    assert end["status"] == "degraded"
    assert end["degraded_steps"] == expected_degraded
    assert end["errors"] == [
        "boom",
        "meta-err",
        "Step 'blocked' produced placeholder output "
        "(sanitization_blocked): no model reachable",
    ]
    assert result.metadata["degraded"] is True
    assert result.metadata["degraded_steps"] == expected_degraded
    assert rec.logged[0]["extra"]["degraded_steps"] == expected_degraded


async def test_evaluation_success_event_order_and_log(
    monkeypatch: pytest.MonkeyPatch, rec: _Recorder
) -> None:
    _stream(monkeypatch, _result())
    seen: dict[str, Any] = {}
    scored = {k: f"v-{k}" for k in _SCORE_KEYS} | {"extra_key": "dropped"}

    def _score(result: Any, **kwargs: Any) -> dict[str, Any]:
        rec.calls.append("score")
        seen.update(kwargs)
        return scored

    class _Judge:
        def __init__(self, **kwargs: Any) -> None:
            seen["judge_kwargs"] = kwargs

    monkeypatch.setattr(execution, "score_workflow_result", _score)
    monkeypatch.setattr(execution, "LLMJudge", _Judge)
    monkeypatch.setattr(execution, "_resolve_judge_model", lambda _p: "m:judge")

    await _run(_evaluation())

    assert rec.calls == [
        "bind:run-1:t1",
        "broadcast:workflow_start",
        "broadcast:workflow_end",
        "broadcast:evaluation_start",
        "score",
        "broadcast:evaluation_complete",
        "log",
    ]
    assert rec.events[1]["evaluation_enabled"] is True
    complete = rec.events[3]
    assert {k: complete[k] for k in _SCORE_KEYS} == {k: f"v-{k}" for k in _SCORE_KEYS}
    assert "extra_key" not in complete
    assert seen["judge_kwargs"] == {"model": "m:judge"}
    assert seen["rubric"] == "rid"
    assert seen["enforce_hard_gates"] is True
    assert seen["dataset_meta"] == {"meta": 1}
    assert seen["dataset_sample"] == {"sample": 1}
    extra = rec.logged[0]["extra"]
    assert extra["evaluation_requested"] is True
    assert extra["evaluation"] is scored
    assert "evaluation_error" not in extra


async def test_evaluation_uses_default_judge_and_rubric_fallback(
    monkeypatch: pytest.MonkeyPatch, rec: _Recorder
) -> None:
    _stream(monkeypatch, _result())
    seen: dict[str, Any] = {}

    def _score(result: Any, **kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        return dict.fromkeys(_SCORE_KEYS)

    class _Judge:
        def __init__(self, **kwargs: Any) -> None:
            seen["judge_kwargs"] = kwargs

    monkeypatch.setattr(execution, "score_workflow_result", _score)
    monkeypatch.setattr(execution, "LLMJudge", _Judge)
    monkeypatch.setattr(execution, "_resolve_judge_model", lambda _p: None)

    await _run(_evaluation(rubric_id=None, rubric="fallback"))
    assert seen["judge_kwargs"] == {}
    assert seen["rubric"] == "fallback"


async def test_judge_required_error_fails_evaluation_not_the_run(
    monkeypatch: pytest.MonkeyPatch, rec: _Recorder
) -> None:
    _stream(monkeypatch, _result())

    def _score(*_a: Any, **_k: Any) -> dict[str, Any]:
        raise JudgeRequiredError("judge needed")

    monkeypatch.setattr(execution, "score_workflow_result", _score)
    monkeypatch.setattr(execution, "_resolve_judge_model", lambda _p: None)

    await _run(_evaluation())

    assert _types(rec) == [
        "workflow_start",
        "workflow_end",
        "evaluation_start",
        "error",
    ]
    assert rec.events[3]["error"] == "Evaluation failed: judge needed"
    assert rec.calls[-1] == "log"
    extra = rec.logged[0]["extra"]
    assert extra["evaluation"] is None
    assert extra["evaluation_requested"] is True
    assert extra["evaluation_error"] == "judge needed"


async def test_unexpected_scoring_error_hits_outer_handler_without_log(
    monkeypatch: pytest.MonkeyPatch, rec: _Recorder
) -> None:
    _stream(monkeypatch, _result())

    def _score(*_a: Any, **_k: Any) -> dict[str, Any]:
        raise RuntimeError("scorer exploded")

    monkeypatch.setattr(execution, "score_workflow_result", _score)
    monkeypatch.setattr(execution, "_resolve_judge_model", lambda _p: None)

    await _run(_evaluation())

    assert _types(rec) == [
        "workflow_start",
        "workflow_end",
        "evaluation_start",
        "error",
    ]
    assert rec.events[3]["error"] == "scorer exploded"
    assert rec.logged == []


async def test_run_failure_broadcasts_error_and_skips_log(
    monkeypatch: pytest.MonkeyPatch, rec: _Recorder
) -> None:
    _stream(monkeypatch, RuntimeError("stream died"))
    await _run(_evaluation())
    assert _types(rec) == ["workflow_start", "error"]
    assert rec.events[1]["error"] == "stream died"
    assert rec.events[1]["run_id"] == "run-1"
    assert rec.logged == []


async def test_cancellation_before_a_result_ends_the_stream_and_propagates(
    monkeypatch: pytest.MonkeyPatch, rec: _Recorder
) -> None:
    _stream(monkeypatch, asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        await _run()
    assert _types(rec) == ["workflow_start", "workflow_end"]
    assert rec.events[-1]["status"] == "cancelled"
    assert rec.logged == []


async def test_cancellation_during_evaluation_keeps_the_run_record(
    monkeypatch: pytest.MonkeyPatch, rec: _Recorder
) -> None:
    _stream(monkeypatch, _result())

    def _score(*_a: Any, **_k: Any) -> dict[str, Any]:
        raise asyncio.CancelledError

    monkeypatch.setattr(execution, "score_workflow_result", _score)
    monkeypatch.setattr(execution, "_resolve_judge_model", lambda _p: None)
    await _run(_evaluation())
    assert _types(rec) == [
        "workflow_start",
        "workflow_end",
        "evaluation_start",
        "error",
    ]
    assert len(rec.logged) == 1


async def test_bind_failure_is_reported_as_error_event(
    monkeypatch: pytest.MonkeyPatch, rec: _Recorder
) -> None:
    _stream(monkeypatch, _result())

    def _boom(*_a: Any) -> None:
        raise RuntimeError("bind failed")

    monkeypatch.setattr(execution.websocket.manager, "bind_run_tenant", _boom)
    await _run()
    assert _types(rec) == ["error"]
    assert rec.events[0]["error"] == "bind failed"
