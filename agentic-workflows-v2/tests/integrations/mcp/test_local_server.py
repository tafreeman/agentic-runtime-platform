"""The MCP client against a server that answers, over both transports.

The other tests in this directory mock the client or the transport, so they
cannot show whether the two sides understand each other. Everything here runs
on this machine: a subprocess of this Python, or a loopback WebSocket.
"""

from __future__ import annotations

import asyncio
import functools
import json
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("websockets")
from websockets.asyncio.server import ServerConnection, serve

from agentic_v2.integrations.mcp.adapters.prompt_adapter import McpPromptAdapter
from agentic_v2.integrations.mcp.adapters.resource_adapter import McpResourceAdapter
from agentic_v2.integrations.mcp.adapters.tool_adapter import McpToolAdapter
from agentic_v2.integrations.mcp.discovery.prompts import PromptDiscovery
from agentic_v2.integrations.mcp.discovery.resources import ResourceDiscovery
from agentic_v2.integrations.mcp.discovery.tools import ToolDiscovery
from agentic_v2.integrations.mcp.protocol import client as client_mod
from agentic_v2.integrations.mcp.protocol.client import (
    McpProtocolClient,
    McpProtocolError,
)
from agentic_v2.integrations.mcp.runtime import manager as manager_mod
from agentic_v2.integrations.mcp.runtime.backoff import ExponentialBackoff
from agentic_v2.integrations.mcp.runtime.manager import McpConnectionManager
from agentic_v2.integrations.mcp.transports import stdio as stdio_mod
from agentic_v2.integrations.mcp.types import (
    McpConnectionState,
    McpServerConfig,
    McpStdioConfig,
    McpWebSocketConfig,
    TransportType,
)
from agentic_v2.settings import get_settings

from .local_server import LocalServer

SERVER = str(Path(__file__).with_name("local_server.py"))


def _stdio(*args: str) -> McpServerConfig:
    return McpServerConfig(
        name="local",
        transport_type=TransportType.STDIO,
        stdio=McpStdioConfig(command=sys.executable, args=[SERVER, *args]),
    )


async def _session(connection: ServerConnection) -> None:
    server = LocalServer()
    async for raw in connection:
        for message in server.reply(json.loads(raw)):
            await connection.send(json.dumps(message))


@pytest.fixture
async def manager() -> AsyncIterator[McpConnectionManager]:
    manager = McpConnectionManager()
    yield manager
    await manager.disconnect_all()


@pytest.fixture(params=["stdio", "websocket"])
async def client(
    request: pytest.FixtureRequest,
    manager: McpConnectionManager,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[McpProtocolClient]:
    """A client connected to the local server, once per transport."""
    if request.param == "stdio":
        yield await manager.connect(_stdio())
        return
    monkeypatch.setenv("AGENTIC_BLOCK_PRIVATE_IPS", "false")
    get_settings.cache_clear()
    async with serve(_session, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        config = McpServerConfig(
            name="local",
            transport_type=TransportType.WEBSOCKET,
            websocket=McpWebSocketConfig(url=f"ws://127.0.0.1:{port}"),
        )
        yield await manager.connect(config)
        await manager.disconnect_all()
    monkeypatch.undo()
    get_settings.cache_clear()


async def test_handshake_reads_the_declared_capabilities(
    client: McpProtocolClient, manager: McpConnectionManager
) -> None:
    assert client.is_initialized
    assert client.server_info is not None and client.server_info.name == "local"
    declared = client.capabilities
    assert declared is not None
    assert (declared.tools, declared.resources, declared.prompts) == (True,) * 3
    assert declared.logging is False
    assert manager.list_connections() == {"local": (McpConnectionState.CONNECTED, None)}


async def test_tools_are_listed_called_and_refreshed(client: McpProtocolClient) -> None:
    discovery = ToolDiscovery()
    discovery.register_client_notification_handlers("local", client)
    tools = await discovery.discover_tools("local", client)
    assert [tool.name for tool in tools] == ["echo"]
    assert await discovery.discover_tools("local", client) is tools  # cached

    adapter = McpToolAdapter("local", tools[0], client)
    # Longer than asyncio's 64 KiB line limit.
    assert await adapter.execute({"text": "ab", "times": 50_000}) == "ab" * 50_000

    # The server then says its tools changed, so the next listing is fetched.
    await client.request("prompts/list")
    assert await discovery.discover_tools("local", client) is not tools


async def test_resources_are_listed_and_read(
    client: McpProtocolClient, manager: McpConnectionManager
) -> None:
    adapter = McpResourceAdapter(manager, ResourceDiscovery())
    listing = await adapter.list_resources()
    assert "Found 3 resources" in listing and "[local] note" in listing
    assert "No resources" in await adapter.list_resources("another")

    assert await adapter.read_resource("demo://note") == "hello"
    assert "[Binary data: image/png" in await adapter.read_resource("demo://logo")
    assert "no content" in await adapter.read_resource("demo://empty")
    assert "Could not determine server" in await adapter.read_resource("demo://nope")
    assert "Not connected" in await adapter.read_resource("mcp://another/note")


async def test_prompts_are_listed_and_filled_in(client: McpProtocolClient) -> None:
    adapters = await McpPromptAdapter.create_all_for_server(
        "local", client, PromptDiscovery()
    )
    assert [adapter.name for adapter in adapters] == ["mcp_local_greet"]
    assert await adapters[0].get_content({"who": "Ann"}) == "[user]: Greet Ann"


async def test_a_server_error_reaches_the_caller(client: McpProtocolClient) -> None:
    with pytest.raises(McpProtocolError, match="-32601: Method not found"):
        await client.request("no/such/method")


async def test_a_timed_out_handshake_is_retried_on_a_new_process(
    manager: McpConnectionManager, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client_mod, "INITIALIZE_TIMEOUT", 1.0)
    monkeypatch.setattr(
        manager_mod,
        "ExponentialBackoff",
        functools.partial(ExponentialBackoff, initial_delay=0.1),
    )
    client = await manager.connect(_stdio("--hang-once", str(tmp_path / "ran")))
    assert client.is_initialized
    assert manager.get_connection("local") is client


async def test_a_server_that_logs_a_lot_is_not_blocked(
    manager: McpConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The local server logs 180 KB before it answers. With small buffers that
    # only fits if the client keeps reading the log.
    monkeypatch.setattr(stdio_mod, "MAX_MESSAGE_BYTES", 4096)
    async with asyncio.timeout(10):
        assert (await manager.connect(_stdio())).is_initialized


async def test_a_server_that_will_not_stop_is_killed(
    manager: McpConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stdio_mod, "SIGINT_TIMEOUT_SEC", 0.1)
    monkeypatch.setattr(stdio_mod, "SIGTERM_TIMEOUT_SEC", 0.1)
    client = await manager.connect(_stdio("--stubborn"))
    process = client.transport._process
    pending = asyncio.create_task(client.request("no/answer"))
    await manager.disconnect("local")
    assert process.returncode not in (None, 0)
    assert manager.get_connection("local") is None
    with pytest.raises(McpProtocolError):
        await pending
    with pytest.raises(RuntimeError, match="closed"):
        await client.request("tools/list")


async def test_a_command_that_does_not_exist_fails_to_connect(
    manager: McpConnectionManager,
) -> None:
    config = _stdio()
    config.stdio.command = "no-such-program"
    with pytest.raises(ConnectionError, match="Failed to spawn"):
        await manager.connect(config)
    assert manager.get_connection_state("local") == McpConnectionState.FAILED


async def test_a_tool_call_may_outlast_the_default_request_timeout(
    monkeypatch: pytest.MonkeyPatch, mock_transport: Any
) -> None:
    monkeypatch.setattr(client_mod, "DEFAULT_REQUEST_TIMEOUT", 0.05)
    client = McpProtocolClient(mock_transport)
    call = asyncio.create_task(client.call_tool("slow", {}, timeout=5))
    await asyncio.sleep(0.2)
    (pending,) = client._pending_requests.values()
    pending.set_result({"content": []})
    assert await call == {"content": []}
