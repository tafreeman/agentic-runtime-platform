"""Durable replay-buffer backends for per-run WebSocket event history.

Late-connecting WebSocket clients need to catch up on events they missed.
This module provides three backends, selectable via ``Settings.replay_store_backend``:

* **RedisReplayStore** -- uses a Redis List (``RPUSH`` / ``LRANGE``) so that any
  worker in a multi-process deployment can serve a full replay.  Events are
  JSON-serialized and capped with ``LTRIM``.  Keys expire automatically via TTL.

* **SqliteReplayStore** -- async SQLite via ``aiosqlite``; suitable for a
  single-node dev setup that wants event history to survive a restart without
  requiring Redis.  The database path defaults to an ABSOLUTE path anchored at
  the repo root (:data:`DEFAULT_SQLITE_PATH`), never the process CWD -- see
  ADR context in ``Settings.replay_sqlite_path``.  Rows older than
  ``retention_seconds`` are purged at startup (``_initialize``) and via
  throttled sweeps during ``append`` (inside the same commit), while
  ``get_events`` stays read-only and filters out expired rows.

* **InMemoryReplayStore** -- wraps a plain ``collections.deque``; zero
  dependencies, zero durability.  Used when neither Redis nor SQLite is
  available or desired.

Usage::

    from agentic_v2.server.replay_store import build_replay_store
    from agentic_v2.settings import get_settings

    store = await build_replay_store(get_settings())
    await store.append("run-abc", {"type": "step_start", ...})
    events = await store.get_events("run-abc")
    await store.clear("run-abc")
    await store.close()
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from collections import deque
from pathlib import Path
from typing import Any, Final, Protocol, runtime_checkable

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Optional Redis import guard — mirrors redis_state.py pattern
# ---------------------------------------------------------------------------
try:
    import redis.asyncio as aioredis
    from redis.asyncio import ConnectionPool as AsyncConnectionPool
    from redis.exceptions import ConnectionError as RedisConnectionError
    from redis.exceptions import RedisError

    _REDIS_AVAILABLE = True
except ImportError:
    _REDIS_AVAILABLE = False
    aioredis = None  # type: ignore[assignment]
    AsyncConnectionPool = None  # type: ignore[assignment,misc]
    RedisConnectionError = ConnectionError  # type: ignore[assignment,misc]
    RedisError = Exception  # type: ignore[assignment,misc]

# ---------------------------------------------------------------------------
# Optional aiosqlite import guard
# ---------------------------------------------------------------------------
try:
    import aiosqlite

    _SQLITE_AVAILABLE = True
except ImportError:
    _SQLITE_AVAILABLE = False
    aiosqlite = None  # type: ignore[assignment]

# ---------------------------------------------------------------------------
# Key constants
# ---------------------------------------------------------------------------
REPLAY_DB_FILENAME: Final[str] = ".agentic_replay.db"

# Anchor the default SQLite path at the repo root, not the process CWD.
# Mirrors run_logger.py's DEFAULT_RUNS_DIR: replay_store.py lives at
# agentic_v2/server/replay_store.py (same depth as agentic_v2/workflows/
# run_logger.py), so parents[3] resolves to the repo root in both the
# installed package and an editable/worktree checkout.
DEFAULT_SQLITE_PATH: Final[Path] = (
    Path(__file__).resolve().parents[3] / REPLAY_DB_FILENAME
)

_REDIS_KEY_PREFIX = "agentic:replay:"
_DEFAULT_MAX_EVENTS: int = 500
_DEFAULT_TTL_SECONDS: int = 14400  # 4 hours — RedisReplayStore native EXPIRE
_DEFAULT_RETENTION_SECONDS: int = 3600  # 1 hour — grace period post-completion
_DEFAULT_PURGE_INTERVAL_SECONDS: float = 60.0
_DEFAULT_PURGE_WRITE_THRESHOLD: int = 250
_DEFAULT_BATCH_SIZE: int = 64
_DEFAULT_FLUSH_INTERVAL_SECONDS: float = 0.01
_DEFAULT_MAX_QUEUE_SIZE: int = 4096


def _resolve_absolute_sqlite_path(db_path: str | Path) -> Path:
    """Resolve *db_path* to an absolute path, anchoring relative input at the repo root
    instead of the process CWD.

    An explicitly absolute path (or one already resolving to
    :data:`DEFAULT_SQLITE_PATH`, e.g. the bare default filename) is honoured
    as-is other than being made absolute; a genuinely different relative
    path is still resolved against the current directory via
    :meth:`Path.resolve` (Pydantic settings and callers that pass a custom
    relative path get ordinary CWD-relative semantics -- only the *default*
    is required to be CWD-independent).

    Args:
        db_path: Caller-supplied path, typically ``Settings.replay_sqlite_path``
            or the ``REPLAY_DB_FILENAME`` default.

    Returns:
        An absolute :class:`~pathlib.Path`.
    """
    path = Path(db_path)
    if not path.is_absolute() and str(path) == REPLAY_DB_FILENAME:
        return DEFAULT_SQLITE_PATH
    return path.resolve()


# ---------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------


@runtime_checkable
class ReplayStore(Protocol):
    """Async protocol for a per-run event replay buffer.

    All methods are fire-and-forget-safe from the caller's perspective:
    implementations must catch their own errors and never propagate them
    to the broadcast path.
    """

    async def append(self, run_id: str, event: dict[str, Any]) -> None:
        """Persist a single event for *run_id*.

        Args:
            run_id: Workflow run identifier.
            event: JSON-serializable event dict.
        """
        ...

    async def get_events(self, run_id: str) -> list[dict[str, Any]]:
        """Return all events for *run_id* in insertion order.

        Args:
            run_id: Workflow run identifier.

        Returns:
            Ordered list of event dicts; empty list if none exist.
        """
        ...

    async def clear(self, run_id: str) -> None:
        """Delete all stored events for *run_id*.

        Args:
            run_id: Workflow run identifier.
        """
        ...

    async def close(self) -> None:
        """Release any held resources (connection pools, file handles)."""
        ...


# ---------------------------------------------------------------------------
# InMemoryReplayStore
# ---------------------------------------------------------------------------


class InMemoryReplayStore:
    """Zero-dependency in-process replay store backed by a ``deque``.

    Not durable across restarts, not shared across workers.  Use as
    a last-resort fallback when neither Redis nor SQLite is available.

    Attributes:
        max_events: Maximum events retained per run (oldest are evicted).
    """

    def __init__(self, max_events: int = _DEFAULT_MAX_EVENTS) -> None:
        """Initialise the store.

        Args:
            max_events: Per-run event cap.  Older entries are evicted
                automatically by the underlying ``deque(maxlen=...)``.
        """
        self.max_events = max_events
        self._buffers: dict[str, deque[dict[str, Any]]] = {}

    async def append(self, run_id: str, event: dict[str, Any]) -> None:
        """Append *event* to the in-memory buffer for *run_id*.

        Args:
            run_id: Workflow run identifier.
            event: JSON-serializable event dict.
        """
        if run_id not in self._buffers:
            self._buffers[run_id] = deque(maxlen=self.max_events)
        self._buffers[run_id].append(event)

    async def get_events(self, run_id: str) -> list[dict[str, Any]]:
        """Return buffered events for *run_id*.

        Args:
            run_id: Workflow run identifier.

        Returns:
            List of events in insertion order.
        """
        return list(self._buffers.get(run_id, []))

    async def clear(self, run_id: str) -> None:
        """Remove the buffer for *run_id*.

        Args:
            run_id: Workflow run identifier.
        """
        self._buffers.pop(run_id, None)

    async def close(self) -> None:
        """No-op — nothing to release."""


# ---------------------------------------------------------------------------
# RedisReplayStore
# ---------------------------------------------------------------------------


class RedisReplayStore:
    """Redis-backed durable replay store using a Redis List per run.

    Events are stored under the key ``agentic:replay:{run_id}`` as a JSON
    list.  ``RPUSH`` appends; ``LTRIM`` enforces the cap; ``EXPIRE`` sets the
    TTL.  ``LRANGE 0 -1`` retrieves all events in order.

    Falls back gracefully — on any Redis error the method logs a warning and
    returns a safe value rather than propagating to the broadcast path.

    Attributes:
        redis_url: Redis connection URL.
        max_events: Per-run event cap enforced via ``LTRIM``.
        ttl_seconds: Key TTL; refreshed on every ``append``.
    """

    def __init__(
        self,
        redis_url: str,
        max_events: int = _DEFAULT_MAX_EVENTS,
        ttl_seconds: int = _DEFAULT_TTL_SECONDS,
    ) -> None:
        """Initialise but do not connect yet; call :meth:`connect` first.

        Args:
            redis_url: Redis connection URL.
            max_events: Maximum events retained per run key.
            ttl_seconds: Key TTL in seconds.
        """
        self.redis_url = redis_url
        self.max_events = max_events
        self.ttl_seconds = ttl_seconds
        self._pool: Any = None
        self._client: Any = None
        self._connected: bool = False

    @classmethod
    async def connect(
        cls,
        redis_url: str,
        max_events: int = _DEFAULT_MAX_EVENTS,
        ttl_seconds: int = _DEFAULT_TTL_SECONDS,
    ) -> RedisReplayStore:
        """Create a store and establish the Redis connection.

        Args:
            redis_url: Redis connection URL.
            max_events: Per-run event cap.
            ttl_seconds: Key TTL in seconds.

        Returns:
            A connected store, or a disconnected store on failure (graceful
            degradation — callers should check :attr:`is_connected`).
        """
        store = cls(redis_url=redis_url, max_events=max_events, ttl_seconds=ttl_seconds)
        if not _REDIS_AVAILABLE:
            logger.warning(
                "redis package not installed; RedisReplayStore will not persist events"
            )
            return store
        await store._establish_connection()
        return store

    async def _establish_connection(self) -> None:
        """Create pool, client, verify ping."""
        try:
            self._pool = AsyncConnectionPool.from_url(
                self.redis_url,
                decode_responses=True,
                max_connections=10,
            )
            self._client = aioredis.Redis(connection_pool=self._pool)
            await self._client.ping()
            self._connected = True
            logger.info(
                "RedisReplayStore connected: url=%s max_events=%d ttl=%ds",
                self.redis_url,
                self.max_events,
                self.ttl_seconds,
            )
        except (RedisError, OSError) as exc:
            logger.warning(
                "RedisReplayStore connection failed (%s); events will not be persisted",
                exc,
            )
            self._connected = False
            self._client = None
            self._pool = None

    @property
    def is_connected(self) -> bool:
        """Whether the store has an active Redis connection."""
        return self._connected

    def _make_key(self, run_id: str) -> str:
        """Build the full Redis key for a run."""
        return f"{_REDIS_KEY_PREFIX}{run_id}"

    async def append(self, run_id: str, event: dict[str, Any]) -> None:
        """Append *event* to the Redis List for *run_id*.

        Uses a pipeline to atomically: RPUSH the serialized event, LTRIM to
        enforce the cap, and EXPIRE to refresh the TTL.

        Args:
            run_id: Workflow run identifier.
            event: JSON-serializable event dict.
        """
        if not self._connected or self._client is None:
            return

        key = self._make_key(run_id)
        try:
            serialized = json.dumps(event)
            async with self._client.pipeline(transaction=False) as pipe:
                pipe.rpush(key, serialized)
                # LTRIM keeps indices 0..(max_events-1), evicting oldest
                pipe.ltrim(key, -self.max_events, -1)
                pipe.expire(key, self.ttl_seconds)
                await pipe.execute()
        except (RedisError, OSError, json.JSONDecodeError) as exc:
            logger.warning("RedisReplayStore.append failed for run %s: %s", run_id, exc)
            self._handle_connection_loss(exc)

    async def get_events(self, run_id: str) -> list[dict[str, Any]]:
        """Retrieve all events for *run_id* from Redis.

        Args:
            run_id: Workflow run identifier.

        Returns:
            Ordered list of event dicts; empty on error or miss.
        """
        if not self._connected or self._client is None:
            return []

        key = self._make_key(run_id)
        try:
            raw_list: list[str] = await self._client.lrange(key, 0, -1)
            result: list[dict[str, Any]] = []
            for raw in raw_list:
                try:
                    result.append(json.loads(raw))
                except json.JSONDecodeError:
                    logger.warning(
                        "RedisReplayStore: corrupt event in key=%s, skipping", key
                    )
            return result
        except (RedisError, OSError) as exc:
            logger.warning(
                "RedisReplayStore.get_events failed for run %s: %s", run_id, exc
            )
            self._handle_connection_loss(exc)
            return []

    async def clear(self, run_id: str) -> None:
        """Delete the Redis List for *run_id*.

        Args:
            run_id: Workflow run identifier.
        """
        if not self._connected or self._client is None:
            return

        key = self._make_key(run_id)
        try:
            await self._client.delete(key)
        except (RedisError, OSError) as exc:
            logger.warning("RedisReplayStore.clear failed for run %s: %s", run_id, exc)
            self._handle_connection_loss(exc)

    def _handle_connection_loss(self, exc: BaseException) -> None:
        """Mark disconnected on connection-class errors."""
        if isinstance(exc, (RedisConnectionError, OSError)):
            logger.error(
                "RedisReplayStore: connection lost, replay persistence disabled: %s",
                exc,
            )
            self._connected = False

    async def close(self) -> None:
        """Close the Redis connection pool."""
        if self._client is not None:
            try:
                await self._client.aclose()
            except (RedisError, OSError) as exc:
                logger.debug("Error closing replay_store Redis client: %s", exc)
            except Exception:
                logger.exception("Unexpected error closing replay_store Redis client")
            self._client = None
        if self._pool is not None:
            try:
                await self._pool.disconnect()
            except (RedisError, OSError) as exc:
                logger.debug("Error disconnecting replay_store Redis pool: %s", exc)
            except Exception:
                logger.exception(
                    "Unexpected error disconnecting replay_store Redis pool"
                )
            self._pool = None
        self._connected = False


# ---------------------------------------------------------------------------
# SqliteReplayStore
# ---------------------------------------------------------------------------

_SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS replay_events (
    run_id    TEXT    NOT NULL,
    seq       INTEGER NOT NULL,
    event     TEXT    NOT NULL,
    created_at REAL   NOT NULL,
    PRIMARY KEY (run_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_replay_created_at ON replay_events (created_at);
"""


class SqliteReplayStore:
    """Async SQLite-backed replay store using ``aiosqlite``.

    Events are stored in a local ``replay_events`` table ordered by an
    auto-incremented sequence number.  The database file is created
    automatically on first use, resolved to an ABSOLUTE path so it never
    depends on the process's current working directory (see
    :data:`DEFAULT_SQLITE_PATH`).

    Rows older than ``retention_seconds`` are purged once at
    ``_initialize()`` and lazily via throttled sweeps inside ``append()``
    transactions rather than via a background sweep thread/task, while
    ``get_events()`` remains read-only and filters out expired rows.  This
    bounds unbounded disk growth (the operational gap this store used to
    have relative to :class:`RedisReplayStore`, which sets a native key
    TTL) while keeping the store dependency-free of any scheduler.

    Attributes:
        db_path: Absolute filesystem path to the SQLite database file.
        max_events: Maximum events retained per run (oldest purged on append).
        retention_seconds: Age (seconds, by ``created_at``) beyond which rows
            are purged regardless of the per-run event cap.
    """

    def __init__(
        self,
        db_path: str | Path = REPLAY_DB_FILENAME,
        max_events: int = _DEFAULT_MAX_EVENTS,
        retention_seconds: float = _DEFAULT_RETENTION_SECONDS,
        *,
        batch_size: int = _DEFAULT_BATCH_SIZE,
        flush_interval_seconds: float = _DEFAULT_FLUSH_INTERVAL_SECONDS,
        max_queue_size: int = _DEFAULT_MAX_QUEUE_SIZE,
    ) -> None:
        """Initialise the store.  Call :meth:`connect` before use.

        Args:
            db_path: Path to the SQLite database file. A relative path (or
                the bare default filename) is resolved against
                :data:`DEFAULT_SQLITE_PATH`'s parent (the repo root) rather
                than the process CWD.
            max_events: Per-run event cap.
            retention_seconds: Age beyond which rows are purged lazily.
                ``float`` (not just whole seconds) so tests can inject a
                sub-second retention instead of sleeping for real minutes.
            batch_size: Maximum number of queued events committed per
                background transaction.
            flush_interval_seconds: Maximum delay before the background
                writer commits a partial batch.
            max_queue_size: Upper bound on pending queued events; when full,
                the oldest pending event is dropped with a warning log.
        """
        self.db_path = _resolve_absolute_sqlite_path(db_path)
        self.max_events = max_events
        self.retention_seconds = retention_seconds
        self._batch_size = max(1, batch_size)
        self._flush_interval_seconds = max(0.0, flush_interval_seconds)
        self._max_queue_size = max(1, max_queue_size)
        self._db: Any = None
        # Serialises SQLite write transactions between the background writer
        # and explicit clear() operations.
        self._db_lock = asyncio.Lock()
        # In-memory per-run sequence cache: run_id -> last assigned seq.
        # Loaded once from SQLite per unseen run and incremented in memory.
        self._seq_cache: dict[str, int] = {}
        # Bounded FIFO queue of (run_id, serialized_json, created_at).
        self._write_queue: deque[tuple[str, str, float]] = deque()
        self._wake_event: asyncio.Event | None = None
        self._writer_task: asyncio.Task[None] | None = None
        self._flush_waiters: list[asyncio.Future[None]] = []
        self._writing: bool = False
        self._closing: bool = False
        self._last_purge_at: float = 0.0
        self._writes_since_purge: int = 0

    @classmethod
    async def connect(
        cls,
        db_path: str | Path = REPLAY_DB_FILENAME,
        max_events: int = _DEFAULT_MAX_EVENTS,
        retention_seconds: float = _DEFAULT_RETENTION_SECONDS,
        *,
        batch_size: int = _DEFAULT_BATCH_SIZE,
        flush_interval_seconds: float = _DEFAULT_FLUSH_INTERVAL_SECONDS,
        max_queue_size: int = _DEFAULT_MAX_QUEUE_SIZE,
    ) -> SqliteReplayStore:
        """Create and initialise the SQLite store.

        Args:
            db_path: Path to the SQLite database file (see :meth:`__init__`).
            max_events: Per-run event cap.
            retention_seconds: Age beyond which rows are purged lazily.
            batch_size: Maximum queued events per background transaction.
            flush_interval_seconds: Maximum delay before flushing a partial batch.
            max_queue_size: Maximum pending queued events before dropping oldest.

        Returns:
            Ready-to-use store instance.

        Raises:
            RuntimeError: If ``aiosqlite`` is not installed.
        """
        if not _SQLITE_AVAILABLE:
            raise RuntimeError(
                "aiosqlite is not installed; install agentic-workflows-v2[sqlite] "
                "or choose a different replay_store_backend"
            )
        store = cls(
            db_path=db_path,
            max_events=max_events,
            retention_seconds=retention_seconds,
            batch_size=batch_size,
            flush_interval_seconds=flush_interval_seconds,
            max_queue_size=max_queue_size,
        )
        await store._initialize()
        return store

    async def _initialize(self) -> None:
        """Open the database, configure WAL mode, and create the schema if needed.

        Creates the parent directory first so an absolute path under a
        not-yet-existing directory (e.g. a fresh repo root) does not fail
        with ``sqlite3.OperationalError: unable to open database file``.
        """
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = await aiosqlite.connect(str(self.db_path))
        self._db.row_factory = aiosqlite.Row
        await self._db.execute("PRAGMA journal_mode=WAL")
        await self._db.execute("PRAGMA synchronous=NORMAL")
        await self._db.execute("PRAGMA busy_timeout=5000")
        await self._db.executescript(_SQLITE_DDL)
        await self._db.commit()
        await self._purge_expired()
        self._closing = False
        self._ensure_writer_started()
        logger.info(
            "SqliteReplayStore initialized: path=%s max_events=%d retention_seconds=%s",
            self.db_path,
            self.max_events,
            self.retention_seconds,
        )

    def _ensure_writer_started(self) -> None:
        """Start the single background writer task if not already running."""
        if self._closing or self._db is None:
            return
        if self._writer_task is not None and not self._writer_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._wake_event = asyncio.Event()
        self._writer_task = loop.create_task(self._writer_loop())

    async def _writer_loop(self) -> None:
        """Drain queued events in batches and commit each batch in one transaction."""
        loop = asyncio.get_running_loop()
        try:
            while True:
                if (
                    not self._write_queue
                    and not self._flush_waiters
                    and not self._closing
                ):
                    if self._wake_event is None:
                        return
                    await self._wake_event.wait()
                    self._wake_event.clear()

                # Coalesce events up to batch_size or flush_interval_seconds
                # unless an explicit flush or shutdown was requested.
                if (
                    self._write_queue
                    and len(self._write_queue) < self._batch_size
                    and not self._flush_waiters
                    and not self._closing
                    and self._flush_interval_seconds > 0
                ):
                    deadline = loop.time() + self._flush_interval_seconds
                    while (
                        len(self._write_queue) < self._batch_size
                        and not self._flush_waiters
                        and not self._closing
                    ):
                        remaining = deadline - loop.time()
                        if remaining <= 0:
                            break
                        if self._wake_event is None:
                            break
                        self._wake_event.clear()
                        try:
                            await asyncio.wait_for(
                                self._wake_event.wait(), timeout=remaining
                            )
                        except TimeoutError:
                            break

                waiters: list[asyncio.Future[None]] = []
                batch: list[tuple[str, str, float]] = []

                if self._flush_waiters or self._closing:
                    if self._flush_waiters:
                        waiters = list(self._flush_waiters)
                        self._flush_waiters.clear()
                    if self._write_queue:
                        batch = list(self._write_queue)
                        self._write_queue.clear()
                elif self._write_queue:
                    while self._write_queue and len(batch) < self._batch_size:
                        batch.append(self._write_queue.popleft())

                unexpected_exc: BaseException | None = None
                if batch:
                    self._writing = True
                    try:
                        await self._commit_batch(batch)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        unexpected_exc = exc
                        if not waiters:
                            logger.exception(
                                "Unexpected error in SqliteReplayStore writer loop"
                            )
                    finally:
                        self._writing = False

                for fut in waiters:
                    if not fut.done():
                        if unexpected_exc is not None:
                            fut.set_exception(unexpected_exc)
                        else:
                            fut.set_result(None)

                if unexpected_exc is not None:
                    # A flush() that arrived during the failed commit would
                    # otherwise wait on a writer that is about to stop.
                    for fut in self._flush_waiters:
                        if not fut.done():
                            fut.set_exception(unexpected_exc)
                    self._flush_waiters.clear()
                    # Exit cleanly so tests that inject a non-SQLite error do
                    # not leave a dangling pending task; subsequent appends
                    # will restart the writer if the store is still open.
                    return

                if self._closing and not self._write_queue and not self._flush_waiters:
                    return
        except asyncio.CancelledError:
            for fut in self._flush_waiters:
                if not fut.done():
                    fut.set_result(None)
            self._flush_waiters.clear()
            raise
        finally:
            self._writing = False
            self._writer_task = None

    async def _commit_batch(self, batch: list[tuple[str, str, float]]) -> None:
        """Assign sequences and commit *batch* in a single SQLite transaction.

        Another worker process can write events for the same run, which leaves
        the cached sequence behind the table. The first ``IntegrityError``
        therefore reloads the sequences and tries the batch once more instead of
        dropping it.
        """
        if self._db is None or not batch:
            return

        async with self._db_lock:
            try:
                await self._write_batch(batch)
            except sqlite3.IntegrityError:
                try:
                    await self._write_batch(batch)
                except sqlite3.IntegrityError as exc:
                    logger.warning(
                        "SqliteReplayStore._commit_batch failed (%d events): %s",
                        len(batch),
                        exc,
                    )

    async def _write_batch(self, batch: list[tuple[str, str, float]]) -> None:
        """Write *batch* in one transaction; the caller holds ``_db_lock``."""
        if self._db is None:
            return
        rows_to_insert: list[tuple[str, int, str, float]] = []
        runs_exceeding_cap: set[str] = set()
        affected_runs: set[str] = set()
        latest_now = max(item[2] for item in batch)

        try:
            for run_id, serialized, created_at in batch:
                affected_runs.add(run_id)
                if run_id not in self._seq_cache:
                    async with self._db.execute(
                        "SELECT COALESCE(MAX(seq), -1) FROM replay_events WHERE run_id = ?",
                        (run_id,),
                    ) as cursor:
                        row = await cursor.fetchone()
                        self._seq_cache[run_id] = int(row[0]) if row else -1
                next_seq = self._seq_cache[run_id] + 1
                self._seq_cache[run_id] = next_seq
                rows_to_insert.append((run_id, next_seq, serialized, created_at))
                if next_seq >= self.max_events:
                    runs_exceeding_cap.add(run_id)

            await self._db.executemany(
                "INSERT INTO replay_events (run_id, seq, event, created_at) VALUES (?, ?, ?, ?)",
                rows_to_insert,
            )

            for run_id in runs_exceeding_cap:
                await self._db.execute(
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
                    (run_id, run_id, self.max_events - 1),
                )

            next_writes = self._writes_since_purge + len(rows_to_insert)
            should_purge = self._should_purge(latest_now, pending_writes=next_writes)
            if should_purge:
                await self._db.execute(
                    "DELETE FROM replay_events WHERE created_at < ?",
                    (latest_now - self.retention_seconds,),
                )

            await self._db.commit()
            if should_purge:
                self._last_purge_at = latest_now
                self._writes_since_purge = 0
            else:
                self._writes_since_purge = next_writes
        except (sqlite3.Error, ValueError, OSError) as exc:
            for run_id in affected_runs:
                self._seq_cache.pop(run_id, None)
            try:
                await self._db.rollback()
            except (sqlite3.Error, ValueError, OSError) as rb_exc:
                logger.debug("SqliteReplayStore rollback failed: %s", rb_exc)
            if isinstance(exc, sqlite3.IntegrityError):
                raise
            logger.warning(
                "SqliteReplayStore._commit_batch failed (%d events): %s",
                len(batch),
                exc,
            )
        except Exception:
            for run_id in affected_runs:
                self._seq_cache.pop(run_id, None)
            raise

    async def flush(self) -> None:
        """Flush all currently queued replay events to SQLite."""
        if self._db is None:
            return
        if not self._write_queue and not self._writing:
            return

        self._ensure_writer_started()
        if self._writer_task is None or self._writer_task.done():
            # Fallback if no background writer task could be started
            if self._write_queue:
                batch = list(self._write_queue)
                self._write_queue.clear()
                await self._commit_batch(batch)
            return

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[None] = loop.create_future()
        self._flush_waiters.append(fut)
        if self._wake_event is not None:
            self._wake_event.set()
        await fut

    def _should_purge(self, now: float, *, pending_writes: int) -> bool:
        """Return whether an append at *now* should also run a TTL purge."""
        if self.retention_seconds <= 0:
            return False
        interval = min(_DEFAULT_PURGE_INTERVAL_SECONDS, self.retention_seconds)
        return (
            pending_writes >= _DEFAULT_PURGE_WRITE_THRESHOLD
            or (now - self._last_purge_at) >= interval
        )

    async def _purge_expired(self) -> None:
        """Delete rows older than ``retention_seconds`` across all runs.

        Best-effort: a failure here must never prevent the store from
        otherwise functioning, so errors are logged and swallowed.
        """
        if self._db is None or self.retention_seconds <= 0:
            return
        now = time.time()
        cutoff = now - self.retention_seconds
        try:
            await self._db.execute(
                "DELETE FROM replay_events WHERE created_at < ?", (cutoff,)
            )
            await self._db.commit()
            self._last_purge_at = now
            self._writes_since_purge = 0
        except (sqlite3.Error, ValueError) as exc:
            logger.warning(
                "SqliteReplayStore._purge_expired failed (path=%s): %s",
                self.db_path,
                exc,
            )

    async def append(self, run_id: str, event: dict[str, Any]) -> None:
        """Enqueue *event* for batched background persistence in SQLite.

        Never blocks on disk I/O; when the bounded write queue is full, the
        oldest pending event is dropped with a warning log to bound memory.

        Args:
            run_id: Workflow run identifier.
            event: JSON-serializable event dict.
        """
        if self._db is None or self._closing:
            return

        try:
            serialized = json.dumps(event)
            now = time.time()
            self._ensure_writer_started()
            if len(self._write_queue) >= self._max_queue_size:
                dropped_run_id, _, _ = self._write_queue.popleft()
                logger.warning(
                    "SqliteReplayStore write queue full (maxsize=%d); "
                    "dropping oldest pending event for run %s",
                    self._max_queue_size,
                    dropped_run_id,
                )
            self._write_queue.append((run_id, serialized, now))
            if self._wake_event is not None:
                self._wake_event.set()
        except (sqlite3.Error, TypeError, ValueError) as exc:
            logger.warning(
                "SqliteReplayStore.append failed for run %s: %s", run_id, exc
            )

    async def get_events(self, run_id: str) -> list[dict[str, Any]]:
        """Return all unexpired events for *run_id* ordered by insertion sequence.

        Flushes any pending queued writes first so callers observe
        read-your-writes consistency.  After flushing, the query itself is
        strictly read-only (no write statements or commits); rows older than
        ``retention_seconds`` are filtered in SQL when retention is enabled.

        Args:
            run_id: Workflow run identifier.

        Returns:
            Ordered list of event dicts; empty list on error.
        """
        if self._db is None:
            return []

        if self._write_queue or self._writing:
            await self.flush()

        try:
            if self.retention_seconds > 0:
                cutoff = time.time() - self.retention_seconds
                cursor_ctx = self._db.execute(
                    "SELECT event FROM replay_events "
                    "WHERE run_id = ? AND created_at >= ? "
                    "ORDER BY seq ASC",
                    (run_id, cutoff),
                )
            else:
                cursor_ctx = self._db.execute(
                    "SELECT event FROM replay_events WHERE run_id = ? ORDER BY seq ASC",
                    (run_id,),
                )
            async with cursor_ctx as cursor:
                rows = await cursor.fetchall()
            try:
                return [json.loads(row[0]) for row in rows]
            except json.JSONDecodeError:
                result: list[dict[str, Any]] = []
                for row in rows:
                    try:
                        result.append(json.loads(row[0]))
                    except json.JSONDecodeError:
                        logger.warning(
                            "SqliteReplayStore: corrupt event for run=%s, skipping",
                            run_id,
                        )
                return result
        except (sqlite3.Error, ValueError) as exc:
            logger.warning(
                "SqliteReplayStore.get_events failed for run %s: %s", run_id, exc
            )
            return []

    async def clear(self, run_id: str) -> None:
        """Delete all events for *run_id* after flushing pending writes.

        Args:
            run_id: Workflow run identifier.
        """
        if self._db is None:
            return

        await self.flush()

        async with self._db_lock:
            if self._db is None:
                return
            try:
                await self._db.execute(
                    "DELETE FROM replay_events WHERE run_id = ?", (run_id,)
                )
                await self._db.commit()
                self._seq_cache.pop(run_id, None)
            except (sqlite3.Error, ValueError) as exc:
                logger.warning(
                    "SqliteReplayStore.clear failed for run %s: %s", run_id, exc
                )

    async def close(self) -> None:
        """Flush queued batches, stop the background writer, and close SQLite."""
        self._closing = True
        writer_task = self._writer_task
        if writer_task is not None and not writer_task.done():
            if self._wake_event is not None:
                self._wake_event.set()
            try:
                await writer_task
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.exception("Error draining SqliteReplayStore writer on close")
        self._writer_task = None
        self._wake_event = None

        if self._write_queue and self._db is not None:
            remaining = list(self._write_queue)
            self._write_queue.clear()
            try:
                await self._commit_batch(remaining)
            except Exception:
                logger.exception("Error committing remaining replay events on close")

        self._seq_cache.clear()
        if self._db is not None:
            try:
                await self._db.close()
            except (sqlite3.Error, ValueError, OSError) as exc:
                logger.debug("Error closing replay_store SQLite connection: %s", exc)
            except Exception:
                logger.exception("Unexpected error closing replay_store SQLite")
            self._db = None


# ---------------------------------------------------------------------------
# Factory function
# ---------------------------------------------------------------------------


async def build_replay_store(settings: Any) -> ReplayStore:
    """Build the appropriate :class:`ReplayStore` from application settings.

    Selection logic for ``replay_store_backend = 'auto'``:

    1. If ``redis_url`` is set and ``redis`` package is available → try Redis.
    2. If ``aiosqlite`` is available → try SQLite.
    3. Fall back to in-memory.

    Args:
        settings: Application :class:`~agentic_v2.settings.Settings` instance.
            Accessed attributes: ``replay_store_backend``, ``redis_url``,
            ``replay_store_ttl``, ``replay_store_max_events``,
            ``replay_sqlite_path``, ``replay_store_retention_seconds``.

    Returns:
        A ready-to-use :class:`ReplayStore` implementation.
    """
    backend: str = getattr(settings, "replay_store_backend", "auto")
    max_events: int = getattr(settings, "replay_store_max_events", _DEFAULT_MAX_EVENTS)
    ttl: int = getattr(settings, "replay_store_ttl", _DEFAULT_TTL_SECONDS)
    retention: int = getattr(
        settings, "replay_store_retention_seconds", _DEFAULT_RETENTION_SECONDS
    )
    # An empty/unset setting resolves to the absolute repo-root default;
    # _resolve_absolute_sqlite_path only special-cases the bare filename, so
    # empty string must be normalised here first.
    sqlite_path: str = getattr(settings, "replay_sqlite_path", "") or REPLAY_DB_FILENAME
    redis_url: str | None = getattr(settings, "redis_url", None)

    if backend == "redis":
        return await _build_explicit_redis_store(
            redis_url, max_events=max_events, ttl=ttl
        )

    if backend == "sqlite":
        return await _build_explicit_sqlite_store(
            sqlite_path, max_events=max_events, retention=retention
        )

    if backend == "memory":
        return InMemoryReplayStore(max_events=max_events)

    return await _build_auto_store(
        redis_url,
        sqlite_path=sqlite_path,
        max_events=max_events,
        ttl=ttl,
        retention=retention,
    )


async def _build_explicit_redis_store(
    redis_url: str | None, *, max_events: int, ttl: int
) -> ReplayStore:
    """Build a Redis store for ``backend='redis'``, falling back to in-memory."""
    if not redis_url:
        logger.warning(
            "replay_store_backend='redis' but redis_url is not set; "
            "falling back to InMemoryReplayStore"
        )
        return InMemoryReplayStore(max_events=max_events)
    store = await RedisReplayStore.connect(
        redis_url=redis_url, max_events=max_events, ttl_seconds=ttl
    )
    if not store.is_connected:
        logger.warning(
            "replay_store_backend='redis' but connection failed; "
            "falling back to InMemoryReplayStore"
        )
        return InMemoryReplayStore(max_events=max_events)
    return store


async def _build_explicit_sqlite_store(
    sqlite_path: str, *, max_events: int, retention: int
) -> ReplayStore:
    """Build a SQLite store for ``backend='sqlite'``, falling back to in-memory."""
    if not _SQLITE_AVAILABLE:
        logger.warning(
            "replay_store_backend='sqlite' but aiosqlite not installed; "
            "falling back to InMemoryReplayStore"
        )
        return InMemoryReplayStore(max_events=max_events)
    try:
        return await SqliteReplayStore.connect(
            db_path=sqlite_path, max_events=max_events, retention_seconds=retention
        )
    except Exception as exc:
        resolved = _resolve_absolute_sqlite_path(sqlite_path)
        logger.warning(
            "replay_store_backend='sqlite' but init failed (path=%s, resolved=%s): "
            "%s; falling back to InMemoryReplayStore",
            sqlite_path,
            resolved,
            exc,
            exc_info=True,
        )
        return InMemoryReplayStore(max_events=max_events)


async def _build_auto_store(
    redis_url: str | None,
    *,
    sqlite_path: str,
    max_events: int,
    ttl: int,
    retention: int,
) -> ReplayStore:
    """Auto-select Redis, then SQLite, then in-memory based on availability."""
    if redis_url and _REDIS_AVAILABLE:
        store = await RedisReplayStore.connect(
            redis_url=redis_url, max_events=max_events, ttl_seconds=ttl
        )
        if store.is_connected:
            logger.info("ReplayStore: selected Redis backend")
            return store
        logger.warning("ReplayStore: Redis unavailable, trying SQLite")

    if _SQLITE_AVAILABLE:
        try:
            sqlite_store = await SqliteReplayStore.connect(
                db_path=sqlite_path, max_events=max_events, retention_seconds=retention
            )
            logger.info("ReplayStore: selected SQLite backend (path=%s)", sqlite_path)
            return sqlite_store
        except Exception as exc:
            resolved = _resolve_absolute_sqlite_path(sqlite_path)
            logger.warning(
                "ReplayStore: SQLite init failed (path=%s, resolved=%s): %s; "
                "using memory",
                sqlite_path,
                resolved,
                exc,
                exc_info=True,
            )

    logger.info("ReplayStore: selected InMemory backend (no persistence)")
    return InMemoryReplayStore(max_events=max_events)
