"""Server error handlers either surface unexpected errors or log their traceback."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from agentic_v2.server import (
    audit_log,
    execution,
    lifespan,
    replay_store,
    result_normalization,
    websocket,
)
from agentic_v2.server.middleware import metrics, tracing
from agentic_v2.server.routes import chat, evaluation_routes, model_finder, runs


class _Bug(Exception):
    """Stands in for a programming error no handler expects."""


def _raiser(*_args: Any, **_kwargs: Any) -> Any:
    raise _Bug("boom")


async def _async_raiser(*_args: Any, **_kwargs: Any) -> Any:
    raise _Bug("boom")


def _traced(caplog: pytest.LogCaptureFixture) -> bool:
    return any(r.exc_info and r.exc_info[0] is _Bug for r in caplog.records)


@pytest.fixture(autouse=True)
def _capture_all(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)


# -- narrowed handlers: the unexpected error surfaces ------------------------


def test_elapsed_seconds_coercion_surfaces_unexpected_error() -> None:
    class _Elapsed:
        __float__ = _raiser

    result = SimpleNamespace(elapsed_seconds=_Elapsed())

    with pytest.raises(_Bug):
        result_normalization._coerce_elapsed_seconds(result)


def test_hardware_override_surfaces_unexpected_error(monkeypatch, tmp_path) -> None:
    path = tmp_path / "hw.yaml"
    path.write_text("ram_gb: 8\n", encoding="utf-8")
    monkeypatch.setenv("HARDWARE_OVERRIDE_PATH", str(path))
    monkeypatch.setattr(model_finder, "_sanitize_hardware_override", _raiser)

    with pytest.raises(_Bug):
        model_finder._load_hardware_override()


def test_step_revalidation_surfaces_unexpected_error(monkeypatch) -> None:
    from agentic_v2.server.models import StepResultRecord

    monkeypatch.setattr(StepResultRecord, "model_validate", _raiser)

    with pytest.raises(_Bug):
        runs._revalidate_steps([{"step_name": "a"}], "run.json")


async def test_stored_evaluation_parse_surfaces_unexpected_error(monkeypatch) -> None:
    run_logger = MagicMock()
    run_logger.load_run.return_value = {"extra": {"evaluation": {"enabled": True}}}
    monkeypatch.setattr(runs, "_tenant_run_logger", lambda _t: run_logger)
    monkeypatch.setattr(runs, "_resolve_run_or_404", lambda *_a: None)
    monkeypatch.setattr(runs, "_audit_data_accessed", AsyncMock())
    monkeypatch.setattr(runs.RunEvaluationDetail, "model_validate", _raiser)

    with pytest.raises(_Bug):
        await runs.get_run_evaluation(MagicMock(), "run.json", SimpleNamespace())


@pytest.mark.parametrize("operation", ["append", "get_events", "clear", "purge"])
async def test_sqlite_store_surfaces_unexpected_error(tmp_path, operation) -> None:
    store = replay_store.SqliteReplayStore(db_path=str(tmp_path / "replay.db"))
    store._db = MagicMock(execute=_raiser)

    async def _append_and_flush() -> None:
        await store.append("run", {"type": "x"})
        await store.flush()

    calls: dict[str, Callable[[], Any]] = {
        "append": _append_and_flush,
        "get_events": lambda: store.get_events("run"),
        "clear": lambda: store.clear("run"),
        "purge": store._purge_expired,
    }
    if operation in ("append", "get_events"):
        store.retention_seconds = 0

    with pytest.raises(_Bug):
        await calls[operation]()


# -- broad handlers: the unexpected error is logged with its traceback --------


@pytest.mark.parametrize(
    "store_type", [audit_log.RedisAuditStore, replay_store.RedisReplayStore]
)
async def test_redis_close_logs_traceback(caplog, store_type) -> None:
    store = store_type.__new__(store_type)
    store._client = MagicMock(aclose=_async_raiser)
    store._pool = MagicMock(disconnect=_async_raiser)

    await store.close()

    assert store._client is None and store._pool is None
    assert sum(bool(r.exc_info) for r in caplog.records) == 2


async def test_sqlite_close_logs_traceback(caplog, tmp_path) -> None:
    store = replay_store.SqliteReplayStore(db_path=str(tmp_path / "replay.db"))
    store._db = MagicMock(close=_async_raiser)

    await store.close()

    assert store._db is None
    assert _traced(caplog)


async def test_audit_request_event_logs_traceback(caplog) -> None:
    logger = audit_log.AuditLogger(audit_log.NullAuditStore())
    logger.audit = _async_raiser  # type: ignore[method-assign]
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(audit_logger=logger))
    )

    await audit_log.audit_request_event(request, "x", outcome="success")

    assert _traced(caplog)


async def test_observer_config_logs_traceback(caplog, monkeypatch) -> None:
    class _Stop(BaseException):
        pass

    def _stop() -> Any:
        raise _Stop

    monkeypatch.setattr(execution, "load_workflow_config", _raiser)
    monkeypatch.setattr(execution, "_get_lc_runner", _stop)

    with pytest.raises(_Stop):
        await execution._stream_and_run("wf", "run", {})

    assert _traced(caplog)


def test_provider_probe_logs_traceback(caplog, monkeypatch) -> None:
    from agentic_v2.langchain import models

    monkeypatch.setattr(models, "probe_and_update_tier_defaults", _raiser)

    lifespan._probe_llm_providers()

    assert _traced(caplog)


async def test_redis_router_init_logs_traceback(caplog, monkeypatch) -> None:
    monkeypatch.setattr(lifespan.SmartModelRouter, "create_with_redis", _async_raiser)
    settings = MagicMock(redis_url="redis://localhost:1")

    await lifespan._install_smart_router(settings)

    assert _traced(caplog)


async def test_metrics_failure_logs_traceback(caplog, monkeypatch) -> None:
    monkeypatch.setattr(metrics, "record_http_request", _raiser)
    middleware = metrics.MetricsMiddleware(MagicMock())
    request = SimpleNamespace(url=SimpleNamespace(path="/x"), method="GET")
    response = SimpleNamespace(status_code=200)

    assert await middleware.dispatch(request, AsyncMock(return_value=response))
    assert _traced(caplog)


def test_tracestate_failure_logs_traceback(caplog, monkeypatch) -> None:
    trace = pytest.importorskip("opentelemetry.trace")

    class _State:
        __str__ = _raiser

    context = SimpleNamespace(
        is_valid=True, trace_id=1, span_id=1, trace_flags=1, trace_state=_State()
    )
    span = SimpleNamespace(get_span_context=lambda: context)
    monkeypatch.setattr(trace, "get_current_span", lambda: span)

    assert tracing.build_traceparent() is not None
    assert _traced(caplog)


@pytest.mark.parametrize("error_type", [_Bug, ValueError])
async def test_dataset_filter_skips_and_traces_only_unexpected(
    caplog, error_type
) -> None:
    def _load(_dataset_id: str) -> Any:
        raise error_type("boom")

    assert (
        await evaluation_routes._filter_datasets_for_workflow_async(
            [{"id": "d"}], 1, _load
        )
        == []
    )
    assert _traced(caplog) is (error_type is _Bug)


def test_workflow_preview_logs_traceback(caplog, monkeypatch) -> None:
    monkeypatch.setattr(evaluation_routes, "_LANGCHAIN_AVAILABLE", True)
    monkeypatch.setattr(evaluation_routes, "load_workflow_config", _raiser)

    assert evaluation_routes._build_workflow_preview("wf", {}, "t") is None
    assert _traced(caplog)


async def test_chat_traceback_omits_exception_text(caplog) -> None:
    def _build(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("Bearer sk-or-abcdefgh12345678")

    request = SimpleNamespace(model="x:y", temperature=0.0, tier=None)

    frames = [f async for f in chat._chat_event_stream(request, _build, {})]

    assert len(frames) == 1
    assert any(r.exc_info for r in caplog.records)
    assert "in _build" in caplog.text
    assert "abcdefgh12345678\n" not in caplog.text
    assert "RuntimeError: Bearer sk-or-abcdefgh" not in caplog.text


async def test_websocket_manager_boundaries_log_traceback(caplog, monkeypatch) -> None:
    monkeypatch.setattr(websocket, "validate_event", lambda _message: None)
    manager = websocket.ConnectionManager()
    manager._replay_store = MagicMock(
        append=_async_raiser,
        get_events=_async_raiser,
        clear=_async_raiser,
        close=_async_raiser,
    )
    socket = MagicMock(send_json=_async_raiser)
    manager.connections["run"] = [socket]
    manager._schedule_delayed_clear = _raiser  # type: ignore[method-assign]

    def _count() -> int:
        return sum(bool(r.exc_info) for r in caplog.records)

    assert not manager.is_run_accessible(
        "other", "t", run_logger=MagicMock(for_tenant=_raiser)
    )
    assert _count() == 1
    await manager.broadcast("run", {"type": "workflow_end", "run_id": "run"})
    assert _count() == 4  # persist, send, schedule
    assert manager.connections == {}
    await manager.replay(MagicMock(send_json=AsyncMock()), "run")
    await manager._clear_store("run")
    assert _count() == 6

    manager.clear_buffer = _raiser  # type: ignore[method-assign]
    await manager._delayed_clear("run", 0)
    assert _count() == 7

    monkeypatch.setattr("agentic_v2.settings.get_settings", _raiser)
    manager._resolve_retention_seconds()
    await manager.initialize_store()
    assert _count() == 9

    monkeypatch.setattr("agentic_v2.settings.get_settings", MagicMock())
    monkeypatch.setattr(replay_store, "build_replay_store", _async_raiser)
    await manager.initialize_store()
    assert _count() == 11  # close and build
    await asyncio.sleep(0)


async def test_websocket_endpoint_logs_traceback(caplog, monkeypatch) -> None:
    monkeypatch.setattr(
        websocket, "_reject_websocket_connection", AsyncMock(return_value=False)
    )
    monkeypatch.setattr(
        websocket, "get_tenant_context", lambda _w: SimpleNamespace(tenant_id="t")
    )
    monkeypatch.setattr(websocket, "is_tracing_enabled", lambda: False)
    monkeypatch.setattr(websocket.manager, "is_run_accessible", lambda *_a: True)
    monkeypatch.setattr(websocket.manager, "replay", _async_raiser)
    monkeypatch.setattr(websocket.manager, "connect", AsyncMock())

    await websocket.websocket_endpoint(MagicMock(), "run")

    assert _traced(caplog)


@pytest.mark.parametrize("backend", ["sqlite", "auto"])
async def test_sqlite_fallback_logs_traceback(caplog, monkeypatch, backend) -> None:
    monkeypatch.setattr(replay_store.SqliteReplayStore, "connect", _async_raiser)
    monkeypatch.setattr(replay_store, "_SQLITE_AVAILABLE", True)
    if backend == "sqlite":
        build = replay_store._build_explicit_sqlite_store(
            "x.db", max_events=1, retention=0
        )
    else:
        build = replay_store._build_auto_store(
            None, sqlite_path="x.db", max_events=1, ttl=1, retention=0
        )

    assert isinstance(await build, replay_store.InMemoryReplayStore)
    assert _traced(caplog)


def test_rescore_definition_load_logs_traceback(caplog, monkeypatch) -> None:
    monkeypatch.setattr(runs, "_LANGCHAIN_AVAILABLE", True)
    monkeypatch.setattr(runs, "load_workflow_config", _raiser)

    assert runs._load_workflow_definition_optional("wf") is None
    assert _traced(caplog)


def test_hardware_override_too_large_for_float_is_discarded() -> None:
    """``float(10**400)`` overflows; the sanitizer must drop it, not raise."""
    from agentic_v2.server.routes import model_finder

    field = model_finder._GT_ZERO_OVERRIDE_FIELDS[0]

    assert field not in model_finder._sanitize_hardware_override({field: 10**400})
