"""Tests for the WebSocket replay store backends and ConnectionManager integration.

Coverage:
* InMemoryReplayStore -- append, get_events ordering, clear, max_events cap
* RedisReplayStore (fakeredis) -- append, get_events, clear, TTL, LTRIM cap
* SqliteReplayStore (tmp file) -- append, get_events ordering, clear
* ConnectionManager integration -- broadcast persists, replay reads, clear propagates
* build_replay_store auto-selection -- redis available, no redis sqlite, neither memory
"""

from __future__ import annotations

import asyncio
import json
from collections import deque
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from agentic_v2.server import replay_store as replay_store_module
from agentic_v2.server.replay_store import (
    _REDIS_AVAILABLE,
    _SQLITE_AVAILABLE,
    InMemoryReplayStore,
    ReplayStore,
    SqliteReplayStore,
    build_replay_store,
)
from agentic_v2.server.websocket import ConnectionManager

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SAMPLE_EVENT: dict[str, Any] = {
    "type": "workflow_end",
    "run_id": "run-test",
    "status": "success",
    "timestamp": "2026-05-01T00:00:00Z",
}


def _event(seq: int) -> dict[str, Any]:
    return {
        "type": "workflow_end",
        "run_id": f"run-{seq}",
        "status": "success",
        "timestamp": "2026-05-01T00:00:00Z",
    }


def _mock_ws() -> AsyncMock:
    ws = AsyncMock()
    ws.accept = AsyncMock()
    ws.send_json = AsyncMock()
    return ws


class _FakeSettings:
    """Minimal settings stub for build_replay_store tests."""

    def __init__(
        self,
        backend: str = "memory",
        redis_url: str | None = None,
        ttl: int = 14400,
        max_events: int = 500,
        sqlite_path: str = ".agentic_replay.db",
    ) -> None:
        self.replay_store_backend = backend
        self.redis_url = redis_url
        self.replay_store_ttl = ttl
        self.replay_store_max_events = max_events
        self.replay_sqlite_path = sqlite_path


# ---------------------------------------------------------------------------
# InMemoryReplayStore
# ---------------------------------------------------------------------------


class TestInMemoryReplayStore:
    """Unit tests for InMemoryReplayStore."""

    @pytest.mark.asyncio
    async def test_append_and_get_events(self) -> None:
        """Append() stores events retrievable by get_events()."""
        store = InMemoryReplayStore()
        await store.append("run-1", _event(0))
        await store.append("run-1", _event(1))

        events = await store.get_events("run-1")
        assert len(events) == 2
        assert events[0] == _event(0)
        assert events[1] == _event(1)

    @pytest.mark.asyncio
    async def test_get_events_ordering(self) -> None:
        """get_events() returns events in insertion order."""
        store = InMemoryReplayStore()
        for i in range(5):
            await store.append("run-ord", _event(i))

        events = await store.get_events("run-ord")
        for i, ev in enumerate(events):
            assert ev["run_id"] == f"run-{i}"

    @pytest.mark.asyncio
    async def test_get_events_empty(self) -> None:
        """get_events() returns empty list for unknown run_id."""
        store = InMemoryReplayStore()
        assert await store.get_events("nonexistent") == []

    @pytest.mark.asyncio
    async def test_clear_removes_events(self) -> None:
        """Clear() removes all events for a run."""
        store = InMemoryReplayStore()
        await store.append("run-1", _event(0))
        await store.clear("run-1")
        assert await store.get_events("run-1") == []

    @pytest.mark.asyncio
    async def test_clear_nonexistent_no_error(self) -> None:
        """Clear() on unknown run_id doesn't raise."""
        store = InMemoryReplayStore()
        await store.clear("no-such-run")  # must not raise

    @pytest.mark.asyncio
    async def test_max_events_cap(self) -> None:
        """Oldest events are evicted when max_events is exceeded."""
        store = InMemoryReplayStore(max_events=3)
        for i in range(5):
            await store.append("run-1", _event(i))

        events = await store.get_events("run-1")
        assert len(events) == 3
        # oldest two (0 and 1) should be gone
        run_ids = [e["run_id"] for e in events]
        assert "run-0" not in run_ids
        assert "run-1" not in run_ids
        assert "run-4" in run_ids

    @pytest.mark.asyncio
    async def test_separate_run_ids_isolated(self) -> None:
        """Events for different run_ids don't bleed into each other."""
        store = InMemoryReplayStore()
        await store.append("run-a", _event(0))
        await store.append("run-b", _event(1))

        assert len(await store.get_events("run-a")) == 1
        assert len(await store.get_events("run-b")) == 1

    @pytest.mark.asyncio
    async def test_close_is_noop(self) -> None:
        """Close() does not raise."""
        store = InMemoryReplayStore()
        await store.close()

    def test_implements_protocol(self) -> None:
        """InMemoryReplayStore satisfies the ReplayStore Protocol."""
        store = InMemoryReplayStore()
        assert isinstance(store, ReplayStore)


# ---------------------------------------------------------------------------
# RedisReplayStore — requires fakeredis
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _REDIS_AVAILABLE, reason="redis package not installed")
class TestRedisReplayStore:
    """Unit tests for RedisReplayStore using fakeredis."""

    @pytest.fixture
    async def redis_store(self):
        """Provide a RedisReplayStore backed by fakeredis FakeAsyncRedis."""
        import fakeredis

        from agentic_v2.server.replay_store import RedisReplayStore

        store = RedisReplayStore(
            redis_url="redis://fake",
            max_events=10,
            ttl_seconds=60,
        )
        fake_server = fakeredis.FakeServer()
        fake_client = fakeredis.FakeAsyncRedis(
            server=fake_server, decode_responses=True
        )
        store._client = fake_client
        store._connected = True
        yield store
        await store.close()

    @pytest.mark.asyncio
    async def test_append_and_get_events(self, redis_store) -> None:
        """Append() stores events retrievable by get_events()."""
        await redis_store.append("run-1", _event(0))
        await redis_store.append("run-1", _event(1))

        events = await redis_store.get_events("run-1")
        assert len(events) == 2
        assert events[0] == _event(0)
        assert events[1] == _event(1)

    @pytest.mark.asyncio
    async def test_get_events_ordering(self, redis_store) -> None:
        """Events come back in RPUSH insertion order."""
        for i in range(5):
            await redis_store.append("run-ord", _event(i))

        events = await redis_store.get_events("run-ord")
        for i, ev in enumerate(events):
            assert ev["run_id"] == f"run-{i}"

    @pytest.mark.asyncio
    async def test_get_events_empty(self, redis_store) -> None:
        """get_events() returns [] for unknown run."""
        assert await redis_store.get_events("no-such-run") == []

    @pytest.mark.asyncio
    async def test_clear(self, redis_store) -> None:
        """Clear() deletes the Redis List key."""
        await redis_store.append("run-1", _event(0))
        await redis_store.clear("run-1")
        assert await redis_store.get_events("run-1") == []

    @pytest.mark.asyncio
    async def test_max_events_ltrim(self, redis_store) -> None:
        """LTRIM enforces the per-run event cap."""
        for i in range(15):
            await redis_store.append("run-cap", _event(i))

        events = await redis_store.get_events("run-cap")
        assert len(events) == 10  # max_events=10
        # Oldest events should have been trimmed away
        assert events[-1]["run_id"] == "run-14"

    @pytest.mark.asyncio
    async def test_disconnected_store_is_noop(self) -> None:
        """All operations are no-ops when not connected."""
        from agentic_v2.server.replay_store import RedisReplayStore

        store = RedisReplayStore(redis_url="redis://localhost:6379/0")
        # _connected defaults to False, no client
        await store.append("run-1", _event(0))  # must not raise
        assert await store.get_events("run-1") == []
        await store.clear("run-1")  # must not raise
        await store.close()  # must not raise

    @pytest.mark.asyncio
    async def test_corrupt_event_skipped(self, redis_store) -> None:
        """A corrupt JSON value in Redis is skipped, others returned."""
        key = "agentic:replay:run-corrupt"
        # Manually push bad JSON alongside a good entry directly on the client
        await redis_store._client.rpush(key, "not-valid-json", json.dumps(_event(0)))

        events = await redis_store.get_events("run-corrupt")
        # Only the valid entry should be returned
        assert len(events) == 1
        assert events[0] == _event(0)

    def test_implements_protocol(self) -> None:
        """RedisReplayStore satisfies the ReplayStore Protocol."""
        from agentic_v2.server.replay_store import RedisReplayStore

        store = RedisReplayStore(redis_url="redis://localhost:6379/0")
        assert isinstance(store, ReplayStore)


# ---------------------------------------------------------------------------
# SqliteReplayStore — requires aiosqlite
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _SQLITE_AVAILABLE, reason="aiosqlite not installed")
class TestSqliteReplayStore:
    """Unit tests for SqliteReplayStore using a temporary database file."""

    @pytest.fixture
    async def sqlite_store(self, tmp_path):
        """Provide a SqliteReplayStore backed by a temp file."""
        db_path = str(tmp_path / "replay_test.db")
        store = await SqliteReplayStore.connect(db_path=db_path, max_events=10)
        yield store
        await store.close()

    @pytest.mark.asyncio
    async def test_concurrent_appends_all_stored_in_order(self, tmp_path) -> None:
        """Gathered appends to one run are all stored with contiguous seq.

        Regression for FIX #10: append() read MAX(seq)+1 and INSERTed
        without serialisation, so concurrent appends collided on the
        primary key and the losing events were dropped with only a log
        warning.
        """
        count = 50
        store = await SqliteReplayStore.connect(
            db_path=str(tmp_path / "replay_concurrent.db"), max_events=count * 2
        )
        try:
            await asyncio.gather(
                *(store.append("run-c", {"type": "step", "n": n}) for n in range(count))
            )

            events = await store.get_events("run-c")
            assert len(events) == count
            assert sorted(e["n"] for e in events) == list(range(count))

            async with store._db.execute(
                "SELECT seq FROM replay_events WHERE run_id = ? ORDER BY seq",
                ("run-c",),
            ) as cursor:
                seqs = [row[0] for row in await cursor.fetchall()]
            assert seqs == list(range(count))
        finally:
            await store.close()

    @pytest.mark.asyncio
    async def test_append_and_get_events(self, sqlite_store) -> None:
        """Append() stores events retrievable by get_events()."""
        await sqlite_store.append("run-1", _event(0))
        await sqlite_store.append("run-1", _event(1))

        events = await sqlite_store.get_events("run-1")
        assert len(events) == 2
        assert events[0] == _event(0)
        assert events[1] == _event(1)

    @pytest.mark.asyncio
    async def test_get_events_ordering(self, sqlite_store) -> None:
        """Events come back in seq (insertion) order."""
        for i in range(5):
            await sqlite_store.append("run-ord", _event(i))

        events = await sqlite_store.get_events("run-ord")
        for i, ev in enumerate(events):
            assert ev["run_id"] == f"run-{i}"

    @pytest.mark.asyncio
    async def test_get_events_empty(self, sqlite_store) -> None:
        """get_events() returns [] for unknown run."""
        assert await sqlite_store.get_events("no-such-run") == []

    @pytest.mark.asyncio
    async def test_clear(self, sqlite_store) -> None:
        """Clear() deletes all rows for a run."""
        await sqlite_store.append("run-1", _event(0))
        await sqlite_store.clear("run-1")
        assert await sqlite_store.get_events("run-1") == []

    @pytest.mark.asyncio
    async def test_clear_nonexistent_no_error(self, sqlite_store) -> None:
        """Clear() on unknown run_id doesn't raise."""
        await sqlite_store.clear("ghost-run")

    @pytest.mark.asyncio
    async def test_max_events_cap(self, sqlite_store) -> None:
        """Oldest events are purged beyond max_events."""
        for i in range(15):
            await sqlite_store.append("run-cap", _event(i))

        events = await sqlite_store.get_events("run-cap")
        assert len(events) <= 10

    @pytest.mark.asyncio
    async def test_separate_run_ids_isolated(self, sqlite_store) -> None:
        """Events for different run_ids don't bleed into each other."""
        await sqlite_store.append("run-a", _event(0))
        await sqlite_store.append("run-b", _event(1))

        assert len(await sqlite_store.get_events("run-a")) == 1
        assert len(await sqlite_store.get_events("run-b")) == 1

    @pytest.mark.asyncio
    async def test_close_is_safe(self, sqlite_store) -> None:
        """Close() releases resources without error."""
        await sqlite_store.close()
        # Second close should also be safe
        await sqlite_store.close()

    @pytest.mark.asyncio
    async def test_connect_raises_without_aiosqlite(self) -> None:
        """SqliteReplayStore.connect raises RuntimeError when aiosqlite absent."""
        import agentic_v2.server.replay_store as module

        original = module._SQLITE_AVAILABLE
        module._SQLITE_AVAILABLE = False
        try:
            with pytest.raises(RuntimeError, match="aiosqlite"):
                await SqliteReplayStore.connect()
        finally:
            module._SQLITE_AVAILABLE = original

    def test_implements_protocol(self) -> None:
        """SqliteReplayStore satisfies the ReplayStore Protocol."""
        store = SqliteReplayStore()
        assert isinstance(store, ReplayStore)

    @pytest.mark.asyncio
    async def test_corrupt_event_skipped(self, sqlite_store: SqliteReplayStore) -> None:
        """A corrupt JSON row in SQLite is skipped while valid rows are returned."""
        import time

        await sqlite_store.append("run-corrupt", {"type": "step_start", "seq": 0})
        await sqlite_store.flush()
        assert sqlite_store._db is not None
        await sqlite_store._db.execute(
            "INSERT INTO replay_events (run_id, seq, event, created_at) VALUES (?, ?, ?, ?)",
            ("run-corrupt", 1, "{not-valid-json", time.time()),
        )
        await sqlite_store._db.commit()
        sqlite_store._seq_cache.pop("run-corrupt", None)
        await sqlite_store.append("run-corrupt", {"type": "step_end", "seq": 2})

        events = await sqlite_store.get_events("run-corrupt")
        assert events == [
            {"type": "step_start", "seq": 0},
            {"type": "step_end", "seq": 2},
        ]


# ---------------------------------------------------------------------------
# SqliteReplayStore retention (lazy expiry sweep)
# ---------------------------------------------------------------------------


class _FakeTime:
    """Stand-in for replay_store's ``time`` module: a hand-advanced clock.

    The retention sweep compares each row's ``created_at`` stamp against
    ``time.time()``; both sites live in ``replay_store``, so rebinding that
    module's ``time`` attribute makes retention "elapse" only when a test
    says so. Real sleeps raced the wall clock — a stalled CI runner could
    age a *fresh* event past the 50ms retention window between its append
    and the assertion reading it back (the flake this replaces).
    """

    def __init__(self, start: float = 1_000_000.0) -> None:
        self.now = start

    def time(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.mark.skipif(not _SQLITE_AVAILABLE, reason="aiosqlite not installed")
class TestSqliteReplayStoreRetention:
    """Tests for the lazy retention sweep on SqliteReplayStore.

    Rows are purged during append()/get_events()/_initialize() rather
    than via a background sweep thread. The store's clock is replaced by
    :class:`_FakeTime`, so tests advance time deterministically instead of
    sleeping — no wall-clock dependence, no real waiting.
    """

    _RETENTION = 60.0

    @pytest.fixture
    def clock(self, monkeypatch: pytest.MonkeyPatch) -> _FakeTime:
        """Swap replay_store's time source for a manual clock."""
        fake = _FakeTime()
        monkeypatch.setattr(replay_store_module, "time", fake)
        return fake

    @pytest.fixture
    async def store(self, tmp_path, clock):
        """Provide a SqliteReplayStore driven by the fake clock."""
        db_path = str(tmp_path / "retention_test.db")
        instance = await SqliteReplayStore.connect(
            db_path=db_path, retention_seconds=self._RETENTION
        )
        yield instance
        await instance.close()

    @pytest.mark.asyncio
    async def test_events_survive_within_grace_window(self, store, clock) -> None:
        """An event younger than retention survives every sweep trigger."""
        await store.append("run-1", _event(0))
        clock.advance(self._RETENTION / 2)

        assert await store.get_events("run-1") == [_event(0)]

    @pytest.mark.asyncio
    async def test_events_purged_after_retention_via_append(self, store, clock) -> None:
        """A later append() call sweeps rows that outlived retention_seconds."""
        await store.append("run-1", _event(0))
        clock.advance(self._RETENTION + 1)

        # A second run's append triggers the lazy sweep; run-1's stale row
        # must be gone even though this append targets a different run_id.
        # run-2's row is appended at the *current* fake instant, so it can
        # never expire before the read below — the race the old sleep-based
        # version left open.
        await store.append("run-2", _event(1))

        assert await store.get_events("run-1") == []
        assert await store.get_events("run-2") == [_event(1)]

    @pytest.mark.asyncio
    async def test_events_purged_after_retention_via_get_events(
        self, store, clock
    ) -> None:
        """get_events() alone (no new append) also converges on the sweep."""
        await store.append("run-1", _event(0))
        clock.advance(self._RETENTION + 1)

        assert await store.get_events("run-1") == []

    @pytest.mark.asyncio
    async def test_zero_retention_disables_sweep(self, tmp_path, clock) -> None:
        """retention_seconds=0 (or negative) disables the sweep entirely."""
        db_path = str(tmp_path / "no_retention.db")
        no_retention_store = await SqliteReplayStore.connect(
            db_path=db_path, retention_seconds=0
        )
        try:
            await no_retention_store.append("run-1", _event(0))
            clock.advance(self._RETENTION * 100)
            assert await no_retention_store.get_events("run-1") == [_event(0)]
        finally:
            await no_retention_store.close()

    @pytest.mark.asyncio
    async def test_initialize_sweeps_pre_existing_expired_rows(
        self, tmp_path, clock
    ) -> None:
        """A fresh connect() call sweeps rows already expired on disk.

        Simulates a process restart: the first store instance writes an
        event, retention elapses, then a *second* store instance opens the
        same file — its own _initialize() sweep (not just append/get_events)
        must purge the stale row.
        """
        db_path = str(tmp_path / "restart_test.db")
        first_store = await SqliteReplayStore.connect(
            db_path=db_path, retention_seconds=self._RETENTION
        )
        try:
            await first_store.append("run-1", _event(0))
        finally:
            await first_store.close()

        clock.advance(self._RETENTION + 1)

        second_store = await SqliteReplayStore.connect(
            db_path=db_path, retention_seconds=self._RETENTION
        )
        try:
            assert await second_store.get_events("run-1") == []
        finally:
            await second_store.close()


# ---------------------------------------------------------------------------
# SqliteReplayStore indexing, single-commit throttling, and read-only reads
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _SQLITE_AVAILABLE, reason="aiosqlite not installed")
class TestSqliteReplayStorePerformanceAndIndexing:
    """Regression tests for created_at indexing, throttled purges, and pure reads."""

    @pytest.mark.asyncio
    async def test_expiration_delete_uses_created_at_index(self, tmp_path) -> None:
        """EXPLAIN QUERY PLAN for TTL DELETE uses idx_replay_created_at, not SCAN."""
        db_path = str(tmp_path / "indexed.db")
        store = await SqliteReplayStore.connect(db_path=db_path)
        try:
            async with store._db.execute(
                "EXPLAIN QUERY PLAN DELETE FROM replay_events WHERE created_at < ?",
                (0.0,),
            ) as cursor:
                rows = await cursor.fetchall()
            plan_text = " ".join(str(row["detail"]) for row in rows)
            assert "idx_replay_created_at" in plan_text
            assert "SCAN replay_events" not in plan_text
        finally:
            await store.close()

    @pytest.mark.asyncio
    async def test_existing_db_upgrades_idempotently_with_created_at_index(
        self, tmp_path
    ) -> None:
        """Connecting to a legacy DB without idx_replay_created_at creates it cleanly."""
        import aiosqlite

        db_path = str(tmp_path / "legacy.db")
        async with aiosqlite.connect(db_path) as conn:
            await conn.executescript("""
                CREATE TABLE replay_events (
                    run_id    TEXT    NOT NULL,
                    seq       INTEGER NOT NULL,
                    event     TEXT    NOT NULL,
                    created_at REAL   NOT NULL,
                    PRIMARY KEY (run_id, seq)
                );
                INSERT INTO replay_events (run_id, seq, event, created_at)
                VALUES ('run-legacy', 0, '{"type": "step"}', 9999999999.0);
                """)
            await conn.commit()

        store = await SqliteReplayStore.connect(db_path=db_path)
        try:
            async with store._db.execute(
                "EXPLAIN QUERY PLAN DELETE FROM replay_events WHERE created_at < ?",
                (0.0,),
            ) as cursor:
                rows = await cursor.fetchall()
            plan_text = " ".join(str(row["detail"]) for row in rows)
            assert "idx_replay_created_at" in plan_text
            events = await store.get_events("run-legacy")
            assert events == [{"type": "step"}]
        finally:
            await store.close()

    @pytest.mark.asyncio
    async def test_append_single_commit_guards_cap_and_throttles_ttl(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """append() commits once per event, skips cap/TTL deletes on typical events,
        and runs TTL purge inside the same commit when interval or write count elapses.
        """
        clock = _FakeTime()
        monkeypatch.setattr(replay_store_module, "time", clock)

        db_path = str(tmp_path / "single_commit.db")
        store = await SqliteReplayStore.connect(
            db_path=db_path, max_events=3, retention_seconds=60.0
        )
        try:
            executed_sql: list[str] = []
            commit_count = 0
            orig_execute = store._db.execute
            orig_commit = store._db.commit

            def spy_execute(sql: str, *args: Any, **kwargs: Any) -> Any:
                executed_sql.append(sql)
                return orig_execute(sql, *args, **kwargs)

            async def spy_commit() -> Any:
                nonlocal commit_count
                commit_count += 1
                return await orig_commit()

            monkeypatch.setattr(store._db, "execute", spy_execute)
            monkeypatch.setattr(store._db, "commit", spy_commit)

            # Events 0..2 (< max_events=3) within throttle window: batched into 1 commit, no DELETEs
            executed_sql.clear()
            commit_count = 0
            for i in range(3):
                await store.append("run-1", _event(i))
            await store.flush()
            assert commit_count == 1
            assert not any("DELETE" in s.upper() for s in executed_sql)

            # Event 3 (next_seq == max_events == 3): cap DELETE runs, still 1 commit, no TTL DELETE
            executed_sql.clear()
            commit_count = 0
            await store.append("run-1", _event(3))
            await store.flush()
            assert commit_count == 1
            delete_stmts = [s for s in executed_sql if "DELETE" in s.upper()]
            assert len(delete_stmts) == 1
            assert "OFFSET" in delete_stmts[0]

            # Advance past retention/throttle interval: TTL DELETE runs in the same single commit
            clock.advance(61.0)
            executed_sql.clear()
            commit_count = 0
            await store.append("run-2", _event(10))
            await store.flush()
            assert commit_count == 1
            delete_stmts = [s for s in executed_sql if "DELETE" in s.upper()]
            assert len(delete_stmts) == 1
            assert "created_at < ?" in delete_stmts[0]
            assert await store.get_events("run-1") == []
            assert await store.get_events("run-2") == [_event(10)]
        finally:
            await store.close()

    @pytest.mark.asyncio
    async def test_append_purge_throttled_by_write_threshold_and_short_retention(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """TTL purge triggers when write threshold elapses or short retention expires."""
        clock = _FakeTime()
        monkeypatch.setattr(replay_store_module, "time", clock)
        monkeypatch.setattr(replay_store_module, "_DEFAULT_PURGE_WRITE_THRESHOLD", 4)

        db_path = str(tmp_path / "threshold.db")
        store = await SqliteReplayStore.connect(
            db_path=db_path, max_events=50, retention_seconds=0.5
        )
        try:
            executed_sql: list[str] = []
            orig_execute = store._db.execute

            def spy_execute(sql: str, *args: Any, **kwargs: Any) -> Any:
                executed_sql.append(sql)
                return orig_execute(sql, *args, **kwargs)

            monkeypatch.setattr(store._db, "execute", spy_execute)

            # 3 writes within short retention (0.5s): no TTL purge yet
            for i in range(3):
                executed_sql.clear()
                await store.append("run-w", _event(i))
                await store.flush()
                assert not any("created_at < ?" in s for s in executed_sql)

            # 4th write hits write threshold -> triggers TTL purge
            executed_sql.clear()
            await store.append("run-w", _event(3))
            await store.flush()
            assert any("created_at < ?" in s for s in executed_sql)

            # Advance past short retention (0.5s < default 60s interval) -> triggers TTL purge
            clock.advance(0.6)
            executed_sql.clear()
            await store.append("run-fresh", _event(4))
            await store.flush()
            assert any("created_at < ?" in s for s in executed_sql)
            assert await store.get_events("run-w") == []
            assert await store.get_events("run-fresh") == [_event(4)]
        finally:
            await store.close()

    @pytest.mark.asyncio
    async def test_get_events_is_read_only_and_filters_expired(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """get_events() executes zero writes/commits and filters out expired rows."""
        clock = _FakeTime()
        monkeypatch.setattr(replay_store_module, "time", clock)

        db_path = str(tmp_path / "readonly_read.db")
        store = await SqliteReplayStore.connect(db_path=db_path, retention_seconds=60.0)
        try:
            await store.append("run-1", _event(0))
            await store.flush()
            clock.advance(61.0)

            executed_sql: list[str] = []
            commit_count = 0
            orig_execute = store._db.execute
            orig_commit = store._db.commit

            def spy_execute(sql: str, *args: Any, **kwargs: Any) -> Any:
                executed_sql.append(sql)
                return orig_execute(sql, *args, **kwargs)

            async def spy_commit() -> Any:
                nonlocal commit_count
                commit_count += 1
                return await orig_commit()

            monkeypatch.setattr(store._db, "execute", spy_execute)
            monkeypatch.setattr(store._db, "commit", spy_commit)

            events = await store.get_events("run-1")
            assert events == []
            assert commit_count == 0
            assert len(executed_sql) == 1
            assert executed_sql[0].lstrip().upper().startswith("SELECT")
            assert not any("DELETE" in s.upper() for s in executed_sql)

            # Confirm the expired row was not deleted by get_events (pure read)
            async with orig_execute(
                "SELECT COUNT(*) FROM replay_events WHERE run_id = ?", ("run-1",)
            ) as cursor:
                row = await cursor.fetchone()
                assert row is not None and row[0] == 1
        finally:
            await store.close()

    @pytest.mark.asyncio
    async def test_multi_run_append_and_replay_latency_improves_over_unindexed_pattern(
        self, tmp_path
    ) -> None:
        """Indexed + throttled SqliteReplayStore beats the legacy unindexed/2-commit pattern."""
        import time as real_time

        import aiosqlite

        num_runs = 6
        events_per_run = 500
        payload = {"type": "step", "status": "running", "data": "x" * 64}

        # --- Legacy baseline pattern (unindexed created_at, unconditional cap DELETE,
        #     per-event TTL DELETE + 2 commits, per-read TTL DELETE + commit) ---
        legacy_db = await aiosqlite.connect(":memory:")
        legacy_db.row_factory = aiosqlite.Row
        try:
            await legacy_db.executescript("""
                CREATE TABLE replay_events (
                    run_id    TEXT    NOT NULL,
                    seq       INTEGER NOT NULL,
                    event     TEXT    NOT NULL,
                    created_at REAL   NOT NULL,
                    PRIMARY KEY (run_id, seq)
                );
                CREATE INDEX idx_replay_run_id ON replay_events (run_id, seq);
                """)
            await legacy_db.commit()

            t0 = real_time.perf_counter()
            for r in range(num_runs):
                run_id = f"run-{r}"
                for _ in range(events_per_run):
                    serialized = json.dumps(payload)
                    async with legacy_db.execute(
                        "SELECT COALESCE(MAX(seq), -1) + 1 FROM replay_events WHERE run_id = ?",
                        (run_id,),
                    ) as cur:
                        row = await cur.fetchone()
                        next_seq = row[0] if row else 0
                    now = real_time.time()
                    await legacy_db.execute(
                        "INSERT INTO replay_events (run_id, seq, event, created_at) VALUES (?, ?, ?, ?)",
                        (run_id, next_seq, serialized, now),
                    )
                    await legacy_db.execute(
                        """
                        DELETE FROM replay_events
                        WHERE run_id = ?
                          AND seq < (
                              SELECT seq FROM replay_events
                              WHERE run_id = ?
                              ORDER BY seq DESC
                              LIMIT 1 OFFSET ?
                          )
                        """,
                        (run_id, run_id, events_per_run - 1),
                    )
                    await legacy_db.commit()
                    await legacy_db.execute(
                        "DELETE FROM replay_events WHERE created_at < ?",
                        (now - 3600.0,),
                    )
                    await legacy_db.commit()
            legacy_append_s = real_time.perf_counter() - t0

            t1 = real_time.perf_counter()
            for _ in range(5):
                for r in range(num_runs):
                    await legacy_db.execute(
                        "DELETE FROM replay_events WHERE created_at < ?",
                        (real_time.time() - 3600.0,),
                    )
                    await legacy_db.commit()
                    async with legacy_db.execute(
                        "SELECT event FROM replay_events WHERE run_id = ? ORDER BY seq ASC",
                        (f"run-{r}",),
                    ) as cur:
                        rows = await cur.fetchall()
                    decoded = [json.loads(row[0]) for row in rows]
                    assert len(decoded) == events_per_run
            legacy_read_s = real_time.perf_counter() - t1
        finally:
            await legacy_db.close()

        # --- Optimized SqliteReplayStore (same :memory: backend to isolate SQL overhead) ---
        store = SqliteReplayStore(
            db_path=str(tmp_path / "unused.db"),
            max_events=events_per_run,
            retention_seconds=3600.0,
        )
        store._db = await aiosqlite.connect(":memory:")
        store._db.row_factory = aiosqlite.Row
        await store._db.executescript(replay_store_module._SQLITE_DDL)
        await store._db.commit()
        await store._purge_expired()
        try:
            t2 = real_time.perf_counter()
            for r in range(num_runs):
                run_id = f"run-{r}"
                for _ in range(events_per_run):
                    await store.append(run_id, payload)
            await store.flush()
            opt_append_s = real_time.perf_counter() - t2

            t3 = real_time.perf_counter()
            for _ in range(5):
                for r in range(num_runs):
                    events = await store.get_events(f"run-{r}")
                    assert len(events) == events_per_run
            opt_read_s = real_time.perf_counter() - t3
        finally:
            await store.close()

        assert opt_append_s < legacy_append_s
        assert opt_read_s < legacy_read_s

    @pytest.mark.asyncio
    async def test_initialize_configures_wal_normal_and_busy_timeout(
        self, tmp_path
    ) -> None:
        """_initialize() sets PRAGMA journal_mode=WAL, synchronous=NORMAL, busy_timeout=5000."""
        db_path = str(tmp_path / "wal_pragmas.db")
        store = await SqliteReplayStore.connect(db_path=db_path)
        try:
            async with store._db.execute("PRAGMA journal_mode") as cur:
                journal_row = await cur.fetchone()
            async with store._db.execute("PRAGMA synchronous") as cur:
                sync_row = await cur.fetchone()
            async with store._db.execute("PRAGMA busy_timeout") as cur:
                timeout_row = await cur.fetchone()

            assert journal_row is not None and str(journal_row[0]).lower() == "wal"
            # SQLite synchronous=NORMAL is 1
            assert sync_row is not None and int(sync_row[0]) == 1
            assert timeout_row is not None and int(timeout_row[0]) == 5000
        finally:
            await store.close()

    @pytest.mark.asyncio
    async def test_sequence_cache_queries_max_seq_once_per_unseen_run(
        self, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Sequence cache loads MAX(seq) from SQLite only once per unseen run."""
        db_path = str(tmp_path / "seq_cache.db")
        store = await SqliteReplayStore.connect(db_path=db_path, max_events=100)
        try:
            max_seq_queries: list[str] = []
            orig_execute = store._db.execute

            def spy_execute(sql: str, *args: Any, **kwargs: Any) -> Any:
                if "MAX(seq)" in sql:
                    max_seq_queries.append(sql)
                return orig_execute(sql, *args, **kwargs)

            monkeypatch.setattr(store._db, "execute", spy_execute)

            for i in range(10):
                await store.append("run-a", {"type": "step", "n": i})
                await store.append("run-b", {"type": "step", "n": i})
            await store.flush()

            for i in range(10, 20):
                await store.append("run-a", {"type": "step", "n": i})
                await store.append("run-b", {"type": "step", "n": i})
            await store.flush()

            assert len(max_seq_queries) == 2
            assert [e["n"] for e in await store.get_events("run-a")] == list(range(20))
            assert [e["n"] for e in await store.get_events("run-b")] == list(range(20))
        finally:
            await store.close()

    @pytest.mark.asyncio
    async def test_bounded_write_queue_drops_oldest_with_warning(
        self, tmp_path, caplog
    ) -> None:
        """When the write queue is full, oldest pending events are dropped with a warning."""
        db_path = str(tmp_path / "bounded_queue.db")
        store = await SqliteReplayStore.connect(
            db_path=db_path,
            max_events=50,
            max_queue_size=3,
            batch_size=10,
            flush_interval_seconds=10.0,
        )
        try:
            with caplog.at_level("WARNING"):
                # Enqueue 5 events without yielding so the queue hits max_queue_size=3
                for i in range(5):
                    await store.append("run-q", {"type": "step", "n": i})

            events = await store.get_events("run-q")
            assert [e["n"] for e in events] == [2, 3, 4]
            warning_text = " ".join(
                r.message for r in caplog.records if r.levelname == "WARNING"
            )
            assert "write queue full" in warning_text.lower()
        finally:
            await store.close()

    @pytest.mark.asyncio
    async def test_concurrent_multi_run_appends_contiguous_seqs_and_immediate_reads(
        self, tmp_path
    ) -> None:
        """Concurrent appends across multiple runs have contiguous seqs and read-your-writes."""
        num_runs = 5
        events_per_run = 30
        db_path = str(tmp_path / "multi_run_concurrent.db")
        store = await SqliteReplayStore.connect(
            db_path=db_path, max_events=events_per_run * 2
        )
        try:
            coros = [
                store.append(f"run-{r}", {"type": "step", "run": r, "n": n})
                for n in range(events_per_run)
                for r in range(num_runs)
            ]
            await asyncio.gather(*coros)

            for r in range(num_runs):
                run_id = f"run-{r}"
                events = await store.get_events(run_id)
                assert len(events) == events_per_run
                assert sorted(e["n"] for e in events) == list(range(events_per_run))
                async with store._db.execute(
                    "SELECT seq FROM replay_events WHERE run_id = ? ORDER BY seq",
                    (run_id,),
                ) as cur:
                    seqs = [row[0] for row in await cur.fetchall()]
                assert seqs == list(range(events_per_run))
        finally:
            await store.close()

    @pytest.mark.asyncio
    async def test_close_drains_queued_batches_before_closing_sqlite(
        self, tmp_path
    ) -> None:
        """close() flushes queued batches to disk before closing the SQLite connection."""
        db_path = str(tmp_path / "drain_on_close.db")
        store = await SqliteReplayStore.connect(
            db_path=db_path,
            max_events=100,
            batch_size=1000,
            flush_interval_seconds=60.0,
        )
        for i in range(12):
            await store.append("run-drain", {"type": "step", "n": i})
        await store.close()

        reopened = await SqliteReplayStore.connect(db_path=db_path, max_events=100)
        try:
            events = await reopened.get_events("run-drain")
            assert [e["n"] for e in events] == list(range(12))
        finally:
            await reopened.close()

    @pytest.mark.asyncio
    async def test_batched_wal_multi_run_broadcast_benchmark(self, tmp_path) -> None:
        """Batched WAL SqliteReplayStore beats rollback-journal per-event commit on p95 & total time."""
        import time as real_time

        import aiosqlite

        num_runs = 4
        events_per_run = 60

        def _make_valid_event(run_id: str, idx: int) -> dict[str, Any]:
            return {
                "type": "step_complete",
                "run_id": run_id,
                "step": f"step-{idx}",
                "status": "success",
                "duration_ms": 12.5,
                "timestamp": "2026-05-01T00:00:00Z",
            }

        def _p95(samples: list[float]) -> float:
            ordered = sorted(samples)
            index = min(len(ordered) - 1, int(len(ordered) * 0.95))
            return ordered[index]

        # --- Baseline: rollback-journal DELETE + synchronous=FULL + per-event lock/commit ---
        baseline_db_path = str(tmp_path / "baseline_rollback.db")
        baseline_db = await aiosqlite.connect(baseline_db_path)
        baseline_db.row_factory = aiosqlite.Row
        await baseline_db.execute("PRAGMA journal_mode=DELETE")
        await baseline_db.execute("PRAGMA synchronous=FULL")
        await baseline_db.executescript(replay_store_module._SQLITE_DDL)
        await baseline_db.commit()
        baseline_lock = asyncio.Lock()

        class _RollbackBaselineStore:
            async def append(self, run_id: str, event: dict[str, Any]) -> None:
                async with baseline_lock:
                    serialized = json.dumps(event)
                    now = real_time.time()
                    async with baseline_db.execute(
                        "SELECT COALESCE(MAX(seq), -1) + 1 FROM replay_events WHERE run_id = ?",
                        (run_id,),
                    ) as cur:
                        row = await cur.fetchone()
                        next_seq = row[0] if row else 0
                    await baseline_db.execute(
                        "INSERT INTO replay_events (run_id, seq, event, created_at) "
                        "VALUES (?, ?, ?, ?)",
                        (run_id, next_seq, serialized, now),
                    )
                    await baseline_db.commit()

            async def get_events(self, run_id: str) -> list[dict[str, Any]]:
                return []

            async def clear(self, run_id: str) -> None:
                return None

            async def close(self) -> None:
                await baseline_db.close()

        baseline_store = _RollbackBaselineStore()
        baseline_mgr = ConnectionManager(replay_store=baseline_store)
        baseline_latencies: list[float] = []
        for r in range(num_runs):
            baseline_mgr.register_sse_listener(f"run-{r}", asyncio.Queue(maxsize=200))

        async def _run_baseline(run_idx: int) -> None:
            run_id = f"run-{run_idx}"
            for i in range(events_per_run):
                t_start = real_time.perf_counter()
                await baseline_mgr.broadcast(run_id, _make_valid_event(run_id, i))
                baseline_latencies.append(real_time.perf_counter() - t_start)

        try:
            t0 = real_time.perf_counter()
            await asyncio.gather(*(_run_baseline(r) for r in range(num_runs)))
            baseline_wall_s = real_time.perf_counter() - t0
        finally:
            await baseline_store.close()

        # --- Optimized: WAL mode + batched background writer ---
        wal_db_path = str(tmp_path / "optimized_wal.db")
        wal_store = await SqliteReplayStore.connect(
            db_path=wal_db_path, max_events=events_per_run * 2
        )
        wal_mgr = ConnectionManager(replay_store=wal_store)
        wal_latencies: list[float] = []
        for r in range(num_runs):
            wal_mgr.register_sse_listener(f"run-{r}", asyncio.Queue(maxsize=200))

        async def _run_wal(run_idx: int) -> None:
            run_id = f"run-{run_idx}"
            for i in range(events_per_run):
                t_start = real_time.perf_counter()
                await wal_mgr.broadcast(run_id, _make_valid_event(run_id, i))
                wal_latencies.append(real_time.perf_counter() - t_start)

        try:
            t1 = real_time.perf_counter()
            await asyncio.gather(*(_run_wal(r) for r in range(num_runs)))
            await wal_store.flush()
            wal_wall_s = real_time.perf_counter() - t1

            for r in range(num_runs):
                stored = await wal_store.get_events(f"run-{r}")
                assert len(stored) == events_per_run
        finally:
            await wal_store.close()

        assert _p95(wal_latencies) < _p95(baseline_latencies)
        assert wal_wall_s < baseline_wall_s


# ---------------------------------------------------------------------------
# SqliteReplayStore absolute path resolution
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _SQLITE_AVAILABLE, reason="aiosqlite not installed")
class TestSqliteAbsolutePathResolution:
    """Tests for the absolute-path default (never the process CWD)."""

    def test_default_sqlite_path_is_absolute(self) -> None:
        """DEFAULT_SQLITE_PATH is an absolute path, not CWD-relative."""
        from agentic_v2.server.replay_store import DEFAULT_SQLITE_PATH

        assert DEFAULT_SQLITE_PATH.is_absolute()
        assert DEFAULT_SQLITE_PATH.name == ".agentic_replay.db"

    def test_bare_default_filename_resolves_to_default_path(self) -> None:
        """The bare REPLAY_DB_FILENAME resolves to DEFAULT_SQLITE_PATH, not CWD."""
        from agentic_v2.server.replay_store import (
            DEFAULT_SQLITE_PATH,
            REPLAY_DB_FILENAME,
            _resolve_absolute_sqlite_path,
        )

        resolved = _resolve_absolute_sqlite_path(REPLAY_DB_FILENAME)

        assert resolved == DEFAULT_SQLITE_PATH
        assert resolved.is_absolute()

    def test_explicit_absolute_path_is_honoured(self, tmp_path) -> None:
        """An explicit absolute path override passes through unchanged."""
        from agentic_v2.server.replay_store import _resolve_absolute_sqlite_path

        explicit = tmp_path / "custom.db"

        resolved = _resolve_absolute_sqlite_path(str(explicit))

        assert resolved == explicit.resolve()

    def test_relative_override_is_still_absolute(self) -> None:
        """A custom relative path is resolved to an absolute path too.

        Only the bare default filename is anchored at the repo root; any
        other relative path a caller supplies is resolved against the
        current directory (ordinary Path.resolve() semantics) — but the
        result is still guaranteed absolute, never left relative.
        """
        from agentic_v2.server.replay_store import _resolve_absolute_sqlite_path

        resolved = _resolve_absolute_sqlite_path("some/custom/relative.db")

        assert resolved.is_absolute()

    @pytest.mark.asyncio
    async def test_connect_creates_missing_parent_directory(self, tmp_path) -> None:
        """Connect() creates the parent directory for a not-yet-existing path."""
        nested_path = tmp_path / "does" / "not" / "exist" / "replay.db"
        assert not nested_path.parent.exists()

        instance = await SqliteReplayStore.connect(db_path=str(nested_path))
        try:
            assert nested_path.parent.exists()
            assert instance.db_path.is_absolute()
        finally:
            await instance.close()

    @pytest.mark.asyncio
    async def test_settings_override_flows_through_build_replay_store(
        self, tmp_path
    ) -> None:
        """A custom replay_sqlite_path setting is honoured, not the default."""
        custom_path = tmp_path / "settings_override" / "custom_replay.db"
        settings = _FakeSettings(backend="sqlite", sqlite_path=str(custom_path))

        instance = await build_replay_store(settings)
        try:
            assert isinstance(instance, SqliteReplayStore)
            assert instance.db_path == custom_path.resolve()
            assert custom_path.parent.exists()
        finally:
            await instance.close()

    @pytest.mark.asyncio
    async def test_empty_settings_path_falls_back_to_default(self) -> None:
        """An empty replay_sqlite_path setting resolves to the absolute default.

        Mirrors Settings.replay_sqlite_path's new default of "" (empty
        string) rather than a bare relative filename.
        """
        from agentic_v2.server.replay_store import DEFAULT_SQLITE_PATH

        settings = _FakeSettings(backend="sqlite", sqlite_path="")

        instance = await build_replay_store(settings)
        try:
            assert isinstance(instance, SqliteReplayStore)
            assert instance.db_path == DEFAULT_SQLITE_PATH
        finally:
            await instance.close()


# ---------------------------------------------------------------------------
# SqliteReplayStore init-failure fallback logging
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _SQLITE_AVAILABLE, reason="aiosqlite not installed")
class TestSqliteInitFailureFallback:
    """Tests that a SQLite init failure logs a loud WARNING and falls back.

    ``build_replay_store`` must never propagate a SQLite init error to the
    caller — the operational contract (documented on ReplayStore) is that a
    misconfigured/unwritable backend degrades to InMemoryReplayStore rather
    than crashing the WebSocket manager at startup.
    """

    @pytest.mark.asyncio
    async def test_explicit_sqlite_backend_falls_back_on_init_failure(
        self, monkeypatch: pytest.MonkeyPatch, caplog
    ) -> None:
        """Backend='sqlite' with a failing connect() logs a warning + falls back."""
        import agentic_v2.server.replay_store as module

        async def _raising_connect(*args: Any, **kwargs: Any) -> SqliteReplayStore:
            raise OSError("disk full")

        monkeypatch.setattr(module.SqliteReplayStore, "connect", _raising_connect)

        settings = _FakeSettings(backend="sqlite", sqlite_path="/some/bad/path.db")
        with caplog.at_level("WARNING"):
            store = await build_replay_store(settings)

        assert isinstance(store, InMemoryReplayStore)
        warning_text = " ".join(
            record.message for record in caplog.records if record.levelname == "WARNING"
        )
        assert "sqlite" in warning_text.lower()
        assert "disk full" in warning_text
        assert "/some/bad/path.db" in warning_text

    @pytest.mark.asyncio
    async def test_auto_backend_falls_back_on_sqlite_init_failure(
        self, monkeypatch: pytest.MonkeyPatch, caplog
    ) -> None:
        """Auto mode logs a warning with path context when SQLite init fails."""
        import agentic_v2.server.replay_store as module

        orig_redis_available = module._REDIS_AVAILABLE
        module._REDIS_AVAILABLE = False  # force past Redis straight to SQLite

        async def _raising_connect(*args: Any, **kwargs: Any) -> SqliteReplayStore:
            raise RuntimeError("permission denied")

        monkeypatch.setattr(module.SqliteReplayStore, "connect", _raising_connect)
        try:
            settings = _FakeSettings(
                backend="auto", redis_url=None, sqlite_path="/no/write/access.db"
            )
            with caplog.at_level("WARNING"):
                store = await build_replay_store(settings)

            assert isinstance(store, InMemoryReplayStore)
            warning_text = " ".join(
                record.message
                for record in caplog.records
                if record.levelname == "WARNING"
            )
            assert "permission denied" in warning_text
            assert "/no/write/access.db" in warning_text
        finally:
            module._REDIS_AVAILABLE = orig_redis_available


# ---------------------------------------------------------------------------
# ConnectionManager integration
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not _SQLITE_AVAILABLE, reason="aiosqlite not installed")
class TestSqliteBatchFailures:
    """A failed batch neither loses events it can still write nor hangs a flush."""

    @pytest.mark.asyncio
    async def test_batch_survives_another_process_writing_the_same_run(
        self, tmp_path: Any
    ) -> None:
        db_path = tmp_path / "shared.db"
        first = await SqliteReplayStore.connect(db_path=db_path)
        second = await SqliteReplayStore.connect(db_path=db_path)
        try:
            await first.append("run-1", {"from": "first", "n": 0})
            await first.flush()
            await second.append("run-1", {"from": "second", "n": 1})
            await second.flush()
            await first.append("run-1", {"from": "first", "n": 2})

            assert [e["n"] for e in await first.get_events("run-1")] == [0, 1, 2]
        finally:
            await first.close()
            await second.close()

    @pytest.mark.asyncio
    async def test_flush_requested_during_a_failing_commit_does_not_hang(
        self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store = await SqliteReplayStore.connect(
            db_path=tmp_path / "failing.db", flush_interval_seconds=0
        )
        commit_started = asyncio.Event()
        fail_commit = asyncio.Event()

        async def _failing_commit(_batch: list[tuple[str, str, float]]) -> None:
            commit_started.set()
            await fail_commit.wait()
            raise RuntimeError("commit failed")

        monkeypatch.setattr(store, "_commit_batch", _failing_commit)
        try:
            await store.append("run-1", {"n": 0})
            await asyncio.wait_for(commit_started.wait(), timeout=2.0)
            flush_task = asyncio.create_task(store.flush())
            await asyncio.sleep(0)
            fail_commit.set()

            with pytest.raises(RuntimeError, match="commit failed"):
                await asyncio.wait_for(flush_task, timeout=2.0)
        finally:
            await store.close()


class TestConnectionManagerWithReplayStore:
    """Integration tests: ConnectionManager + replay store backend."""

    def _valid_event(self, seq: int = 0) -> dict[str, Any]:
        return {
            "type": "workflow_end",
            "run_id": f"run-{seq}",
            "status": "success",
            "timestamp": "2026-05-01T00:00:00Z",
        }

    @pytest.mark.asyncio
    async def test_broadcast_persists_to_store(self) -> None:
        """Broadcast() calls _replay_store.append()."""
        store = InMemoryReplayStore(max_events=100)
        mgr = ConnectionManager(replay_store=store)

        event = self._valid_event(0)
        await mgr.broadcast("run-1", event)

        stored = await store.get_events("run-1")
        assert len(stored) == 1
        assert stored[0] == event

    @pytest.mark.asyncio
    async def test_broadcast_persistence_failure_does_not_crash(self) -> None:
        """Broadcast() continues even if the store raises."""
        bad_store = MagicMock()
        bad_store.append = AsyncMock(side_effect=RuntimeError("store down"))
        mgr = ConnectionManager(replay_store=bad_store)

        # Must not raise
        await mgr.broadcast("run-1", self._valid_event(0))
        # In-memory buffer still updated
        assert len(mgr.event_buffers["run-1"]) == 1

    @pytest.mark.asyncio
    async def test_replay_reads_from_store(self) -> None:
        """Replay() sends events retrieved from the durable store."""
        store = InMemoryReplayStore(max_events=100)
        # Pre-populate the store but NOT the in-memory buffer
        await store.append("run-1", self._valid_event(0))
        await store.append("run-1", self._valid_event(1))

        mgr = ConnectionManager(replay_store=store)
        ws = _mock_ws()
        await mgr.replay(ws, "run-1")

        assert ws.send_json.await_count == 2

    @pytest.mark.asyncio
    async def test_replay_falls_back_to_memory_when_store_empty(self) -> None:
        """Replay() falls back to event_buffers when store returns nothing."""
        store = InMemoryReplayStore(max_events=100)
        mgr = ConnectionManager(replay_store=store)

        # Populate only the in-memory buffer
        event = self._valid_event(0)
        mgr.event_buffers["run-1"] = deque([event], maxlen=100)

        ws = _mock_ws()
        await mgr.replay(ws, "run-1")

        ws.send_json.assert_awaited_once_with(event)

    @pytest.mark.asyncio
    async def test_replay_store_error_falls_back_to_memory(self) -> None:
        """Replay() falls back to memory when store.get_events raises."""
        bad_store = MagicMock()
        bad_store.get_events = AsyncMock(side_effect=RuntimeError("store down"))
        mgr = ConnectionManager(replay_store=bad_store)

        event = self._valid_event(0)
        mgr.event_buffers["run-1"] = deque([event], maxlen=100)

        ws = _mock_ws()
        await mgr.replay(ws, "run-1")

        ws.send_json.assert_awaited_once_with(event)

    @pytest.mark.asyncio
    async def test_clear_buffer_also_clears_store(self) -> None:
        """clear_buffer() schedules a clear on the durable store."""
        store = InMemoryReplayStore(max_events=100)
        mgr = ConnectionManager(replay_store=store)
        await mgr.broadcast("run-1", self._valid_event(0))

        mgr.clear_buffer("run-1")
        # Give the scheduled coroutine a chance to run
        await asyncio.sleep(0)

        assert await store.get_events("run-1") == []
        assert "run-1" not in mgr.event_buffers

    @pytest.mark.asyncio
    async def test_default_store_is_in_memory(self) -> None:
        """ConnectionManager defaults to InMemoryReplayStore."""
        mgr = ConnectionManager()
        assert isinstance(mgr._replay_store, InMemoryReplayStore)

    @pytest.mark.asyncio
    async def test_broadcast_still_updates_in_memory_buffer(self) -> None:
        """Broadcast() always updates the hot in-memory deque too."""
        store = InMemoryReplayStore(max_events=100)
        mgr = ConnectionManager(replay_store=store)

        event = self._valid_event(0)
        await mgr.broadcast("run-1", event)

        assert len(mgr.event_buffers["run-1"]) == 1
        assert mgr.event_buffers["run-1"][0] == event

    @pytest.mark.asyncio
    async def test_multiple_broadcasts_accumulate_in_store(self) -> None:
        """Multiple broadcasts accumulate in the durable store."""
        store = InMemoryReplayStore(max_events=100)
        mgr = ConnectionManager(replay_store=store)

        for i in range(5):
            await mgr.broadcast("run-1", self._valid_event(i))

        stored = await store.get_events("run-1")
        assert len(stored) == 5

    @pytest.mark.asyncio
    async def test_client_connecting_during_a_broadcast_still_gets_the_event(
        self,
    ) -> None:
        """An event reaches a client that joins while the event is being stored."""
        append_started = asyncio.Event()
        release_append = asyncio.Event()

        class _PausingReplayStore(InMemoryReplayStore):
            async def append(self, run_id: str, event: dict[str, Any]) -> None:
                append_started.set()
                await release_append.wait()
                await super().append(run_id, event)

        store = _PausingReplayStore()
        await InMemoryReplayStore.append(store, "run-join", self._valid_event(0))
        mgr = ConnectionManager(replay_store=store)
        event = self._valid_event(1)
        broadcast_task = asyncio.create_task(mgr.broadcast("run-join", event))
        ws = _mock_ws()
        try:
            await asyncio.wait_for(append_started.wait(), timeout=2.0)
            await mgr.connect(ws, "run-join")
            await mgr.replay(ws, "run-join")
            release_append.set()
            await broadcast_task

            sent = [call.args[0] for call in ws.send_json.await_args_list]
            assert sent == [self._valid_event(0), event]
        finally:
            release_append.set()
            await broadcast_task
            mgr.disconnect(ws, "run-join")

    @pytest.mark.asyncio
    async def test_lifespan_shutdown_closes_websocket_replay_store(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Server lifespan shutdown closes websocket.manager's replay store after cancel_all."""
        from fastapi import FastAPI

        from agentic_v2.server import lifespan as lifespan_mod

        call_order: list[str] = []

        async def _fake_init_store() -> None:
            call_order.append("init_store")

        async def _fake_close_store() -> None:
            call_order.append("close_store")

        async def _fake_cancel_all() -> None:
            call_order.append("cancel_all")

        monkeypatch.setattr(
            lifespan_mod.websocket.manager, "initialize_store", _fake_init_store
        )
        monkeypatch.setattr(
            lifespan_mod.websocket.manager, "close_store", _fake_close_store
        )
        monkeypatch.setattr(lifespan_mod.run_registry, "cancel_all", _fake_cancel_all)
        monkeypatch.setattr(lifespan_mod, "_validate_selected_adapter", lambda: None)
        monkeypatch.setattr(lifespan_mod, "_probe_llm_providers", lambda: None)

        app = FastAPI()
        async with lifespan_mod.lifespan(app):
            assert "init_store" in call_order
            assert "close_store" not in call_order

        assert "cancel_all" in call_order
        assert "close_store" in call_order
        assert call_order.index("cancel_all") < call_order.index("close_store")


# ---------------------------------------------------------------------------
# build_replay_store auto-selection logic
# ---------------------------------------------------------------------------


class TestBuildReplayStoreAutoSelection:
    """Tests for the factory function's backend selection logic."""

    @pytest.mark.asyncio
    async def test_explicit_memory_backend(self) -> None:
        """Backend='memory' always returns InMemoryReplayStore."""
        settings = _FakeSettings(backend="memory")
        store = await build_replay_store(settings)
        assert isinstance(store, InMemoryReplayStore)
        await store.close()

    @pytest.mark.asyncio
    async def test_explicit_redis_without_url_falls_back_to_memory(self) -> None:
        """Backend='redis' without redis_url falls back to InMemoryReplayStore."""
        settings = _FakeSettings(backend="redis", redis_url=None)
        store = await build_replay_store(settings)
        assert isinstance(store, InMemoryReplayStore)
        await store.close()

    @pytest.mark.asyncio
    @pytest.mark.skipif(not _SQLITE_AVAILABLE, reason="aiosqlite not installed")
    async def test_explicit_sqlite_backend(self, tmp_path) -> None:
        """Backend='sqlite' returns SqliteReplayStore."""
        db_path = str(tmp_path / "test_auto.db")
        settings = _FakeSettings(backend="sqlite", sqlite_path=db_path)
        store = await build_replay_store(settings)
        assert isinstance(store, SqliteReplayStore)
        await store.close()

    @pytest.mark.asyncio
    async def test_auto_no_redis_no_sqlite_uses_memory(self) -> None:
        """auto mode: neither Redis nor SQLite available → InMemoryReplayStore."""
        import agentic_v2.server.replay_store as module

        orig_redis = module._REDIS_AVAILABLE
        orig_sqlite = module._SQLITE_AVAILABLE
        module._REDIS_AVAILABLE = False
        module._SQLITE_AVAILABLE = False
        try:
            settings = _FakeSettings(backend="auto", redis_url=None)
            store = await build_replay_store(settings)
            assert isinstance(store, InMemoryReplayStore)
            await store.close()
        finally:
            module._REDIS_AVAILABLE = orig_redis
            module._SQLITE_AVAILABLE = orig_sqlite

    @pytest.mark.asyncio
    @pytest.mark.skipif(not _SQLITE_AVAILABLE, reason="aiosqlite not installed")
    async def test_auto_no_redis_sqlite_available_uses_sqlite(self, tmp_path) -> None:
        """auto mode: no Redis but SQLite available → SqliteReplayStore."""
        import agentic_v2.server.replay_store as module

        orig_redis = module._REDIS_AVAILABLE
        module._REDIS_AVAILABLE = False
        try:
            db_path = str(tmp_path / "test_auto_sqlite.db")
            settings = _FakeSettings(
                backend="auto", redis_url=None, sqlite_path=db_path
            )
            store = await build_replay_store(settings)
            assert isinstance(store, SqliteReplayStore)
            await store.close()
        finally:
            module._REDIS_AVAILABLE = orig_redis

    @pytest.mark.asyncio
    @pytest.mark.skipif(not _REDIS_AVAILABLE, reason="redis not installed")
    async def test_auto_redis_available_but_connection_fails_tries_sqlite(
        self, tmp_path
    ) -> None:
        """auto mode: Redis url set but connection fails → tries next backend."""
        import agentic_v2.server.replay_store as module

        orig_sqlite = module._SQLITE_AVAILABLE
        module._SQLITE_AVAILABLE = False  # also disable sqlite to force memory
        try:
            settings = _FakeSettings(
                backend="auto",
                redis_url="redis://127.0.0.1:19999/0",  # nothing listening
            )
            store = await build_replay_store(settings)
            # Should have fallen all the way through to memory
            assert isinstance(store, InMemoryReplayStore)
            await store.close()
        finally:
            module._SQLITE_AVAILABLE = orig_sqlite

    @pytest.mark.asyncio
    @pytest.mark.skipif(not _REDIS_AVAILABLE, reason="redis package not installed")
    async def test_auto_redis_connected_uses_redis(self) -> None:
        """auto mode: Redis url set and connection succeeds → RedisReplayStore."""
        import fakeredis

        from agentic_v2.server.replay_store import RedisReplayStore

        settings = _FakeSettings(
            backend="auto",
            redis_url="redis://fake",
        )

        fake_server = fakeredis.FakeServer()
        fake_client = fakeredis.FakeAsyncRedis(
            server=fake_server, decode_responses=True
        )

        async def fake_connect(
            redis_url: str,
            max_events: int = 500,
            ttl_seconds: int = 14400,
        ) -> RedisReplayStore:
            store = RedisReplayStore(
                redis_url=redis_url,
                max_events=max_events,
                ttl_seconds=ttl_seconds,
            )
            store._client = fake_client
            store._connected = True
            return store

        import agentic_v2.server.replay_store as module

        original_connect = module.RedisReplayStore.connect
        module.RedisReplayStore.connect = staticmethod(fake_connect)  # type: ignore[method-assign]
        try:
            store = await build_replay_store(settings)
            assert isinstance(store, RedisReplayStore)
            await store.close()
        finally:
            module.RedisReplayStore.connect = original_connect  # type: ignore[method-assign]


# ---------------------------------------------------------------------------
# initialize_store on ConnectionManager
# ---------------------------------------------------------------------------


class TestConnectionManagerInitializeStore:
    """Tests for ConnectionManager.initialize_store()."""

    @pytest.mark.asyncio
    async def test_initialize_store_sets_in_memory_by_default(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """initialize_store() sets InMemoryReplayStore when backend='memory'."""
        monkeypatch.setenv("REPLAY_STORE_BACKEND", "memory")
        # Bust the lru_cache so monkeypatched env is visible
        from agentic_v2.settings import get_settings

        get_settings.cache_clear()
        try:
            mgr = ConnectionManager()
            await mgr.initialize_store()
            assert isinstance(mgr._replay_store, InMemoryReplayStore)
        finally:
            get_settings.cache_clear()

    @pytest.mark.asyncio
    async def test_initialize_store_falls_back_on_settings_error(self) -> None:
        """initialize_store() keeps existing store when settings loading fails."""
        mgr = ConnectionManager()

        import agentic_v2.server.replay_store as rs_module

        original_build = rs_module.build_replay_store

        async def raising_build(settings: Any) -> ReplayStore:
            raise RuntimeError("settings broken")

        rs_module.build_replay_store = raising_build  # type: ignore[assignment]
        try:
            await mgr.initialize_store()
            assert isinstance(mgr._replay_store, InMemoryReplayStore)
        finally:
            rs_module.build_replay_store = original_build  # type: ignore[assignment]
