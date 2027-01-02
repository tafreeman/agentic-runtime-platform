"""Tests for tamper-evident server audit logging."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import time
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

_PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "agentic_v2"


def _load_module(module_name: str, path: Path):
    spec = importlib.util.spec_from_file_location(module_name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _load_audit_module():
    """Load audit_log without executing the broad agentic_v2 package exports."""
    existing = sys.modules.get("agentic_v2.server.audit_log")
    if existing is not None:
        return existing

    package = types.ModuleType("agentic_v2")
    package.__path__ = [str(_PACKAGE_ROOT)]  # type: ignore[attr-defined]
    sys.modules.setdefault("agentic_v2", package)

    server_package = types.ModuleType("agentic_v2.server")
    server_package.__path__ = [str(_PACKAGE_ROOT / "server")]  # type: ignore[attr-defined]
    sys.modules.setdefault("agentic_v2.server", server_package)

    # Preserve an already-imported ``agentic_v2.settings``. ``_load_module``
    # assigns ``sys.modules[name]`` unconditionally, so calling it here would
    # REPLACE a settings module the rest of the suite already imported with a
    # second copy that owns a distinct ``get_settings`` lru_cache. That split
    # cache is invisible to the conftest cache-reset (which holds the original
    # reference), so flag-sensitive tests (AGENTIC_NO_LLM / AGENTIC_EK_PROVIDER)
    # read a stale flag and fail in full-suite order (ADR-023 B-1). Only load
    # from file when settings is genuinely absent (isolated single-module run).
    if "agentic_v2.settings" not in sys.modules:
        _load_module("agentic_v2.settings", _PACKAGE_ROOT / "settings.py")
    return _load_module(
        "agentic_v2.server.audit_log",
        _PACKAGE_ROOT / "server" / "audit_log.py",
    )


audit_module = _load_audit_module()
AuditLogger = audit_module.AuditLogger
AuditStore = audit_module.AuditStore
FileAuditStore = audit_module.FileAuditStore
NullAuditStore = audit_module.NullAuditStore
RedisAuditStore = audit_module.RedisAuditStore
_GENESIS_HASH = audit_module._GENESIS_HASH
_REDIS_AVAILABLE = audit_module._REDIS_AVAILABLE
build_audit_logger = audit_module.build_audit_logger
compute_audit_hash = audit_module.compute_audit_hash
verify_audit_chain = audit_module.verify_audit_chain


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.asyncio
async def test_audit_record_structure_and_hash_chain(tmp_path: Path) -> None:
    audit_path = tmp_path / "audit.jsonl"
    logger = AuditLogger(FileAuditStore(audit_path))

    first = await logger.audit(
        "auth.succeeded",
        outcome="success",
        actor={"type": "api_key"},
        target={"path": "/api/run"},
    )
    second = await logger.audit(
        "workflow.run_requested",
        outcome="success",
        run_id="run-1",
        metadata={"adapter": "native"},
    )

    records = _read_jsonl(audit_path)
    assert records == [first, second]
    assert first["schema_version"] == "audit.v1"
    assert first["prev_hash"] == _GENESIS_HASH
    assert first["hash"] == compute_audit_hash(first)
    assert second["prev_hash"] == first["hash"]
    assert verify_audit_chain(records) is True


@pytest.mark.asyncio
async def test_file_audit_store_growth_is_append_only(tmp_path: Path) -> None:
    audit_path = tmp_path / "audit.jsonl"
    logger = AuditLogger(FileAuditStore(audit_path))

    await logger.audit("auth.failed", outcome="failure")
    first_bytes = audit_path.read_bytes()

    await logger.audit("auth.succeeded", outcome="success")
    second_bytes = audit_path.read_bytes()

    assert len(second_bytes) > len(first_bytes)
    assert second_bytes.startswith(first_bytes)
    assert len(_read_jsonl(audit_path)) == 2


class _FlakyAuditStore:
    """Audit store whose ``append`` can be toggled to fail (C-09 regression)."""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []
        self.fail_next = False

    async def append(self, record: dict[str, Any]) -> str:
        if self.fail_next:
            raise OSError("disk full")
        self.records.append(record)
        return str(len(self.records))

    async def get_last_hash(self) -> str | None:
        return self.records[-1]["hash"] if self.records else None

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_last_hash_not_advanced_when_append_fails() -> None:
    store = _FlakyAuditStore()
    logger = AuditLogger(store)

    first = await logger.audit("auth.succeeded", outcome="success")
    hash_before_failure = logger._last_hash
    assert hash_before_failure == first["hash"]

    store.fail_next = True
    with pytest.raises(OSError, match="disk full"):
        await logger.audit("auth.failed", outcome="failure")

    # The failed record must not advance the in-memory chain: the next durable
    # record has to chain off the last persisted hash, not an orphaned one.
    assert logger._last_hash == hash_before_failure
    assert len(store.records) == 1

    store.fail_next = False
    third = await logger.audit("workflow.run_requested", outcome="success")
    assert third["prev_hash"] == hash_before_failure
    assert len(store.records) == 2
    assert verify_audit_chain(store.records) is True


@pytest.mark.skipif(not _REDIS_AVAILABLE, reason="redis package not installed")
@pytest.mark.asyncio
async def test_redis_audit_store_uses_xadd_maxlen_with_fakeredis() -> None:
    fakeredis = pytest.importorskip("fakeredis")

    class SpyRedis:
        def __init__(self) -> None:
            self.client = fakeredis.FakeAsyncRedis(decode_responses=True)
            self.xadd_calls: list[dict[str, Any]] = []

        async def xadd(self, *args: Any, **kwargs: Any) -> str:
            self.xadd_calls.append({"args": args, "kwargs": kwargs})
            return await self.client.xadd(*args, **kwargs)

        async def xrevrange(self, *args: Any, **kwargs: Any) -> Any:
            return await self.client.xrevrange(*args, **kwargs)

        async def xrange(self, *args: Any, **kwargs: Any) -> Any:
            return await self.client.xrange(*args, **kwargs)

        async def aclose(self) -> None:
            await self.client.aclose()

    spy = SpyRedis()
    store = RedisAuditStore(
        redis_url="redis://fake",
        stream_name="audit:test",
        max_events=2,
    )
    store._client = spy
    store._connected = True
    logger = AuditLogger(store)

    for index in range(3):
        await logger.audit("workflow.run_requested", metadata={"index": index})

    entries = await spy.xrange("audit:test")
    assert entries
    assert spy.xadd_calls[-1]["kwargs"]["maxlen"] == 2
    assert spy.xadd_calls[-1]["kwargs"]["approximate"] is True
    assert await store.get_last_hash() == json.loads(entries[-1][1]["record"])["hash"]
    await store.close()


@pytest.mark.asyncio
async def test_concurrent_writes_preserve_valid_hash_chain(tmp_path: Path) -> None:
    audit_path = tmp_path / "audit.jsonl"
    logger = AuditLogger(FileAuditStore(audit_path))

    async def emit(index: int) -> None:
        await logger.audit("evaluation.dataset_previewed", metadata={"index": index})

    await asyncio.gather(*(emit(index) for index in range(25)))

    records = _read_jsonl(audit_path)
    assert len(records) == 25
    assert verify_audit_chain(records) is True
    assert len({record["hash"] for record in records}) == 25


def test_file_audit_store_implements_protocol(tmp_path: Path) -> None:
    assert isinstance(FileAuditStore(tmp_path / "audit.jsonl"), AuditStore)
    assert isinstance(NullAuditStore(), AuditStore)


@pytest.mark.asyncio
async def test_build_audit_logger_from_file_settings(tmp_path: Path) -> None:
    class SettingsStub:
        audit_log_enabled = True
        audit_log_backend = "file"
        audit_log_file_path = str(tmp_path / "audit.jsonl")
        audit_log_redis_stream = "audit:test"
        audit_log_max_events = 10
        redis_url = None

    logger = await build_audit_logger(SettingsStub())
    await logger.audit("auth.succeeded", outcome="success")

    records = _read_jsonl(tmp_path / "audit.jsonl")
    assert len(records) == 1
    assert records[0]["event_type"] == "auth.succeeded"


@pytest.mark.asyncio
async def test_build_audit_logger_disabled_uses_noop_store() -> None:
    class SettingsStub:
        audit_log_enabled = False

    logger = await build_audit_logger(SettingsStub())
    record = await logger.audit("auth.failed", outcome="failure")

    assert logger.enabled is False
    assert record["prev_hash"] == _GENESIS_HASH
    assert record["event_type"] == "auth.failed"
    assert record["outcome"] == "failure"


@pytest.mark.asyncio
async def test_disabled_audit_logger_short_circuits_lock_store_and_hashing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When disabled, AuditLogger.audit() skips locking, store reads, and hashing."""

    class _ForbiddenStore:
        async def append(self, record: dict[str, Any]) -> str:
            raise AssertionError("store.append must not be called when disabled")

        async def get_last_hash(self) -> str | None:
            raise AssertionError("store.get_last_hash must not be called when disabled")

        async def close(self) -> None:
            return None

    class _ForbiddenLock:
        async def __aenter__(self) -> None:
            raise AssertionError("_lock must not be acquired when disabled")

        async def __aexit__(self, *args: Any) -> None:
            return None

    def _forbidden_hash(record: dict[str, Any]) -> str:
        raise AssertionError("compute_audit_hash must not be called when disabled")

    monkeypatch.setattr(audit_module, "compute_audit_hash", _forbidden_hash)

    logger = AuditLogger(_ForbiddenStore(), enabled=False)
    logger._lock = _ForbiddenLock()

    record = await logger.audit(
        "data.accessed",
        outcome="success",
        target={"type": "run.list"},
        metadata={"count": 50},
    )

    assert record == {
        "event_type": "data.accessed",
        "outcome": "success",
        "prev_hash": _GENESIS_HASH,
    }


@pytest.mark.asyncio
async def test_audit_request_event_short_circuits_when_disabled() -> None:
    """audit_request_event() returns early without reading headers when disabled."""

    class _ExplodingRequest:
        def __init__(self, audit_logger: Any) -> None:
            self.app = SimpleNamespace(state=SimpleNamespace(audit_logger=audit_logger))

        @property
        def headers(self) -> Any:
            raise AssertionError("request.headers must not be read when disabled")

        @property
        def client(self) -> Any:
            raise AssertionError("request.client must not be read when disabled")

    disabled_logger = AuditLogger(NullAuditStore(), enabled=False)

    async def _forbidden_audit(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise AssertionError("audit_logger.audit must not be called when disabled")

    disabled_logger.audit = _forbidden_audit  # type: ignore[method-assign]
    request = _ExplodingRequest(disabled_logger)

    await audit_module.audit_request_event(
        request,
        "data.accessed",
        outcome="success",
        target={"type": "run.list"},
        metadata={"count": 5},
    )


@pytest.mark.asyncio
async def test_batched_summary_append_faster_than_50_sequential_file_appends(
    tmp_path: Path,
) -> None:
    """One batched run.list summary append avoids 50 sequential fsync flushes."""
    sequential_path = tmp_path / "sequential.jsonl"
    batched_path = tmp_path / "batched.jsonl"

    seq_logger = AuditLogger(FileAuditStore(sequential_path), enabled=True)
    run_ids = [f"run-{i:03d}" for i in range(50)]

    t0 = time.perf_counter()
    for run_id in run_ids:
        await seq_logger.audit(
            "data.accessed",
            outcome="success",
            target={"type": "run.list"},
            run_id=run_id,
        )
    sequential_elapsed = time.perf_counter() - t0

    batch_logger = AuditLogger(FileAuditStore(batched_path), enabled=True)
    t1 = time.perf_counter()
    await batch_logger.audit(
        "data.accessed",
        outcome="success",
        target={"type": "run.list"},
        metadata={"count": len(run_ids), "run_ids": run_ids, "limit": 50},
    )
    batched_elapsed = time.perf_counter() - t1

    seq_records = _read_jsonl(sequential_path)
    batch_records = _read_jsonl(batched_path)
    assert len(seq_records) == 50
    assert len(batch_records) == 1
    assert verify_audit_chain(seq_records) is True
    assert verify_audit_chain(batch_records) is True
    assert batched_elapsed < sequential_elapsed


@pytest.mark.asyncio
async def test_file_audit_store_append_batch_single_open_write_fsync_and_valid_chain(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FileAuditStore.append_batch writes 200 records with 1 open, 1 write, 1 fsync."""
    import os

    audit_path = tmp_path / "batch_200.jsonl"
    store = FileAuditStore(audit_path)
    logger = AuditLogger(store, enabled=True)

    counts = {"open": 0, "write": 0, "fsync": 0}
    real_open = os.open
    real_write = os.write
    real_fsync = os.fsync

    def spy_open(path: Any, flags: int, mode: int = 0o777) -> int:
        if Path(path) == audit_path:
            counts["open"] += 1
        return real_open(path, flags, mode)

    def spy_write(fd: int, data: Any) -> int:
        counts["write"] += 1
        return real_write(fd, data)

    def spy_fsync(fd: int) -> None:
        counts["fsync"] += 1
        real_fsync(fd)

    monkeypatch.setattr(audit_module.os, "open", spy_open)
    monkeypatch.setattr(audit_module.os, "write", spy_write)
    monkeypatch.setattr(audit_module.os, "fsync", spy_fsync)

    events = [
        {
            "event_type": "workflow.run_deleted",
            "outcome": "success",
            "run_id": f"run-{i:03d}",
            "tenant_id": "tenant-a",
            "target": {"type": "run", "run_id": f"run-{i:03d}"},
            "metadata": {"bulk": True},
        }
        for i in range(200)
    ]

    returned = await logger.audit_batch(events)
    assert len(returned) == 200
    assert counts == {"open": 1, "write": 1, "fsync": 1}

    records = _read_jsonl(audit_path)
    assert len(records) == 200
    assert records == returned
    assert records[0]["prev_hash"] == _GENESIS_HASH
    assert verify_audit_chain(records) is True
    assert logger._last_hash == records[-1]["hash"]


@pytest.mark.asyncio
async def test_audit_batch_last_hash_not_advanced_when_append_batch_fails() -> None:
    """AuditLogger.audit_batch must not advance _last_hash when store.append_batch raises."""

    class _FlakyBatchStore(_FlakyAuditStore):
        async def append_batch(self, records: list[dict[str, Any]]) -> list[str]:
            if self.fail_next:
                raise OSError("disk full")
            self.records.extend(records)
            return [str(i) for i in range(len(records))]

    store = _FlakyBatchStore()
    logger = AuditLogger(store)

    first = await logger.audit("auth.succeeded", outcome="success")
    hash_before_failure = logger._last_hash
    assert hash_before_failure == first["hash"]

    store.fail_next = True
    with pytest.raises(OSError, match="disk full"):
        await logger.audit_batch(
            [
                {"event_type": "workflow.run_deleted", "outcome": "success"},
                {"event_type": "workflow.run_deleted", "outcome": "success"},
            ]
        )

    assert logger._last_hash == hash_before_failure
    assert len(store.records) == 1

    store.fail_next = False
    persisted = await logger.audit_batch(
        [
            {
                "event_type": "workflow.run_deleted",
                "outcome": "success",
                "run_id": "r1",
            },
            {
                "event_type": "workflow.run_deleted",
                "outcome": "success",
                "run_id": "r2",
            },
        ]
    )
    assert len(persisted) == 2
    assert persisted[0]["prev_hash"] == hash_before_failure
    assert persisted[1]["prev_hash"] == persisted[0]["hash"]
    assert logger._last_hash == persisted[-1]["hash"]
    assert verify_audit_chain(store.records) is True


@pytest.mark.asyncio
async def test_audit_batch_short_circuits_when_disabled_and_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """audit_batch skips lock/store/hashing when disabled and returns [] on empty input."""

    class _ForbiddenStore:
        async def append(self, record: dict[str, Any]) -> str:
            raise AssertionError("append must not be called")

        async def append_batch(self, records: list[dict[str, Any]]) -> list[str]:
            raise AssertionError("append_batch must not be called")

        async def get_last_hash(self) -> str | None:
            raise AssertionError("get_last_hash must not be called")

        async def close(self) -> None:
            return None

    class _ForbiddenLock:
        async def __aenter__(self) -> None:
            raise AssertionError("_lock must not be acquired")

        async def __aexit__(self, *args: Any) -> None:
            return None

    def _forbidden_hash(record: dict[str, Any]) -> str:
        raise AssertionError("compute_audit_hash must not be called")

    monkeypatch.setattr(audit_module, "compute_audit_hash", _forbidden_hash)

    disabled_logger = AuditLogger(_ForbiddenStore(), enabled=False)
    disabled_logger._lock = _ForbiddenLock()
    res = await disabled_logger.audit_batch(
        [{"event_type": "workflow.run_cancelled", "outcome": "success"}]
    )
    assert res == [
        {
            "event_type": "workflow.run_cancelled",
            "outcome": "success",
            "prev_hash": _GENESIS_HASH,
        }
    ]

    enabled_logger = AuditLogger(_ForbiddenStore(), enabled=True)
    enabled_logger._lock = _ForbiddenLock()
    assert await enabled_logger.audit_batch([]) == []


@pytest.mark.asyncio
async def test_redis_audit_store_append_batch_pipelines_xadd_with_fakeredis() -> None:
    fakeredis = pytest.importorskip("fakeredis")

    class SpyPipe:
        def __init__(self, inner: Any, tracker: dict[str, Any]) -> None:
            self._inner = inner
            self._tracker = tracker

        async def __aenter__(self) -> SpyPipe:
            await self._inner.__aenter__()
            return self

        async def __aexit__(self, *args: Any) -> None:
            await self._inner.__aexit__(*args)

        def xadd(self, *args: Any, **kwargs: Any) -> Any:
            self._tracker["xadd_count"] += 1
            return self._inner.xadd(*args, **kwargs)

        async def execute(self) -> list[Any]:
            self._tracker["execute_count"] += 1
            return await self._inner.execute()

    class SpyRedis:
        def __init__(self) -> None:
            self.client = fakeredis.FakeAsyncRedis(decode_responses=True)
            self.tracker = {"pipeline_count": 0, "xadd_count": 0, "execute_count": 0}

        def pipeline(self, *, transaction: bool = False) -> SpyPipe:
            self.tracker["pipeline_count"] += 1
            return SpyPipe(
                self.client.pipeline(transaction=transaction),
                self.tracker,
            )

        async def xrevrange(self, *args: Any, **kwargs: Any) -> Any:
            return await self.client.xrevrange(*args, **kwargs)

        async def xrange(self, *args: Any, **kwargs: Any) -> Any:
            return await self.client.xrange(*args, **kwargs)

        async def aclose(self) -> None:
            await self.client.aclose()

    spy = SpyRedis()
    store = RedisAuditStore(
        redis_url="redis://fake",
        stream_name="audit:batch-test",
        max_events=50,
    )
    store._client = spy
    store._connected = True
    logger = AuditLogger(store)

    events = [
        {"event_type": "workflow.run_deleted", "outcome": "success", "run_id": f"r-{i}"}
        for i in range(5)
    ]
    records = await logger.audit_batch(events)

    assert len(records) == 5
    assert spy.tracker == {"pipeline_count": 1, "xadd_count": 5, "execute_count": 1}
    entries = await spy.xrange("audit:batch-test")
    assert len(entries) == 5
    stored = [json.loads(fields["record"]) for _eid, fields in entries]
    assert verify_audit_chain(stored) is True
    assert await store.get_last_hash() == stored[-1]["hash"]
    await store.close()


@pytest.mark.asyncio
async def test_audit_request_events_batch_persists_and_short_circuits_disabled(
    tmp_path: Path,
) -> None:
    """audit_request_events_batch writes batched events with client_ip/request_id and skips when disabled."""
    audit_path = tmp_path / "req_batch.jsonl"
    enabled_logger = AuditLogger(FileAuditStore(audit_path), enabled=True)
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(audit_logger=enabled_logger)),
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"x-request-id": "req-batch-1"},
    )

    await audit_module.audit_request_events_batch(
        request,
        [
            {
                "event_type": "workflow.run_cancelled",
                "outcome": "success",
                "run_id": "r1",
                "tenant_id": "t1",
                "metadata": {"bulk": True},
            },
            {
                "event_type": "workflow.run_cancelled",
                "outcome": "success",
                "run_id": "r2",
                "tenant_id": "t1",
                "metadata": {"bulk": True},
            },
        ],
    )

    records = _read_jsonl(audit_path)
    assert len(records) == 2
    assert verify_audit_chain(records) is True
    assert all(r["request_id"] == "req-batch-1" for r in records)
    assert all(r["metadata"]["client_ip"] == "127.0.0.1" for r in records)
    assert all(r["metadata"]["bulk"] is True for r in records)

    class _ExplodingRequest:
        def __init__(self, audit_logger: Any) -> None:
            self.app = SimpleNamespace(state=SimpleNamespace(audit_logger=audit_logger))

        @property
        def headers(self) -> Any:
            raise AssertionError("request.headers must not be read when disabled")

        @property
        def client(self) -> Any:
            raise AssertionError("request.client must not be read when disabled")

    disabled_logger = AuditLogger(NullAuditStore(), enabled=False)
    await audit_module.audit_request_events_batch(
        _ExplodingRequest(disabled_logger),
        [{"event_type": "workflow.run_deleted", "outcome": "success"}],
    )
