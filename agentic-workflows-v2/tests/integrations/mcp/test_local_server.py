"""The MCP client against a server that answers, over every transport.

The other tests in this directory mock the client or the transport, so they
cannot show whether the two sides understand each other. Everything here runs
on this machine: a subprocess of this Python, or a loopback connection.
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
from agentic_v2.integrations.mcp.protocol.versions import LATEST_HANDSHAKE_VERSION
from agentic_v2.integrations.mcp.runtime import manager as manager_mod
from agentic_v2.integrations.mcp.runtime.backoff import ExponentialBackoff
from agentic_v2.integrations.mcp.runtime.manager import McpConnectionManager
from agentic_v2.integrations.mcp.transports import stdio as stdio_mod
from agentic_v2.integrations.mcp.types import (
    JsonRpcResponse,
    McpConnectionState,
    McpHttpConfig,
    McpServerConfig,
    McpStdioConfig,
    McpWebSocketConfig,
    TransportType,
)
from agentic_v2.settings import get_settings

from .http_server import serve_http
from .local_server import CURRENT_VERSION, CurrentServer, LocalServer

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


HANDSHAKE_TRANSPORTS = ["stdio", "websocket", "http"]


@pytest.fixture(params=[*HANDSHAKE_TRANSPORTS, "stdio-current", "http-current"])
async def client(
    request: pytest.FixtureRequest,
    manager: McpConnectionManager,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[McpProtocolClient]:
    """A client connected to a local server, per transport and protocol era."""
    transport, _, era = request.param.partition("-")
    if transport == "stdio":
        yield await manager.connect(_stdio(*(["--current"] if era else [])))
        return
    monkeypatch.setenv("AGENTIC_BLOCK_PRIVATE_IPS", "false")
    get_settings.cache_clear()
    if transport == "http":
        with serve_http(CurrentServer() if era else LocalServer()) as http:
            config = McpServerConfig(
                name="local",
                transport_type=TransportType.HTTP,
                http=McpHttpConfig(url=http.url),
            )
            yield await manager.connect(config)
            await manager.disconnect_all()
    else:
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


async def test_connecting_reads_the_declared_capabilities(
    client: McpProtocolClient, manager: McpConnectionManager
) -> None:
    assert client.is_initialized
    assert client.server_info is not None and client.server_info.name == "local"
    declared = client.capabilities
    assert declared is not None
    assert (declared.tools, declared.resources, declared.prompts) == (True,) * 3
    assert declared.logging is False
    assert manager.list_connections() == {"local": (McpConnectionState.CONNECTED, None)}


async def test_tools_are_listed_and_called(client: McpProtocolClient) -> None:
    discovery = ToolDiscovery()
    tools = await discovery.discover_tools("local", client)
    assert [tool.name for tool in tools] == ["echo"]
    assert await discovery.discover_tools("local", client) is tools  # cached

    adapter = McpToolAdapter("local", tools[0], client)
    # Longer than asyncio's 64 KiB line limit.
    assert await adapter.execute({"text": "ab", "times": 50_000}) == "ab" * 50_000


@pytest.mark.parametrize("client", HANDSHAKE_TRANSPORTS, indirect=True)
async def test_the_tool_list_is_refreshed_when_the_server_says_it_changed(
    client: McpProtocolClient,
) -> None:
    discovery = ToolDiscovery()
    discovery.register_client_notification_handlers("local", client)
    tools = await discovery.discover_tools("local", client)
    await client.call_tool("echo", {"text": "a"})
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


async def test_a_current_server_is_used_without_a_handshake(
    manager: McpConnectionManager,
) -> None:
    client = await manager.connect(_stdio("--current"))
    assert client.protocol_version == CURRENT_VERSION


@pytest.mark.parametrize("behaviour", ["--exit-on-probe", "--ignore-probe"])
async def test_an_older_server_that_cannot_answer_the_first_question_still_connects(
    behaviour: str, manager: McpConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client_mod, "DISCOVER_TIMEOUT", 0.5)
    monkeypatch.setattr(
        manager_mod,
        "ExponentialBackoff",
        functools.partial(ExponentialBackoff, initial_delay=0.1),
    )
    client = await manager.connect(_stdio(behaviour))
    assert client.protocol_version == LATEST_HANDSHAKE_VERSION
    assert await client.call_tool("echo", {"text": "a"})


async def test_a_server_that_exited_is_started_again(
    manager: McpConnectionManager,
) -> None:
    first = await manager.connect(_stdio())
    first.transport._process.kill()
    await first.transport._read_task
    second = await manager.connect(_stdio())
    assert second is not first
    assert await second.call_tool("echo", {"text": "a"})


async def test_a_server_with_no_version_in_common_is_refused(
    mock_transport: Any,
) -> None:
    client = McpProtocolClient(mock_transport)
    server = CurrentServer(versions=("2099-01-01",))

    async def send(message: Any) -> None:
        for answer in server.reply(message.model_dump()):
            client._handle_message(JsonRpcResponse(**answer))

    mock_transport.send = send
    with pytest.raises(McpProtocolError, match="2099-01-01"):
        await client.initialize()


@pytest.mark.parametrize("client", ["stdio-current"], indirect=True)
async def test_a_result_that_asks_for_input_is_an_error(
    client: McpProtocolClient,
) -> None:
    with pytest.raises(McpProtocolError, match="input"):
        await client.call_tool("echo", {"text": "ask me"})
