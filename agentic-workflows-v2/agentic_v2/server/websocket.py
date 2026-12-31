"""WebSocket and SSE streaming for real-time workflow execution updates.

Provides :class:`ConnectionManager`, a pub/sub hub that fans out execution
events (``step_start``, ``step_end``, ``workflow_end``, etc.) to:

* **WebSocket clients** -- connected via ``/ws/execution/{run_id}``.
  Each client is associated with exactly one ``run_id``.  Late-connecting
  clients receive a replay of buffered events so they can reconstruct
  current workflow state.
* **SSE listeners** -- registered via :meth:`ConnectionManager.register_sse_listener`
  using an ``asyncio.Queue``.  The ``GET /runs/{run_id}/stream`` endpoint
  in the workflows router consumes this queue.

Architecture:
    ``broadcast(run_id, event)`` is the single write path.  It appends
    the event to a per-run circular buffer (default 500 events), then
    pushes to all WebSocket connections *and* all SSE queues for that
    ``run_id``.  Disconnection cleanup is handled per-client; the buffer
    persists until :meth:`ConnectionManager.clear_buffer` is called.

    Events are also persisted to a durable :class:`ReplayStore` backend
    (Redis, SQLite, or in-memory) so that late-connecting clients can
    recover full event history after a server restart or across workers.
    Persistence failures are logged but never propagate to the broadcast
    path — the broadcast always succeeds as long as WebSocket send succeeds.

Retention:
    ``clear_buffer`` is never called automatically on ``broadcast`` itself --
    clearing immediately at ``workflow_end`` would break late-joining
    clients that legitimately replay shortly after completion.  Instead,
    ``broadcast`` recognises the run's *terminal* events (``workflow_end``,
    ``error``) and schedules a **delayed** ``clear_buffer`` call
    ``Settings.replay_store_retention_seconds`` later via a process-lifetime
    ``asyncio`` task (see ``_schedule_delayed_clear``).  The task sleeps,
    then clears both the in-memory ``event_buffers`` entry and (through
    ``clear_buffer``) the durable store rows for that run.  Scheduling --
    and the sleep/clear task itself -- can never fail the broadcast path:
    exceptions are caught and logged, not raised.

A module-level singleton ``manager`` is used by both the WebSocket
endpoint and the workflow execution background task.  Call
``await manager.initialize_store()`` once at application startup to
connect the configured backend.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from typing import Any, Final

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..contracts.events import validate_event
from ..core.tenant import get_tenant_context
from ..integrations.otel import is_tracing_enabled
from ..settings import get_settings
from .audit_log import audit_auth_request_event
from .auth import (
    AuthThrottle,
    _get_api_key,
    _get_auth_throttle_singleton,
    extract_websocket_token,
    is_token_authorized,
    is_websocket_origin_allowed,
    websocket_uses_query_token,
)
from .auth_oidc import (
    AuthenticatedActor,
    OIDCAuthenticationError,
    OIDCAuthenticator,
    OIDCProviderUnavailable,
)
from .middleware.tracing import build_traceparent
from .replay_store import InMemoryReplayStore, ReplayStore

logger = logging.getLogger(__name__)
router = APIRouter(tags=["streaming"])

# Mirrors Settings.replay_store_retention_seconds' Field(default=...). Used
# only if settings fail to load; kept as a literal (not a cross-module
# import) since it must stay valid even when the settings import itself is
# what failed.
_FALLBACK_RETENTION_SECONDS: Final[int] = 3600
_DEFAULT_SEND_TIMEOUT: Final[float] = 5.0
_DEFAULT_CLIENT_QUEUE_SIZE: Final[int] = 256


class ConnectionManager:
    """Pub/sub hub for WebSocket connections and SSE listeners, keyed by run ID.

    Maintains three per-run data structures:

    * ``connections`` -- list of accepted ``WebSocket`` instances.
    * ``event_buffers`` -- circular list of JSON-serializable event dicts
      (capped at ``max_buffer_size``) used as a hot in-process cache.
    * ``_sse_listeners`` -- list of ``asyncio.Queue`` instances that
      receive the same events for Server-Sent Event streaming.

    Additionally, events are durably persisted to a :class:`ReplayStore`
    backend so that late-connecting clients can reconstruct state after a
    server restart or when connecting to a different worker.  The in-memory
    ``event_buffers`` act as a hot cache; the store is authoritative for
    replay when it has data.

    Call :meth:`initialize_store` once at application startup to connect
    the configured backend.

    Attributes:
        connections: Mapping of ``run_id`` to active WebSocket list.
        event_buffers: Mapping of ``run_id`` to bounded deque of event dicts.
        _sse_listeners: Mapping of ``run_id`` to SSE queue list.
        _retention_seconds: Grace period before a completed run's buffer is
            cleared; see :meth:`_schedule_delayed_clear`.
    """

    #: Event ``type`` values that mark a run as finished. Recognised by
    #: broadcast() to trigger the delayed clear_buffer() schedule.
    _TERMINAL_EVENT_TYPES = frozenset({"workflow_end", "error"})

    def __init__(
        self,
        max_buffer_size: int = 500,
        replay_store: ReplayStore | None = None,
        retention_seconds: float | None = None,
        send_timeout: float = _DEFAULT_SEND_TIMEOUT,
        client_queue_size: int = _DEFAULT_CLIENT_QUEUE_SIZE,
    ):
        """Initialize the connection manager.

        Args:
            max_buffer_size: Maximum number of events to retain in the
                per-run in-memory replay buffer.  Oldest events are evicted
                O(1) via ``deque(maxlen=...)``.
            replay_store: Optional pre-built :class:`ReplayStore` to use for
                durable persistence.  When *None*, an :class:`InMemoryReplayStore`
                is used (same as the in-process deque but behind the protocol).
                Call :meth:`initialize_store` to swap in a configured backend.
            retention_seconds: Grace period (seconds) after a terminal event
                before :meth:`clear_buffer` runs automatically. When *None*
                (the default), the delay is resolved lazily from
                ``Settings.replay_store_retention_seconds`` at schedule time
                — this avoids importing settings at construction time, which
                matters because the module-level ``manager`` singleton below
                is built at import time, before env vars are necessarily
                configured. Pass an explicit value (e.g. a tiny one in
                tests) to bypass settings entirely.
            send_timeout: Maximum seconds to wait for a single WebSocket
                ``send_json`` call before disconnecting the stalled client.
            client_queue_size: Maximum number of outbound messages buffered
                per WebSocket connection before the slow client is evicted.
        """
        if send_timeout <= 0:
            raise ValueError("send_timeout must be > 0")
        if client_queue_size < 1:
            raise ValueError("client_queue_size must be >= 1")

        # map run_id -> list of websockets
        self.connections: dict[str, list[WebSocket]] = {}
        # Replay buffer: run_id -> deque of events (O(1) eviction via maxlen)
        self.event_buffers: dict[str, deque[dict[str, Any]]] = {}
        self._max_buffer_size = max_buffer_size
        self._send_timeout = send_timeout
        self._client_queue_size = client_queue_size
        # Per-connection bounded outbound queue, send lock, and writer task
        self._send_queues: dict[WebSocket, asyncio.Queue[dict[str, Any]]] = {}
        self._send_locks: dict[WebSocket, asyncio.Lock] = {}
        self._writer_tasks: dict[WebSocket, asyncio.Task[None]] = {}
        # SSE listeners: run_id -> list of asyncio.Queue
        self._sse_listeners: dict[str, list[asyncio.Queue[dict[str, Any]]]] = {}
        # Durable replay store — defaults to in-memory; replaced by initialize_store()
        self._replay_store: ReplayStore = replay_store or InMemoryReplayStore(
            max_events=max_buffer_size
        )
        self._retention_seconds = retention_seconds
        # Pending delayed-clear tasks, keyed by run_id — tracked so a second
        # terminal event for the same run cancels/replaces rather than
        # stacking timers, and so asyncio does not GC a fire-and-forget task
        # mid-sleep.
        self._pending_clears: dict[str, asyncio.Task[None]] = {}
        # run_id -> owning tenant, bound when a run is submitted. Streaming
        # endpoints consult it so one tenant cannot subscribe to another's run.
        self._run_tenants: dict[str, str] = {}

    def bind_run_tenant(self, run_id: str, tenant_id: str) -> bool:
        """Record which tenant owns *run_id* (first binding wins).

        Returns False when another tenant already owns the id, so
        callers can refuse the submit instead of sharing buffers and
        listeners with it.
        """
        return self._run_tenants.setdefault(run_id, tenant_id) == tenant_id

    def is_run_accessible(
        self,
        run_id: str,
        tenant_id: str,
        run_logger: Any | None = None,
    ) -> bool:
        """Return True when *tenant_id* may stream *run_id*.

        A run bound at submit time is visible only to its owning tenant.
        Unbound runs (completed before a restart, or started on another
        worker) are visible only if a persisted run record exists in the
        caller's own tenant store; anything else fails closed.
        """
        owner = self._run_tenants.get(run_id)
        if owner is not None:
            return owner == tenant_id
        try:
            if run_logger is None:
                from ..workflows.run_logger import RunLogger

                run_logger = RunLogger()
            tenant_logger = run_logger.for_tenant(tenant_id)
            return tenant_logger.resolve_run_path(run_id) is not None
        except Exception as exc:
            logger.warning(
                "Run ownership lookup failed for run %s (%s); denying",
                run_id,
                exc,
                exc_info=True,
            )
            return False

    def get_send_lock(self, websocket: WebSocket) -> asyncio.Lock | None:
        """Return the per-connection send lock for *websocket*, if registered."""
        return self._send_locks.get(websocket)

    def _ensure_connection_queue(
        self, websocket: WebSocket, run_id: str
    ) -> asyncio.Queue[dict[str, Any]]:
        """Ensure *websocket* has a bounded send queue, lock, and writer task."""
        queue = self._send_queues.get(websocket)
        if queue is not None:
            return queue

        queue = asyncio.Queue(maxsize=self._client_queue_size)
        lock = asyncio.Lock()
        self._send_queues[websocket] = queue
        self._send_locks[websocket] = lock
        loop = asyncio.get_running_loop()
        task = loop.create_task(self._writer_loop(websocket, run_id, queue, lock))
        self._writer_tasks[websocket] = task
        return queue

    async def _writer_loop(
        self,
        websocket: WebSocket,
        run_id: str,
        queue: asyncio.Queue[dict[str, Any]],
        lock: asyncio.Lock,
    ) -> None:
        """Drain *queue* and send JSON messages to *websocket* in FIFO order."""
        try:
            while True:
                message = await queue.get()
                try:
                    async with lock:
                        async with asyncio.timeout(self._send_timeout):
                            await websocket.send_json(message)
                except TimeoutError:
                    logger.warning(
                        "WebSocket send timed out after %.2fs for run %s; "
                        "removing stalled socket",
                        self._send_timeout,
                        run_id,
                    )
                    self.disconnect(websocket, run_id)
                    return
                except (WebSocketDisconnect, ConnectionError, RuntimeError):
                    logger.debug(
                        "Failed to send to WebSocket client for run %s; "
                        "removing dead socket",
                        run_id,
                    )
                    self.disconnect(websocket, run_id)
                    return
                except Exception:
                    logger.exception(
                        "Unexpected send error for run %s; removing dead socket",
                        run_id,
                    )
                    self.disconnect(websocket, run_id)
                    return
                finally:
                    queue.task_done()
        except asyncio.CancelledError:
            raise

    async def connect(self, websocket: WebSocket, run_id: str) -> None:
        """Accept a WebSocket connection and associate it with a run.

        Args:
            websocket: The incoming WebSocket to accept.
            run_id: Workflow run identifier to subscribe to.
        """
        await websocket.accept()
        if run_id not in self.connections:
            self.connections[run_id] = []
        self.connections[run_id].append(websocket)
        self._ensure_connection_queue(websocket, run_id)

    def disconnect(self, websocket: WebSocket, run_id: str) -> None:
        """Remove a WebSocket from the run's connection list and cancel its writer.

        Args:
            websocket: The disconnected WebSocket instance.
            run_id: The run identifier the socket was subscribed to.
        """
        if run_id in self.connections:
            if websocket in self.connections[run_id]:
                self.connections[run_id].remove(websocket)
            if not self.connections[run_id]:
                del self.connections[run_id]

        self._send_queues.pop(websocket, None)
        self._send_locks.pop(websocket, None)
        task = self._writer_tasks.pop(websocket, None)
        if task is not None and not task.done():
            try:
                current = asyncio.current_task()
            except RuntimeError:
                current = None
            if task is not current:
                task.cancel()

    async def initialize_store(self) -> None:
        """Auto-select and connect the durable replay store from settings.

        Reads ``Settings.replay_store_backend`` and related settings to
        build the appropriate :class:`ReplayStore` backend.  Closes any
        previously held backend first.

        This method is idempotent and safe to call multiple times.
        """
        from .replay_store import build_replay_store

        try:
            from ..settings import get_settings

            settings = get_settings()
        except Exception as exc:
            logger.warning(
                "ConnectionManager.initialize_store: could not load settings (%s); "
                "keeping InMemoryReplayStore",
                exc,
                exc_info=True,
            )
            return

        try:
            await self._replay_store.close()
        except Exception as exc:
            logger.debug(
                "Error closing replay store during reinit: %s", exc, exc_info=True
            )

        try:
            self._replay_store = await build_replay_store(settings)
            logger.info(
                "ConnectionManager replay store initialized: %s",
                type(self._replay_store).__name__,
            )
        except Exception as exc:
            logger.warning(
                "ConnectionManager.initialize_store failed (%s); "
                "keeping InMemoryReplayStore",
                exc,
                exc_info=True,
            )
            self._replay_store = InMemoryReplayStore(max_events=self._max_buffer_size)

    async def close_store(self) -> None:
        """Flush and close the active durable replay store.

        Safe to call multiple times; errors are logged rather than raised so
        server shutdown can finish releasing remaining resources.
        """
        try:
            await self._replay_store.close()
        except Exception as exc:
            logger.warning(
                "ConnectionManager.close_store failed: %s", exc, exc_info=True
            )

    async def replay(self, websocket: WebSocket, run_id: str) -> None:
        """Send all buffered events to a newly connected client.

        Tries the durable :attr:`_replay_store` first (which may have events
        from before a restart or from another worker).  Falls back to the
        in-memory ``event_buffers`` if the store returns nothing.

        Args:
            websocket: The freshly accepted WebSocket.
            run_id: Run whose event history should be replayed.
        """
        # Prefer durable store — it may have more or fresher events than the
        # in-process hot cache.
        events: list[dict[str, Any]] = []
        try:
            events = await self._replay_store.get_events(run_id)
        except Exception as exc:
            logger.warning(
                "ConnectionManager.replay: store error for run %s (%s); "
                "falling back to in-memory buffer",
                run_id,
                exc,
                exc_info=True,
            )

        if not events:
            events = list(self.event_buffers.get(run_id, []))

        lock = self._send_locks.get(websocket)
        if lock is not None:
            async with lock:
                for event in events:
                    try:
                        async with asyncio.timeout(self._send_timeout):
                            await websocket.send_json(event)
                    except (
                        TimeoutError,
                        WebSocketDisconnect,
                        ConnectionError,
                        RuntimeError,
                    ) as exc:
                        logger.debug("Replay interrupted for run %s: %s", run_id, exc)
                        break
        else:
            for event in events:
                try:
                    await websocket.send_json(event)
                except (WebSocketDisconnect, ConnectionError, RuntimeError) as exc:
                    logger.debug("Replay interrupted for run %s: %s", run_id, exc)
                    break

    async def broadcast(self, run_id: str, message: dict[str, Any]) -> None:
        """Broadcast an event to all WebSocket clients and SSE listeners for a run.

        The event is first appended to the run's replay buffer (evicting
        the oldest entry if the buffer exceeds ``_max_buffer_size``), then
        pushed to every WebSocket connection and every SSE queue registered
        for the given ``run_id``.  If ``message["type"]`` is a terminal event
        (``workflow_end`` or ``error``), a delayed :meth:`clear_buffer` is
        scheduled — see :meth:`_schedule_delayed_clear`.  Retention
        housekeeping never fails the broadcast itself.

        Args:
            run_id: Target workflow run identifier.
            message: JSON-serializable event dict to broadcast.
        """
        try:
            validate_event(message)
        except ValueError as exc:
            logger.error(
                "Refusing to broadcast malformed event for run %s: %s", run_id, exc
            )
            raise

        # Buffer the event for late-connecting clients.
        # deque(maxlen=...) evicts the oldest entry in O(1) automatically.
        if run_id not in self.event_buffers:
            self.event_buffers[run_id] = deque(maxlen=self._max_buffer_size)
        self.event_buffers[run_id].append(message)

        # Persist to durable store (fire-and-forget — never fail the broadcast).
        # This stays ahead of the live push: a client that connects while an
        # event is being pushed gets it from replay() or not at all. The SQLite
        # append only queues the event, so it adds no disk wait here.
        try:
            await self._replay_store.append(run_id, message)
        except Exception as exc:
            logger.warning(
                "ConnectionManager.broadcast: replay store persist failed for run %s: %s",
                run_id,
                exc,
                exc_info=True,
            )

        # Push to SSE listeners first so WebSocket backpressure never delays SSE.
        for sse_queue in self._sse_listeners.get(run_id, []):
            try:
                sse_queue.put_nowait(message)
            except asyncio.QueueFull:
                logger.warning(
                    "SSE listener queue full for run %s, dropping event", run_id
                )

        # Enqueue into each WebSocket's bounded outbound queue without awaiting
        # network I/O; per-connection writer tasks drain queues independently.
        connections = list(self.connections.get(run_id, []))
        full_sockets: list[WebSocket] = []
        for connection in connections:
            send_queue = self._ensure_connection_queue(connection, run_id)
            try:
                send_queue.put_nowait(message)
            except asyncio.QueueFull:
                logger.warning(
                    "WebSocket send queue full for run %s (maxsize=%d); "
                    "disconnecting slow client",
                    run_id,
                    self._client_queue_size,
                )
                full_sockets.append(connection)
        for ws in full_sockets:
            self.disconnect(ws, run_id)

        if connections:
            # Yield once so fast per-connection writer tasks flush immediately
            # without blocking on slow sockets.
            await asyncio.sleep(0)

        # Retention: a terminal event means no more events are coming for
        # this run, so schedule (not immediate — grace period for late
        # joiners) a clear_buffer(). Housekeeping must never fail broadcast.
        if message.get("type") in self._TERMINAL_EVENT_TYPES:
            try:
                self._schedule_delayed_clear(run_id)
            except Exception as exc:
                logger.warning(
                    "ConnectionManager.broadcast: failed to schedule delayed "
                    "clear for run %s: %s",
                    run_id,
                    exc,
                    exc_info=True,
                )

    def _resolve_retention_seconds(self) -> float:
        """Return the retention delay: explicit constructor value, else settings.

        Falls back to the same default as the
        ``Settings.replay_store_retention_seconds`` field if settings cannot
        be loaded (mirrors :meth:`initialize_store`'s defensive settings-load
        pattern) so a broken settings import degrades to "still clears
        eventually" rather than "never clears".
        """
        if self._retention_seconds is not None:
            return self._retention_seconds

        from ..settings import get_settings

        try:
            return float(get_settings().replay_store_retention_seconds)
        except Exception as exc:
            logger.warning(
                "ConnectionManager: could not load replay_store_retention_seconds "
                "from settings (%s); using default %ds",
                exc,
                _FALLBACK_RETENTION_SECONDS,
                exc_info=True,
            )
            return float(_FALLBACK_RETENTION_SECONDS)

    def _schedule_delayed_clear(self, run_id: str) -> None:
        """Schedule a :meth:`clear_buffer` call after the retention grace period.

        Runs as a process-lifetime ``asyncio`` task (not a background
        thread/daemon) so it participates in the same event loop as the rest
        of the server. A second terminal event for the same ``run_id``
        (e.g. a defensive double-broadcast) cancels the previous timer and
        reschedules, rather than stacking redundant clears. Safe to call
        outside a running event loop (e.g. from a sync unit test) — in that
        case scheduling is skipped, matching :meth:`clear_buffer`'s existing
        no-event-loop fallback.

        Args:
            run_id: Run identifier whose buffer should be cleared after the
                grace period.
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # No running event loop — acceptable in unit tests that don't run one;
            # production code always calls broadcast() from within a loop.
            return

        existing = self._pending_clears.get(run_id)
        if existing is not None and not existing.done():
            existing.cancel()

        delay = self._resolve_retention_seconds()
        task = loop.create_task(self._delayed_clear(run_id, delay))
        self._pending_clears[run_id] = task
        task.add_done_callback(lambda _t: self._pending_clears.pop(run_id, None))

    async def _delayed_clear(self, run_id: str, delay: float) -> None:
        """Sleep for *delay* seconds, then clear the run's buffer.

        Cancellation (from a superseding terminal event) is allowed to
        propagate so the task ends promptly; any other error is logged,
        not raised — this task's failure must never surface anywhere
        else.
        """
        try:
            await asyncio.sleep(delay)
            self.clear_buffer(run_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(
                "ConnectionManager._delayed_clear failed for run %s: %s",
                run_id,
                exc,
                exc_info=True,
            )

    def register_sse_listener(
        self, run_id: str, queue: asyncio.Queue[dict[str, Any]]
    ) -> None:
        """Register an asyncio queue to receive broadcast events via SSE.

        Args:
            run_id: Run identifier to subscribe to.
            queue: Bounded asyncio queue that will receive event dicts.
        """
        if run_id not in self._sse_listeners:
            self._sse_listeners[run_id] = []
        self._sse_listeners[run_id].append(queue)
        for buffered_event in self.event_buffers.get(run_id, ()):
            try:
                queue.put_nowait(buffered_event)
            except asyncio.QueueFull:
                break

    def unregister_sse_listener(
        self, run_id: str, queue: asyncio.Queue[dict[str, Any]]
    ) -> None:
        """Remove a previously registered SSE listener queue.

        Args:
            run_id: Run identifier the queue was subscribed to.
            queue: The queue instance to remove.
        """
        if run_id in self._sse_listeners:
            if queue in self._sse_listeners[run_id]:
                self._sse_listeners[run_id].remove(queue)
            if not self._sse_listeners[run_id]:
                del self._sse_listeners[run_id]

    def clear_buffer(self, run_id: str) -> None:
        """Clear the replay event buffer for a completed run.

        Clears both the in-memory hot cache and schedules a clear on the
        durable store (fire-and-forget via a background task).

        Args:
            run_id: Run identifier whose buffer should be freed.
        """
        self.event_buffers.pop(run_id, None)
        self._run_tenants.pop(run_id, None)
        # Schedule the durable store clear without blocking when inside
        # a running event loop.
        try:
            loop = asyncio.get_running_loop()
            _task = loop.create_task(self._clear_store(run_id))
            _task.add_done_callback(
                lambda _t: None
            )  # prevent GC of fire-and-forget task
        except RuntimeError:
            # No running event loop — store clear will be skipped; this is
            # acceptable in unit tests that don't run an event loop.
            pass

    async def _clear_store(self, run_id: str) -> None:
        """Fire-and-forget helper that clears the durable store for *run_id*."""
        try:
            await self._replay_store.clear(run_id)
        except Exception as exc:
            logger.warning(
                "ConnectionManager._clear_store failed for run %s: %s",
                run_id,
                exc,
                exc_info=True,
            )


manager = ConnectionManager()


@router.websocket("/ws/execution/{run_id}")
async def websocket_endpoint(websocket: WebSocket, run_id: str) -> None:
    """WebSocket endpoint for real-time execution streaming.

    On connect:
    1. Validate browser origin (when provided)
    2. Validate API key from headers or compatibility query parameter
    2. Accept the connection and replay buffered events
    3. Keep alive — execution events are pushed via broadcast()
    4. Client can send ping/commands; server ignores content
    """
    client_host = websocket.client.host if websocket.client else "unknown"

    if await _reject_websocket_connection(websocket, run_id, client_host):
        return

    tenant = get_tenant_context(websocket)  # type: ignore[arg-type]
    # The disk fallback scans run records synchronously; keep it off the loop.
    if not await asyncio.to_thread(manager.is_run_accessible, run_id, tenant.tenant_id):
        # Same outcome as a missing run: never reveal another tenant's run.
        await websocket.close(code=1008, reason="Run not found")
        logger.warning(
            "Rejected WebSocket for run %s: not found in tenant %s from %s",
            run_id,
            tenant.tenant_id,
            client_host,
        )
        return

    await manager.connect(websocket, run_id)
    try:
        # Inject W3C trace context as the first message when tracing is enabled.
        # The UI uses this to correlate WebSocket events with backend spans.
        if is_tracing_enabled():
            await _send_trace_context(websocket, run_id)

        # Replay buffered events for late joiners
        await manager.replay(websocket, run_id)

        # Keep alive — events are pushed via broadcast()
        while True:
            await websocket.receive_text()

    except WebSocketDisconnect:
        manager.disconnect(websocket, run_id)
        logger.info("Client disconnected from execution stream: %s", run_id)
    except Exception as e:
        logger.exception("WebSocket error for %s: %s", run_id, e)
        manager.disconnect(websocket, run_id)


async def _reject_websocket_connection(
    websocket: WebSocket, run_id: str, client_host: str
) -> bool:
    """Validate origin, query-token, and API-key/OIDC credentials.

    Closes the socket and returns True if rejected.

    Returns False when the connection passes all checks and may proceed.
    """
    if not is_websocket_origin_allowed(websocket):
        await websocket.close(code=1008, reason="Origin not allowed")
        logger.warning(
            "Rejected WebSocket origin %r for run %s from %s",
            websocket.headers.get("origin"),
            run_id,
            client_host,
        )
        return True

    if websocket_uses_query_token(websocket):
        await websocket.close(
            code=1008,
            reason="Query-string API keys are not supported for WebSocket auth",
        )
        logger.warning(
            "Rejected WebSocket query-token auth for run %s from %s",
            run_id,
            client_host,
        )
        return True

    oidc_enabled = _websocket_oidc_enabled(websocket)
    api_key = _get_api_key()
    if api_key is None and not oidc_enabled:
        return False

    throttle = _resolve_websocket_throttle(websocket)

    # Reject locked-out IPs before even checking credentials (mirrors the HTTP path).
    is_locked, retry_after = throttle.is_locked(client_host)
    if is_locked:
        await websocket.close(
            code=1008, reason="Too many failed authentication attempts"
        )
        logger.warning(
            "Auth throttle: rejecting locked WebSocket IP %s for run %s (retry after %.0fs)",
            client_host,
            run_id,
            retry_after,
        )
        await _audit_websocket_auth_event(
            websocket,
            run_id,
            "auth.throttled",
            outcome="denied",
            metadata={"status_code": 429, "retry_after": int(max(1, retry_after))},
        )
        return True

    token = extract_websocket_token(websocket)
    actor: AuthenticatedActor | None = None
    if (
        api_key is not None
        and token is not None
        and is_token_authorized(token.value, api_key)
    ):
        actor = AuthenticatedActor(auth_type="api_key", subject="api-key")
    elif oidc_enabled and token is not None and token.source == "authorization":
        try:
            actor = await _resolve_websocket_oidc_authenticator(websocket).authenticate(
                token.value
            )
        except OIDCProviderUnavailable:
            logger.exception("OIDC provider unavailable for WebSocket run %s", run_id)
            await websocket.close(code=1013, reason="Authentication unavailable")
            return True
        except OIDCAuthenticationError:
            actor = None

    if actor is None:
        await websocket.close(code=1008, reason="Invalid or missing credentials")
        logger.warning("WebSocket auth failed for run %s from %s", run_id, client_host)
        throttle.record_failure(client_host)

        # Re-check immediately: this failure may have triggered a lockout.
        is_now_locked, retry_after = throttle.is_locked(client_host)
        token_source = token.source if token is not None else "missing"
        if is_now_locked:
            await _audit_websocket_auth_event(
                websocket,
                run_id,
                "auth.throttled",
                outcome="denied",
                metadata={
                    "token_source": token_source,
                    "status_code": 429,
                    "retry_after": int(max(1, retry_after)),
                },
            )
        else:
            await _audit_websocket_auth_event(
                websocket,
                run_id,
                "auth.failed",
                outcome="failure",
                metadata={"token_source": token_source, "status_code": 401},
            )
        return True

    # Successful auth: expose the actor to tenant resolution and clear any
    # failure history for this IP.
    websocket.state.auth_actor = actor
    websocket.state.user = actor.to_request_user()
    throttle.record_success(client_host)
    return False


def _websocket_oidc_enabled(websocket: WebSocket) -> bool:
    """Return whether OIDC is on, honouring the per-app override like HTTP."""
    configured = getattr(
        getattr(websocket.app, "state", None), "agentic_oidc_enabled", None
    )
    if configured is not None:
        return bool(configured)
    return bool(get_settings().agentic_oidc_enabled)


def _resolve_websocket_oidc_authenticator(websocket: WebSocket) -> OIDCAuthenticator:
    """Return the app's OIDC authenticator, building (and caching) one lazily."""
    state = websocket.app.state
    authenticator = getattr(state, "oidc_authenticator", None)
    if authenticator is None:
        authenticator = OIDCAuthenticator(get_settings())
        state.oidc_authenticator = authenticator
    return authenticator  # type: ignore[no-any-return]


def _resolve_websocket_throttle(websocket: WebSocket) -> AuthThrottle:
    """Return the per-IP throttle from app state, falling back to the singleton.

    Mirrors the HTTP middleware so tests can inject a fresh throttle via
    ``app.state.auth_throttle`` while production shares the process singleton.
    """
    try:
        throttle = websocket.app.state.auth_throttle
    except AttributeError:
        return _get_auth_throttle_singleton()
    if isinstance(throttle, AuthThrottle):
        return throttle
    return _get_auth_throttle_singleton()


async def _audit_websocket_auth_event(
    websocket: WebSocket,
    run_id: str,
    event_type: str,
    *,
    outcome: str,
    metadata: dict[str, Any],
) -> None:
    """Emit a best-effort auth audit event for a WebSocket handshake."""
    await audit_auth_request_event(
        websocket,
        event_type,
        outcome=outcome,  # type: ignore[arg-type]
        metadata={"run_id": run_id, "transport": "websocket", **metadata},
    )


async def _send_trace_context(websocket: WebSocket, run_id: str) -> None:
    """Send the W3C trace-context message; best-effort (failures are logged)."""
    try:
        trace_result = build_traceparent()
        if trace_result is not None:
            traceparent, tracestate = trace_result
            trace_ctx_msg: dict[str, Any] = {
                "type": "trace_context",
                "traceparent": traceparent,
            }
            if tracestate:
                trace_ctx_msg["tracestate"] = tracestate
            lock = manager.get_send_lock(websocket)
            if lock is not None:
                async with lock:
                    async with asyncio.timeout(manager._send_timeout):
                        await websocket.send_json(trace_ctx_msg)
            else:
                await websocket.send_json(trace_ctx_msg)
    except Exception:
        logger.debug(
            "WebSocket: failed to send trace_context for run %s", run_id, exc_info=True
        )
