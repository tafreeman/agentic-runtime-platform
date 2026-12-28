"""
MCP Connection Manager - orchestrates server connections and lifecycle.

Handles connection memoization, reconnection with exponential backoff,
auth failure suppression, and capability-driven discovery.
"""

import asyncio
import hashlib
import logging
import re
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from agentic_v2.integrations.mcp.protocol.client import (
    McpProbeClosedError,
    McpProtocolClient,
    McpProtocolError,
    McpTimeoutError,
)
from agentic_v2.integrations.mcp.runtime.backoff import ExponentialBackoff
from agentic_v2.integrations.mcp.transports.base import McpTransport
from agentic_v2.integrations.mcp.transports.http import StreamableHttpTransport
from agentic_v2.integrations.mcp.transports.stdio import StdioTransport
from agentic_v2.integrations.mcp.transports.websocket import WebSocketTransport
from agentic_v2.integrations.mcp.types import (
    McpConnectionState,
    McpServerConfig,
    McpServerInfo,
    TransportType,
)

logger = logging.getLogger(__name__)

# Auth failure suppression: cache 401s for 15 minutes
AUTH_FAILURE_CACHE_DURATION = 15 * 60  # 15 minutes in seconds

# Whole-token match so ids/ports/codes like "14012" or "-32401" are not auth errors.
_AUTH_ERROR_RE = re.compile(
    r"(?<![\w-])401(?![\w-])|\bunauthori[sz]ed\b", re.IGNORECASE
)


def _compute_server_signature(config: McpServerConfig) -> str:
    """Compute a stable 16-char hex signature for a server config.

    Two configs with the same signature represent the same server and
    can share a connection.

    Args:
        config: Server configuration.

    Returns:
        16-character hex digest.
    """
    if config.transport_type == "stdio" and config.stdio is not None:
        args_str = ":".join(config.stdio.args or [])
        env_str = ";".join(
            f"{k}={v}" for k, v in sorted((config.stdio.env or {}).items())
        )
        key = f"stdio:{config.stdio.command}:{args_str}:{env_str}"
    elif config.transport_type == "websocket" and config.websocket is not None:
        hdr_str = ";".join(
            f"{k}={v}" for k, v in sorted((config.websocket.headers or {}).items())
        )
        key = f"ws:{config.websocket.url}:{hdr_str}"
    else:
        key = config.model_dump_json()
    return hashlib.sha256(key.encode()).hexdigest()[:16]


class ConnectionMetadata:
    """Metadata for a managed connection."""

    def __init__(
        self,
        name: str,
        config: McpServerConfig,
        client: McpProtocolClient,
        backoff: ExponentialBackoff,
        signature: str = "",
    ) -> None:
        self.name = name
        self.signature = signature
        self.config = config
        self.client = client
        self.backoff = backoff
        self.state = McpConnectionState.CONNECTING
        self.server_info: McpServerInfo | None = None
        self.last_error: str | None = None
        self.auth_failure_timestamp: float | None = None

    def is_auth_suppressed(self) -> bool:
        """Check if auth failures are being suppressed (within cache window)."""
        if not self.auth_failure_timestamp:
            return False
        elapsed = time.time() - self.auth_failure_timestamp
        return elapsed < AUTH_FAILURE_CACHE_DURATION

    def record_auth_failure(self) -> None:
        """Record an auth failure timestamp."""
        self.auth_failure_timestamp = time.time()
        self.state = McpConnectionState.NEEDS_AUTH
        logger.warning(
            f"Auth failure recorded for {self.name}, suppressing retries for {AUTH_FAILURE_CACHE_DURATION}s"
        )

    def clear_auth_failure(self) -> None:
        """Clear auth failure suppression."""
        self.auth_failure_timestamp = None


class McpConnectionManager:
    """Manages MCP server connections with lifecycle control.

    Features:
    - Connection memoization (one connection per server signature)
    - Exponential backoff on failures
    - Auth failure suppression (15-minute cache)
    - Capability-driven initialization
    - Graceful cleanup
    """

    def __init__(self) -> None:
        """Initialize connection manager."""
        self._connections: dict[str, ConnectionMetadata] = {}
        self._registry_lock = asyncio.Lock()
        self._server_locks: dict[str, asyncio.Lock] = {}
        self._server_lock_waiters: dict[str, int] = {}

    @asynccontextmanager
    async def _acquire_server_lock(self, name: str) -> AsyncIterator[None]:
        """Acquire the per-server lock for *name* and prune it when unused.

        Enforces strict lock ordering: ``self._registry_lock`` is never held
        while acquiring a per-server lock, preventing deadlocks between
        ``connect()``, ``disconnect()``, and ``disconnect_all()``.
        """
        async with self._registry_lock:
            lock = self._server_locks.get(name)
            if lock is None:
                lock = asyncio.Lock()
                self._server_locks[name] = lock
            self._server_lock_waiters[name] = self._server_lock_waiters.get(name, 0) + 1
        try:
            async with lock:
                yield
        finally:
            async with self._registry_lock:
                remaining = self._server_lock_waiters.get(name, 1) - 1
                if remaining <= 0:
                    self._server_lock_waiters.pop(name, None)
                    if (
                        name not in self._connections
                        and self._server_locks.get(name) is lock
                    ):
                        self._server_locks.pop(name, None)
                else:
                    self._server_lock_waiters[name] = remaining

    def _compute_server_signature(self, config: McpServerConfig) -> str:
        """Delegate to module-level function for testability."""
        return _compute_server_signature(config)

    async def connect(
        self,
        config_or_name: "McpServerConfig | str",
        config: "McpServerConfig | None" = None,
        force_new: bool = False,
    ) -> McpProtocolClient:
        """Connect to an MCP server (or return existing connection).

        Args:
            config_or_name: Server config (single-arg form) or server name string.
            config: Server config when config_or_name is a name string.
            force_new: Force new connection even if one exists.

        Returns:
            Connected protocol client

        Raises:
            ConnectionError: If connection fails after retries
            RuntimeError: If auth is suppressed due to recent 401
        """
        if isinstance(config_or_name, str):
            name: str = config_or_name
            if config is None:
                raise ValueError("config must be provided when name is a string")
        else:
            config = config_or_name
            name = config.name

        async with self._acquire_server_lock(name):
            signature = self._compute_server_signature(config)

            # Check for existing connection by name
            async with self._registry_lock:
                existing = self._connections.get(name)
            if (
                not force_new
                and existing is not None
                and existing.signature == signature
            ):
                metadata = existing

                # Check auth suppression
                if metadata.is_auth_suppressed():
                    raise RuntimeError(
                        f"Auth failures suppressed for {name} (retry after {AUTH_FAILURE_CACHE_DURATION}s)"
                    )

                # Return existing if connected. A server that exited or ended
                # the session leaves its client uninitialized.
                if (
                    metadata.state == McpConnectionState.CONNECTED
                    and metadata.client.is_initialized
                ):
                    logger.debug(f"Reusing existing connection: {name}")
                    return metadata.client

            # Create new connection
            logger.info(f"Creating new connection: {name}")
            return await self._create_connection(name, config, signature)

    async def _create_connection(
        self,
        name: str,
        config: McpServerConfig,
        signature: str,
    ) -> McpProtocolClient:
        """Create and initialize a new MCP connection.

        Args:
            name: Server name
            config: Server config
            signature: Server signature (for memoization)

        Returns:
            Connected and initialized protocol client

        Raises:
            ConnectionError: If connection fails
        """
        # Never orphan the previous client (subprocess / socket) for this name.
        await self._close_existing(name)

        client = McpProtocolClient(self._build_transport(config))
        backoff = ExponentialBackoff(max_attempts=5)

        # Store metadata
        metadata = ConnectionMetadata(
            name=name,
            config=config,
            client=client,
            backoff=backoff,
            signature=signature,
        )
        async with self._registry_lock:
            self._connections[name] = metadata

        # Attempt connection with backoff
        last_error: Exception | None = None
        handshake_only = False

        while not backoff.is_exhausted:
            if backoff.attempt_count:
                # A transport starts once, so a retry needs a new one.
                client = McpProtocolClient(self._build_transport(config))
                metadata.client = client
            try:
                return await self._attempt_connect(client, metadata, handshake_only)

            except (TimeoutError, McpTimeoutError) as e:
                last_error = e
                metadata.last_error = f"Timeout: {e}"
                retried = await self._schedule_retry(
                    metadata,
                    lambda delay: (
                        f"Connection timeout for {name}, retrying in {delay:.1f}s "
                        f"(attempt {backoff.attempt_count})"
                    ),
                )
                if not retried:
                    break

            except McpProtocolError as e:
                last_error = e
                metadata.last_error = f"Protocol error: {e}"
                # Some older servers stop when the first message is not
                # ``initialize``, so the next attempt opens with that.
                handshake_only = handshake_only or isinstance(e, McpProbeClosedError)
                self._raise_if_auth_failure(metadata, e)

                def describe(delay: float, reason: str = str(e)) -> str:
                    return (
                        f"Protocol error for {name}, retrying in {delay:.1f}s: {reason}"
                    )

                # Other protocol errors: retry with backoff
                retried = await self._schedule_retry(metadata, describe)
                if not retried:
                    break

            except Exception as e:
                last_error = e
                metadata.last_error = f"Unexpected error: {e}"
                metadata.state = McpConnectionState.FAILED
                logger.error(f"Unexpected error connecting to {name}: {e}")
                break

        # All retries exhausted
        metadata.state = McpConnectionState.FAILED
        raise ConnectionError(
            f"Failed to connect to {name} after {backoff.attempt_count} attempts: {last_error}"
        )

    async def _close_existing(self, name: str) -> None:
        """Close and forget any current connection registered under *name*."""
        async with self._registry_lock:
            old = self._connections.pop(name, None)
        if old is None:
            return
        logger.info(f"Closing previous connection before replacing: {name}")
        try:
            await old.client.close()
        except Exception as e:
            logger.warning(f"Error closing previous connection {name}: {e}")
        old.state = McpConnectionState.DISCONNECTED

    @staticmethod
    def _raise_if_auth_failure(
        metadata: ConnectionMetadata,
        error: McpProtocolError,
    ) -> None:
        """Record and re-raise as RuntimeError when the error is a 401.

        No-op for non-auth protocol errors, allowing the caller to retry.

        Raises:
            RuntimeError: If the error indicates an authentication failure.
        """
        if _AUTH_ERROR_RE.search(str(error)):
            metadata.record_auth_failure()
            raise RuntimeError(f"Auth failure for {metadata.name}: {error}") from error

    @staticmethod
    async def _schedule_retry(
        metadata: ConnectionMetadata,
        build_log_message: Callable[[float], str],
    ) -> bool:
        """Transition to RECONNECTING and wait for the next backoff delay.

        Args:
            metadata: Connection metadata holding the backoff schedule.
            build_log_message: Factory invoked with the computed delay to
                produce the warning message logged before sleeping.

        Returns:
            ``True`` if a retry was scheduled (delay applied), ``False`` when
            the backoff is exhausted and the caller should stop retrying.
        """
        metadata.state = McpConnectionState.RECONNECTING
        delay = metadata.backoff.next_delay()
        if not delay:
            return False
        logger.warning(build_log_message(delay))
        await asyncio.sleep(delay)
        return True

    @staticmethod
    def _build_transport(config: McpServerConfig) -> McpTransport:
        """Create the transport for a server config based on its transport_type."""
        if config.transport_type == TransportType.STDIO and config.stdio is not None:
            return StdioTransport(
                command=config.stdio.command,
                args=config.stdio.args or [],
                env=config.stdio.env or None,
            )
        if (
            config.transport_type == TransportType.WEBSOCKET
            and config.websocket is not None
        ):
            return WebSocketTransport(
                url=config.websocket.url,
                headers=config.websocket.headers or {},
            )
        if config.transport_type == TransportType.HTTP and config.http is not None:
            return StreamableHttpTransport(
                url=config.http.url,
                headers=config.http.headers or {},
            )
        raise ValueError(
            f"Unsupported or misconfigured transport: {config.transport_type}"
        )

    @staticmethod
    async def _attempt_connect(
        client: McpProtocolClient,
        metadata: ConnectionMetadata,
        handshake_only: bool = False,
    ) -> McpProtocolClient:
        """Connect and agree on a protocol version for a single attempt.

        On success, updates metadata state and returns the connected
        client.
        """
        try:
            await client.connect()
            init_response = await client.initialize(handshake_only=handshake_only)
        except BaseException:
            # Leave no subprocess or socket behind from a failed attempt.
            await client.close()
            raise
        if isinstance(init_response, dict):
            raw_info = init_response.get("serverInfo", {})
            server_info = McpServerInfo.model_validate(raw_info) if raw_info else None
        else:
            server_info = init_response
        metadata.server_info = server_info
        metadata.state = McpConnectionState.CONNECTED
        metadata.last_error = None
        metadata.backoff.reset()

        info_str = (
            f"{server_info.name} v{server_info.version}" if server_info else "unknown"
        )
        logger.info(f"Successfully connected to {metadata.name}: {info_str}")
        return client

    async def disconnect(self, name: str) -> None:
        """Disconnect from a server by name.

        Args:
            name: Server name
        """
        async with self._acquire_server_lock(name):
            async with self._registry_lock:
                metadata = self._connections.pop(name, None)
            if metadata is None:
                logger.warning(f"No connection found for {name}")
                return
            logger.info(f"Disconnecting from {name}")
            try:
                await metadata.client.close()
            finally:
                metadata.state = McpConnectionState.DISCONNECTED

    async def disconnect_all(self) -> None:
        """Disconnect from all servers at the same time."""
        async with self._registry_lock:
            names = list(self._connections.keys())
        logger.info(f"Disconnecting from {len(names)} servers")

        async def close_one(name: str) -> None:
            async with self._acquire_server_lock(name):
                async with self._registry_lock:
                    metadata = self._connections.pop(name, None)
                if metadata is None:
                    return
                try:
                    await metadata.client.close()
                except Exception as e:
                    logger.error(f"Error closing connection {metadata.name}: {e}")
                finally:
                    metadata.state = McpConnectionState.DISCONNECTED

        await asyncio.gather(*(close_one(name) for name in names))

    def get_connection(self, name: str) -> McpProtocolClient | None:
        """Get existing connection by name (if connected).

        Args:
            name: Server name

        Returns:
            Protocol client if connected, None otherwise
        """
        metadata = self._connections.get(name)
        if metadata is not None and metadata.state == McpConnectionState.CONNECTED:
            return metadata.client
        return None

    def get_connection_state(self, name: str) -> McpConnectionState | None:
        """Get connection state by name.

        Args:
            name: Server name

        Returns:
            Connection state if exists, None otherwise
        """
        metadata = self._connections.get(name)
        if metadata is not None:
            return metadata.state
        return None

    def list_connections(self) -> dict[str, tuple[McpConnectionState, str | None]]:
        """List all connections with their states.

        Returns:
            Dict mapping server name to (state, error_message)
        """
        return {
            metadata.name: (metadata.state, metadata.last_error)
            for metadata in list(self._connections.values())
        }
