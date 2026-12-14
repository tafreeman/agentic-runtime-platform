"""Hardening tests for the MCP client package.

Covers: WebSocket SSRF guard + connect timeout, connection-manager memo/leak/auth
fixes, stdio env merging, request-cleanup on cancellation, and tool-argument
validation. No real network: DNS and the websockets client are mocked.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agentic_v2.integrations.mcp.adapters.tool_adapter import McpToolAdapter
from agentic_v2.integrations.mcp.error_envelope import ErrorCategory
from agentic_v2.integrations.mcp.protocol.client import (
    McpProtocolClient,
    McpProtocolError,
)
from agentic_v2.integrations.mcp.runtime.backoff import ExponentialBackoff
from agentic_v2.integrations.mcp.runtime.manager import (
    ConnectionMetadata,
    McpConnectionManager,
)
from agentic_v2.integrations.mcp.transports import websocket as ws_mod
from agentic_v2.integrations.mcp.transports.stdio import StdioTransport
from agentic_v2.integrations.mcp.transports.websocket import WebSocketTransport
from agentic_v2.integrations.mcp.types import (
    McpServerConfig,
    McpStdioConfig,
    ToolDescriptor,
    TransportType,
)

GUARD_SOCKET = "agentic_v2.security.url_guard.socket.getaddrinfo"


def _addrinfo(ip: str) -> list[tuple[Any, ...]]:
    return [(2, 1, 6, "", (ip, 0))]


class _EmptyWs:
    """Minimal fake websocket connection that yields no messages."""

    closed = False

    def __aiter__(self) -> _EmptyWs:
        return self

    async def __anext__(self) -> str:
        raise StopAsyncIteration

    async def close(self) -> None:
        self.closed = True


def _settings(block_private: bool) -> MagicMock:
    return MagicMock(return_value=MagicMock(agentic_block_private_ips=block_private))


async def _start(url: str, *, block_private: bool = True) -> tuple[AsyncMock, Any]:
    connect = AsyncMock(return_value=_EmptyWs())
    transport = WebSocketTransport(url)
    with (
        patch.object(ws_mod.websockets, "connect", connect),
        patch.object(ws_mod, "get_settings", _settings(block_private)),
    ):
        try:
            await transport.start()
        finally:
            await transport.close()
    return connect, transport


class TestWebSocketSsrfGuard:
    async def test_metadata_ip_is_blocked(self) -> None:
        connect = AsyncMock()
        transport = WebSocketTransport("ws://169.254.169.254/latest")
        with (
            patch.object(ws_mod.websockets, "connect", connect),
            patch.object(ws_mod, "get_settings", _settings(True)),
            pytest.raises(ConnectionError),
        ):
            await transport.start()
        connect.assert_not_called()

    async def test_metadata_is_blocked_even_when_private_allowed(self) -> None:
        connect = AsyncMock()
        transport = WebSocketTransport("ws://169.254.169.254/latest")
        with (
            patch.object(ws_mod.websockets, "connect", connect),
            patch.object(ws_mod, "get_settings", _settings(False)),
            pytest.raises(ConnectionError),
        ):
            await transport.start()
        connect.assert_not_called()

    async def test_private_literal_blocked_by_default(self) -> None:
        connect = AsyncMock()
        transport = WebSocketTransport("ws://10.0.0.5:9000/mcp")
        with (
            patch.object(ws_mod.websockets, "connect", connect),
            patch.object(ws_mod, "get_settings", _settings(True)),
            pytest.raises(ConnectionError),
        ):
            await transport.start()
        connect.assert_not_called()

    async def test_private_literal_allowed_when_opted_out(self) -> None:
        connect, _ = await _start("ws://10.0.0.5:9000/mcp", block_private=False)
        connect.assert_awaited_once()
        assert connect.await_args.args[0] == "ws://10.0.0.5:9000/mcp"

    async def test_dns_rebinding_to_private_blocked(self) -> None:
        connect = AsyncMock()
        transport = WebSocketTransport("wss://evil.example/mcp")
        with (
            patch(GUARD_SOCKET, return_value=_addrinfo("192.168.1.10")),
            patch.object(ws_mod.websockets, "connect", connect),
            patch.object(ws_mod, "get_settings", _settings(True)),
            pytest.raises(ConnectionError),
        ):
            await transport.start()
        connect.assert_not_called()

    async def test_connection_pinned_to_validated_ip(self) -> None:
        with patch(GUARD_SOCKET, return_value=_addrinfo("93.184.216.34")):
            connect, _ = await _start("wss://example.com/mcp")
        args, kwargs = connect.await_args
        # URI untouched so Host header and TLS SNI/cert use the real name.
        assert args[0] == "wss://example.com/mcp"
        assert kwargs["host"] == "93.184.216.34"
        assert kwargs["port"] == 443

    async def test_ip_literal_host_is_still_passed_explicitly(self) -> None:
        # websockets refuses cross-origin redirects only when host/port are
        # overridden; without them a public server could 302 to a metadata
        # address that the guard never saw.
        connect, _ = await _start("ws://10.0.0.5:9000/mcp", block_private=False)
        assert connect.await_args.kwargs["host"] == "10.0.0.5"
        assert connect.await_args.kwargs["port"] == 9000

    async def test_environment_proxy_is_disabled(self) -> None:
        # websockets 15+ dials through HTTP(S)_PROXY / ALL_PROXY by default, and
        # the proxy resolves the host itself, so the pinned address would be
        # ignored. proxy=None keeps the dial on the address the guard checked.
        with patch(GUARD_SOCKET, return_value=_addrinfo("93.184.216.34")):
            connect, _ = await _start("wss://example.com/mcp")
        kwargs = connect.await_args.kwargs
        assert "proxy" in kwargs
        assert kwargs["proxy"] is None

    async def test_host_name_the_guard_could_not_resolve_is_refused(self) -> None:
        connect = AsyncMock()
        transport = WebSocketTransport("wss://unresolvable.example/mcp")
        with (
            patch.object(ws_mod, "validate_url_pinned", return_value=(None, None)),
            patch.object(ws_mod.websockets, "connect", connect),
            patch.object(ws_mod, "get_settings", _settings(False)),
            pytest.raises(ConnectionError),
        ):
            await transport.start()
        connect.assert_not_called()

    async def test_explicit_open_timeout(self) -> None:
        connect, _ = await _start("ws://10.0.0.5/mcp", block_private=False)
        assert connect.await_args.kwargs["open_timeout"] == ws_mod.OPEN_TIMEOUT_SEC


def _stdio_config(name: str, command: str, env: dict[str, str] | None = None):
    return McpServerConfig(
        name=name,
        transport_type=TransportType.STDIO,
        stdio=McpStdioConfig(command=command, args=[], env=env),
    )


def _fake_client() -> MagicMock:
    client = MagicMock()
    client.connect = AsyncMock()
    client.close = AsyncMock()
    client.initialize = AsyncMock(
        return_value={"capabilities": {}, "serverInfo": {"name": "s", "version": "1"}}
    )
    return client


class TestManagerMemoAndLeaks:
    async def test_changed_config_same_name_reconnects_and_closes_old(self) -> None:
        manager = McpConnectionManager()
        old, new = _fake_client(), _fake_client()
        with (
            patch("agentic_v2.integrations.mcp.runtime.manager.StdioTransport"),
            patch(
                "agentic_v2.integrations.mcp.runtime.manager.McpProtocolClient",
                side_effect=[old, new],
            ),
        ):
            first = await manager.connect(_stdio_config("srv", "cmd-a"))
            second = await manager.connect(_stdio_config("srv", "cmd-b"))
        assert first is old
        assert second is new
        old.close.assert_awaited_once()

    async def test_changed_env_reconnects(self) -> None:
        manager = McpConnectionManager()
        old, new = _fake_client(), _fake_client()
        with (
            patch("agentic_v2.integrations.mcp.runtime.manager.StdioTransport"),
            patch(
                "agentic_v2.integrations.mcp.runtime.manager.McpProtocolClient",
                side_effect=[old, new],
            ),
        ):
            await manager.connect(_stdio_config("srv", "cmd", {"K": "1"}))
            second = await manager.connect(_stdio_config("srv", "cmd", {"K": "2"}))
        assert second is new
        old.close.assert_awaited_once()

    async def test_force_new_closes_previous_client(self) -> None:
        manager = McpConnectionManager()
        old, new = _fake_client(), _fake_client()
        config = _stdio_config("srv", "cmd")
        with (
            patch("agentic_v2.integrations.mcp.runtime.manager.StdioTransport"),
            patch(
                "agentic_v2.integrations.mcp.runtime.manager.McpProtocolClient",
                side_effect=[old, new],
            ),
        ):
            await manager.connect(config)
            second = await manager.connect(config, force_new=True)
        assert second is new
        old.close.assert_awaited_once()

    @pytest.mark.parametrize(
        ("message", "is_auth"),
        [
            ("HTTP 401 Unauthorized", True),
            ("server said: 401", True),
            ("Unauthorized", True),
            ("request id 14012 failed", False),
            ("port 4010 refused", False),
            ("error code -32401", False),
        ],
    )
    def test_auth_detection_matches_whole_token(
        self, message: str, is_auth: bool
    ) -> None:
        metadata = ConnectionMetadata(
            "srv",
            _stdio_config("srv", "cmd"),
            MagicMock(),
            ExponentialBackoff(max_attempts=1),
        )
        if is_auth:
            with pytest.raises(RuntimeError):
                McpConnectionManager._raise_if_auth_failure(
                    metadata, McpProtocolError(message)
                )
        else:
            McpConnectionManager._raise_if_auth_failure(
                metadata, McpProtocolError(message)
            )
            assert metadata.auth_failure_timestamp is None


class TestStdioEnvironment:
    @staticmethod
    async def _spawn_env(transport: StdioTransport) -> dict[str, str]:
        spawn = AsyncMock(side_effect=OSError("stop"))
        with (
            patch("asyncio.create_subprocess_exec", spawn),
            pytest.raises(ConnectionError),
        ):
            await transport.start()
        env: dict[str, str] = spawn.await_args.kwargs["env"]
        return env

    async def test_configured_env_is_merged_over_the_base_environment(
        self,
    ) -> None:
        transport = StdioTransport("cmd", env={"PATH": "/opt/mcp/bin", "X_MODE": "1"})
        with patch.dict(os.environ, {"PATH": "/usr/bin"}):
            env = await self._spawn_env(transport)
        assert env["PATH"] == "/opt/mcp/bin"
        assert env["X_MODE"] == "1"

    @pytest.mark.parametrize("configured", [None, {"X_MODE": "1"}])
    async def test_server_secrets_never_reach_the_child(
        self, configured: dict[str, str] | None
    ) -> None:
        transport = StdioTransport("cmd", env=configured)
        secrets = {
            "OPENAI_API_KEY": "sk-parent-only-123",  # pragma: allowlist secret
            "AGENTIC_API_KEY": "parent-only-456",  # pragma: allowlist secret
            "PATH": "/usr/bin",
        }
        with patch.dict(os.environ, secrets):
            env = await self._spawn_env(transport)
        assert "OPENAI_API_KEY" not in env
        assert "AGENTIC_API_KEY" not in env
        assert env["PATH"] == "/usr/bin"  # the child can still find its tools

    def test_manager_does_not_replace_env_with_empty_dict(self) -> None:
        transport = McpConnectionManager._build_transport(
            _stdio_config("srv", "cmd", env=None)
        )
        assert transport.env != {}


class TestRequestCleanup:
    async def test_cancelled_request_removes_pending_future(self) -> None:
        transport = MagicMock()
        transport.send = AsyncMock()
        client = McpProtocolClient(transport)
        task = asyncio.create_task(client.request("ping", timeout=30))
        await asyncio.sleep(0.05)
        assert len(client._pending_requests) == 1
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert client._pending_requests == {}


def _schema_adapter() -> tuple[McpToolAdapter, MagicMock]:
    client = MagicMock()
    client.call_tool = AsyncMock(
        return_value={"content": [{"type": "text", "text": "ok"}]}
    )
    tool = ToolDescriptor(
        name="t",
        description="d",
        input_schema={
            "type": "object",
            "properties": {"q": {"type": "string"}, "n": {"type": "integer"}},
            "required": ["q"],
        },
    )
    return McpToolAdapter("srv", tool, client), client


class TestToolArgumentValidation:
    async def test_unresolvable_schema_ref_never_raises(self) -> None:
        client = MagicMock()
        client.call_tool = AsyncMock(
            return_value={"content": [{"type": "text", "text": "ok"}]}
        )
        tool = ToolDescriptor(
            name="t",
            description="d",
            input_schema={
                "type": "object",
                "properties": {"q": {"$ref": "#/definitions/missing"}},
            },
        )
        adapter = McpToolAdapter("srv", tool, client)
        # A broken server schema is the server's problem: skip validation
        # like any other malformed schema, never raise into the agent.
        envelope = await adapter.execute_envelope({"q": "x"})
        assert not envelope.is_error
        client.call_tool.assert_awaited_once()

    async def test_missing_required_argument_rejected_before_call(self) -> None:
        adapter, client = _schema_adapter()
        envelope = await adapter.execute_envelope({})
        assert envelope.is_error
        assert envelope.error_category == ErrorCategory.VALIDATION
        client.call_tool.assert_not_called()

    async def test_wrong_type_rejected_before_call(self) -> None:
        adapter, client = _schema_adapter()
        envelope = await adapter.execute_envelope({"q": "x", "n": "five"})
        assert envelope.is_error
        client.call_tool.assert_not_called()

    async def test_valid_arguments_pass_through(self) -> None:
        adapter, client = _schema_adapter()
        envelope = await adapter.execute_envelope({"q": "x", "n": 2})
        assert not envelope.is_error
        client.call_tool.assert_awaited_once()
