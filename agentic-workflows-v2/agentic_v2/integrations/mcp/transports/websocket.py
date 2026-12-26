"""WebSocket transport for MCP servers.

Connects to remote MCP servers via WebSocket (ws:// or wss:// URLs).
Uses the `websockets` library for async WebSocket client implementation.
"""

import asyncio
import ipaddress
import json
import logging
from urllib.parse import urlparse

# Note: websockets library needs to be added to dependencies
try:
    import websockets
    from websockets.asyncio.client import ClientConnection
    from websockets.protocol import State
except ImportError as _ws_import_err:
    raise ImportError(
        "websockets library required for WebSocket transport. "
        "Install with: pip install websockets"
    ) from _ws_import_err

from agentic_v2.integrations.mcp.transports.base import McpTransport
from agentic_v2.integrations.mcp.types import (
    JsonRpcMessage,
)
from agentic_v2.security.url_guard import validate_url_pinned
from agentic_v2.settings import get_settings

logger = logging.getLogger(__name__)

# Bound the TCP + TLS + HTTP-upgrade handshake so an unresponsive server
# cannot hang ``start()`` indefinitely.
OPEN_TIMEOUT_SEC = 10.0
PING_INTERVAL_SEC = 20.0
PING_TIMEOUT_SEC = 10.0

_DEFAULT_PORTS = {"ws": 80, "wss": 443}


def _guard_target(url: str) -> tuple[str | None, int]:
    """Run the shared SSRF guard on a ws/wss URL.

    The guard only understands http(s), so the scheme is mapped (ws->http,
    wss->https) for validation. Policy (metadata always blocked; private and
    loopback blocked unless ``AGENTIC_BLOCK_PRIVATE_IPS`` is off) is the same
    as the HTTP tool path.

    Returns:
        ``(dial_host, port)``: the address to connect to. For a DNS name it is
        the IP the guard validated; for an IP-literal host, the literal.
        Always returned, so the caller can always override host and port.

    Raises:
        ValueError: When the guard blocks the URL, or could not resolve a
            host name (dialling it unpinned would re-resolve it).
    """
    parsed = urlparse(url)
    http_url = parsed._replace(scheme="https" if parsed.scheme == "wss" else "http")
    err, pinned_ip = validate_url_pinned(
        http_url.geturl(), block_private=get_settings().agentic_block_private_ips
    )
    if err:
        raise ValueError(err)
    host = parsed.hostname or ""
    if pinned_ip is None:
        try:
            ipaddress.ip_address(host)
        except ValueError:
            raise ValueError(f"Could not resolve WebSocket host {host!r}") from None
        pinned_ip = host
    return pinned_ip, parsed.port or _DEFAULT_PORTS[parsed.scheme]


class WebSocketTransport(McpTransport):
    """Transport for MCP servers accessible via WebSocket.

    Supports both ws:// (insecure) and wss:// (TLS) connections. Handles
    connection establishment, message framing, and cleanup.
    """

    def __init__(
        self,
        url: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Initialize WebSocket transport.

        Args:
            url: WebSocket URL (must start with ws:// or wss://)
            headers: Optional headers to send during handshake
        """
        super().__init__()
        if not url.startswith(("ws://", "wss://")):
            raise ValueError("WebSocket URL must start with ws:// or wss://")

        self.url = url
        self.headers = headers or {}
        self._ws: ClientConnection | None = None
        self._receive_task: asyncio.Task | None = None

    async def start(self) -> None:
        """Connect to the WebSocket server and start receiving.

        Raises:
            RuntimeError: If already started.
            ConnectionError: If connection fails.
        """
        if self._started:
            raise RuntimeError("Transport already started")
        if self._closed:
            raise RuntimeError("Transport is closed")

        logger.debug(f"Connecting to WebSocket: {self.url}")

        try:
            # getaddrinfo blocks; keep it off the event loop.
            dial_host, port = await asyncio.to_thread(_guard_target, self.url)
            # Dial the address the guard validated (closes the DNS-rebinding
            # window). The URI is left untouched so the Host header and TLS
            # SNI/certificate check still use the real hostname. host/port are
            # passed even for an IP literal: websockets then refuses a
            # cross-origin redirect, which would otherwise reach a host the
            # guard never checked. proxy=None stops websockets (15+) from
            # dialling through HTTP(S)_PROXY / ALL_PROXY: a proxy resolves the
            # host itself, so it would bypass the pinned address.
            self._ws = await websockets.connect(
                self.url,
                additional_headers=self.headers,
                open_timeout=OPEN_TIMEOUT_SEC,
                ping_interval=PING_INTERVAL_SEC,
                ping_timeout=PING_TIMEOUT_SEC,
                host=dial_host,
                port=port,
                proxy=None,
            )
        except Exception as e:
            raise ConnectionError(f"WebSocket connection failed: {e}") from e

        self._started = True
        # Start receiving messages in background
        self._receive_task = asyncio.create_task(self._receive_loop())
        logger.info(f"WebSocket connected: {self.url}")

    async def send(self, message: JsonRpcMessage) -> None:
        """Send a JSON-RPC message via WebSocket.

        Args:
            message: JSON-RPC message to send

        Raises:
            RuntimeError: If transport not started.
            ConnectionError: If send fails.
        """
        self._ensure_started()

        if not self._ws or self._ws.state is not State.OPEN:
            raise RuntimeError("WebSocket connection is closed")

        try:
            payload = json.dumps(message.model_dump(exclude_none=True))
            await self._ws.send(payload)
        except Exception as e:
            raise ConnectionError(f"WebSocket send failed: {e}") from e

    async def close(self) -> None:
        """Close the WebSocket connection gracefully.

        Idempotent: safe to call multiple times.
        """
        if self._closed:
            return

        logger.debug("Closing WebSocket transport")

        if self._ws:
            try:
                await self._ws.close()
            except Exception as e:
                logger.warning(f"Error closing WebSocket: {e}")

        if self._receive_task and not self._receive_task.done():
            self._receive_task.cancel()
            await asyncio.gather(self._receive_task, return_exceptions=True)

        self._emit_close()

    async def _receive_loop(self) -> None:
        """Receive and parse JSON-RPC messages from WebSocket.

        Runs until connection closes or transport is shut down.
        """
        if not self._ws:
            return

        try:
            async for message in self._ws:
                if self._closed:
                    break

                try:
                    # websockets library delivers messages as str or bytes
                    if isinstance(message, bytes):
                        message = message.decode("utf-8")

                    data = json.loads(message)
                    parsed = self._parse_json_rpc(data)
                    self._emit_message(parsed)
                except json.JSONDecodeError as e:
                    logger.warning(f"Invalid JSON from WebSocket: {e}")
                    self._emit_error(ValueError(f"Invalid JSON: {e}"))
                except Exception as e:
                    logger.warning(f"Failed to parse WebSocket message: {e}")
                    self._emit_error(e)

        except asyncio.CancelledError:
            logger.debug("WebSocket receive loop cancelled")
            raise
        except websockets.exceptions.ConnectionClosed as e:
            logger.info(f"WebSocket connection closed: {e}")
        except Exception as e:
            logger.error(f"WebSocket receive error: {e}")
            self._emit_error(e)
        finally:
            # Connection closed
            if not self._closed:
                self._emit_close()
