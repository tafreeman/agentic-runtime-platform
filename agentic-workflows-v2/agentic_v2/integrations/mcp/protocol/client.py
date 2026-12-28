"""
MCP Protocol Client - JSON-RPC correlation and timeout management.

Handles request/response matching, notification dispatching, and timeout enforcement.
Strictly separated from transport layer (doesn't know about WebSocket, HTTP or stdio).
"""

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from agentic_v2.integrations.mcp.protocol.messages import (
    DEFAULT_CLIENT_INFO,
    ErrorCode,
    MessageBuilder,
)
from agentic_v2.integrations.mcp.protocol.versions import (
    CURRENT_VERSION,
    HANDSHAKE_VERSIONS,
    META_CLIENT_CAPABILITIES,
    META_CLIENT_INFO,
    META_PROTOCOL_VERSION,
    META_SERVER_INFO,
)
from agentic_v2.integrations.mcp.transports.base import McpTransport
from agentic_v2.integrations.mcp.types import (
    JsonRpcMessage,
    JsonRpcNotification,
    JsonRpcRequest,
    JsonRpcResponse,
    McpCapabilities,
    McpServerInfo,
)

logger = logging.getLogger(__name__)

# Timeout constants (matching claude-code-main patterns)
DEFAULT_REQUEST_TIMEOUT = 60.0  # 60s for general requests
INITIALIZE_TIMEOUT = 30.0  # 30s for initialize handshake
DISCOVER_TIMEOUT = 10.0  # 10s for a server to say it has the current protocol
TOOL_CALL_TIMEOUT = 120.0  # 2 minutes for tool execution

# Only a server with the current protocol answers with these.
_CURRENT_ERRORS = (
    ErrorCode.HEADER_MISMATCH,
    ErrorCode.MISSING_CLIENT_CAPABILITY,
    ErrorCode.UNSUPPORTED_PROTOCOL_VERSION,
)


class McpTimeoutError(Exception):
    """Raised when a request times out."""

    pass


class McpProtocolError(Exception):
    """Raised when protocol-level error occurs.

    ``code`` and ``data`` come from the server's JSON-RPC error, if there was
    one.
    """

    def __init__(self, message: str, code: int | None = None, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.data = data


class McpProbeClosedError(McpProtocolError):
    """Raised when the connection closes instead of answering the first question.

    The server may be one that accepts nothing before ``initialize``.
    """


def _offers_handshake(error_data: Any) -> bool:
    """Return True when a version error lists a version that has a handshake."""
    supported = error_data.get("supported") if isinstance(error_data, dict) else None
    return any(version in HANDSHAKE_VERSIONS for version in supported or ())


def _declares(capabilities: dict[str, Any], name: str) -> bool:
    """Return True when the server declared capability *name*."""
    return capabilities.get(name) not in (None, False)


class McpProtocolClient:
    """JSON-RPC protocol client for MCP.

    Responsibilities:
    - Correlate requests with responses using request IDs
    - Enforce timeouts on all requests
    - Dispatch notifications to registered handlers
    - Manage connection lifecycle (initialize, capabilities)

    NOT responsible for:
    - Transport management (passed in as dependency)
    - Connection retry/backoff (handled by ConnectionManager)
    - Discovery of tools/resources (handled by DiscoveryServices)
    """

    def __init__(self, transport: McpTransport) -> None:
        """Initialize protocol client.

        Args:
            transport: Transport layer (stdio, websocket, etc.)
        """
        self.transport = transport
        self._pending_requests: dict[str | int, asyncio.Future] = {}
        self._notification_handlers: dict[str, Callable[[dict[str, Any]], None]] = {}
        self._initialized = False
        self._transport_closed = False
        self._capabilities: McpCapabilities | None = None
        self._server_info: McpServerInfo | None = None
        self._protocol_version: str | None = None
        # Added to every request once the server is known to need it.
        self._request_meta: dict[str, Any] = {}

        # Wire up transport event handlers
        self.transport.on_message = self._handle_message
        self.transport.on_error = self._handle_transport_error
        self.transport.on_close = self._handle_transport_close

    async def connect(self) -> None:
        """Start the transport layer.

        Raises:
            ConnectionError: If transport fails to start.
        """
        await self.transport.start()
        logger.info("Protocol client connected")

    async def initialize(
        self,
        client_info: dict[str, str] | None = None,
        capabilities: dict[str, Any] | None = None,
        handshake_only: bool = False,
    ) -> McpServerInfo:
        """Agree on a protocol version with the server.

        Asks for the current protocol first, which has no handshake, and
        performs the ``initialize`` handshake with a server that lacks it.

        Args:
            client_info: Client name and version
            capabilities: Client capabilities to advertise
            handshake_only: Skip the first question, for a server that stops
                when it gets anything but ``initialize``.

        Returns:
            Server info from the server's answer

        Raises:
            McpTimeoutError: If the handshake times out.
            McpProbeClosedError: If the connection closes at the first question.
            McpProtocolError: If there is no protocol version in common.
        """
        client_info = client_info or DEFAULT_CLIENT_INFO
        capabilities = capabilities or {}
        result = (
            None if handshake_only else await self._discover(client_info, capabilities)
        )
        if result is not None:
            self._protocol_version = CURRENT_VERSION
            server_info = (result.get("_meta") or {}).get(META_SERVER_INFO)
        else:
            result = await self._handshake(client_info, capabilities)
            server_info = result.get("serverInfo")

        # A server declares a capability by sending an object for it, which
        # may be empty, so presence is what counts.
        server_caps = result.get("capabilities") or {}
        self._capabilities = McpCapabilities(
            tools=_declares(server_caps, "tools"),
            resources=_declares(server_caps, "resources"),
            prompts=_declares(server_caps, "prompts"),
            logging=_declares(server_caps, "logging"),
            experimental=server_caps.get("experimental") or {},
        )

        server_info = server_info or {}
        self._server_info = McpServerInfo(
            name=server_info.get("name", "unknown"),
            version=server_info.get("version", "unknown"),
            instructions=result.get("instructions"),
        )

        self._initialized = True
        logger.info(
            f"Initialized MCP server: {self._server_info.name} "
            f"v{self._server_info.version} (protocol {self._protocol_version})"
        )
        logger.debug(f"Server capabilities: {self._capabilities}")

        return self._server_info

    async def _discover(
        self, client_info: dict[str, str], capabilities: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Ask whether the server has the current protocol.

        Returns:
            The server's description of itself, or None if it needs the
            handshake. After an answer, every request says which version it uses.

        Raises:
            McpProbeClosedError: If the connection closes instead.
            McpProtocolError: If the server is newer than this client.
        """
        self._request_meta = {
            META_PROTOCOL_VERSION: CURRENT_VERSION,
            META_CLIENT_INFO: client_info,
            META_CLIENT_CAPABILITIES: capabilities,
        }
        timeout = min(DISCOVER_TIMEOUT, INITIALIZE_TIMEOUT)
        try:
            result = await self.request("server/discover", timeout=timeout)
            if isinstance(result, dict) and CURRENT_VERSION in (
                result.get("supportedVersions") or ()
            ):
                return result
            reason = "no current version offered"
        except TimeoutError:
            reason = "no answer"
        except McpProtocolError as e:
            if self._transport_closed:
                raise McpProbeClosedError(str(e)) from e
            if e.code in _CURRENT_ERRORS and not _offers_handshake(e.data):
                raise McpProtocolError(f"{e} {e.data or ''}".rstrip(), e.code) from e
            reason = str(e)
        self._request_meta = {}
        logger.debug("Falling back to the initialize handshake: %s", reason)
        return None

    async def _handshake(
        self, client_info: dict[str, str], capabilities: dict[str, Any]
    ) -> dict[str, Any]:
        """Perform the handshake that servers before 2026-07-28 need.

        Raises:
            McpTimeoutError: If the server does not answer in time.
            McpProtocolError: If the server answers with an unknown version.
        """
        request = MessageBuilder.create_initialize_request(
            client_info=client_info,
            capabilities=capabilities,
        )
        try:
            result: dict[str, Any] = await self.request(
                request.method,
                request.params,
                timeout=INITIALIZE_TIMEOUT,
            )
        except TimeoutError as e:
            raise McpTimeoutError(
                f"Initialize handshake timed out after {INITIALIZE_TIMEOUT}s"
            ) from e

        version = result.get("protocolVersion")
        if version not in HANDSHAKE_VERSIONS:
            raise McpProtocolError(
                f"Server answered with unknown protocol version {version!r}"
            )
        self._protocol_version = version

        # The handshake ends with this notification. Servers refuse other
        # requests until they have it.
        await self.notify("notifications/initialized")
        return result

    async def request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """Send a JSON-RPC request and wait for response.

        Args:
            method: Method name
            params: Method parameters
            timeout: Request timeout in seconds (default: 60s)

        Returns:
            Response result

        Raises:
            asyncio.TimeoutError: If request times out.
            McpProtocolError: If server returns error, or asks for input.
        """
        if self._request_meta:
            params = {**(params or {}), "_meta": self._request_meta}
        request = MessageBuilder.create_request(method, params)
        request_id = request.id

        # Create future for this request
        future: asyncio.Future = asyncio.Future()
        self._pending_requests[request_id] = future

        timeout_value = timeout or DEFAULT_REQUEST_TIMEOUT
        try:
            # Send request
            await self.transport.send(request)

            # Wait for response with timeout
            async with asyncio.timeout(timeout_value):
                result = await future

        except TimeoutError:
            logger.warning(f"Request {method} timed out after {timeout_value}s")
            raise

        finally:
            # Runs on success, error, timeout AND outer cancellation
            # (CancelledError is a BaseException and skips ``except Exception``).
            self._pending_requests.pop(request_id, None)
            if not future.done() or future.cancelled():
                self.transport.abandon(request_id)

        if isinstance(result, dict) and result.get("resultType") == "input_required":
            # This client declares no capabilities, so no server should ask.
            raise McpProtocolError(f"{method} asked for input that nobody can give")
        return result

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        timeout: float | None = None,
    ) -> Any:
        """Invoke a remote MCP tool via ``tools/call``.

        Thin wrapper over :meth:`request` that serializes the standard
        MCP tools/call envelope. Callers (e.g., ``McpToolAdapter``) may
        still wrap this in their own ``asyncio.wait_for`` to enforce an
        outer deadline.

        Args:
            name: Tool name as advertised by the server.
            arguments: Tool arguments (JSON-serializable dict).
            timeout: Optional per-request timeout forwarded to ``request``.
                Defaults to :data:`TOOL_CALL_TIMEOUT` when ``None``.

        Returns:
            Parsed ``result`` payload from the server (typically a dict
            with a ``content`` key).

        Raises:
            asyncio.TimeoutError: If the request exceeds ``timeout``.
            McpProtocolError: If the server returns an error.
        """
        effective_timeout = timeout or TOOL_CALL_TIMEOUT
        async with asyncio.timeout(effective_timeout):
            return await self.request(
                "tools/call",
                params={"name": name, "arguments": arguments},
                timeout=effective_timeout,
            )

    async def notify(
        self,
        method: str,
        params: dict[str, Any] | None = None,
    ) -> None:
        """Send a JSON-RPC notification (no response expected).

        Args:
            method: Notification method
            params: Notification parameters
        """
        notification = MessageBuilder.create_notification(method, params)
        await self.transport.send(notification)
        logger.debug(f"Sent notification: {method}")

    def register_notification_handler(
        self,
        method: str,
        handler: Callable[[dict[str, Any]], None],
    ) -> None:
        """Register a handler for server notifications.

        Args:
            method: Notification method to handle (e.g., "notifications/tools/list_changed")
            handler: Callback function (receives params dict)
        """
        self._notification_handlers[method] = handler
        logger.debug(f"Registered notification handler: {method}")

    async def close(self) -> None:
        """Close the protocol client and transport.

        Rejects all pending requests and cleans up resources.
        """
        logger.debug("Closing protocol client")

        # Reject all pending requests
        for request_id, future in self._pending_requests.items():
            if not future.done():
                future.set_exception(
                    McpProtocolError("Connection closed while request pending")
                )

        self._pending_requests.clear()
        self._initialized = False

        # Close transport
        await self.transport.close()

    @property
    def capabilities(self) -> McpCapabilities | None:
        """Get server capabilities (available after initialize)."""
        return self._capabilities

    @property
    def server_info(self) -> McpServerInfo | None:
        """Get server info (available after initialize)."""
        return self._server_info

    @property
    def protocol_version(self) -> str | None:
        """Get the protocol version in use (available after initialize)."""
        return self._protocol_version

    @property
    def is_initialized(self) -> bool:
        """Check if the server is ready for requests."""
        return self._initialized

    def _handle_message(self, message: JsonRpcMessage) -> None:
        """Handle incoming JSON-RPC message from transport.

        Routes to appropriate handler based on message type.
        """
        if isinstance(message, JsonRpcResponse):
            self._handle_response(message)
        elif isinstance(message, JsonRpcNotification):
            self._handle_notification(message)
        elif isinstance(message, JsonRpcRequest):
            # We don't expect requests from server (client-only implementation)
            logger.warning(f"Unexpected request from server: {message.method}")

    def _handle_response(self, response: JsonRpcResponse) -> None:
        """
        Handle JSON-RPC response - resolve pending future.

        Args:
            response: Response message
        """
        request_id = response.id
        future = self._pending_requests.pop(request_id, None)

        if not future:
            logger.warning(f"Received response for unknown request: {request_id}")
            return

        if future.done():
            logger.warning(f"Future already resolved for request: {request_id}")
            return

        # Check for error response
        if response.error:
            error = response.error
            error_msg = f"MCP error {error.get('code')}: {error.get('message')}"
            future.set_exception(
                McpProtocolError(error_msg, error.get("code"), error.get("data"))
            )
        else:
            future.set_result(response.result)

    def _handle_notification(self, notification: JsonRpcNotification) -> None:
        """
        Handle JSON-RPC notification - dispatch to registered handler.

        Args:
            notification: Notification message
        """
        method = notification.method
        params = notification.params or {}

        handler = self._notification_handlers.get(method)
        if handler:
            try:
                handler(params)
            except Exception as e:
                logger.error(f"Notification handler error for {method}: {e}")
        else:
            logger.debug(f"No handler for notification: {method}")

    def _handle_transport_error(self, error: Exception) -> None:
        """
        Handle transport errors - reject all pending requests.

        Args:
            error: Transport error
        """
        logger.error(f"Transport error: {error}")

        # Reject all pending requests. Snapshot the items first: set_exception()
        # can schedule callbacks that pop() from _pending_requests, which would
        # raise "dictionary changed size during iteration" under concurrent load.
        for request_id, future in list(self._pending_requests.items()):
            if not future.done():
                future.set_exception(McpProtocolError(f"Transport error: {error}"))

    def _handle_transport_close(self) -> None:
        """
        Handle transport closure - reject all pending requests.
        """
        logger.info("Transport closed")
        self._transport_closed = True

        # Reject all pending requests. Snapshot the items first: set_exception()
        # can schedule callbacks that pop() from _pending_requests, which would
        # raise "dictionary changed size during iteration" under concurrent load.
        for request_id, future in list(self._pending_requests.items()):
            if not future.done():
                future.set_exception(McpProtocolError("Transport closed unexpectedly"))

        self._pending_requests.clear()
        self._initialized = False
