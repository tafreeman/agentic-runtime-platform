"""What the streamable HTTP transport does beyond the shared client tests.

Each test talks to a real HTTP server on a loopback port.
"""

from __future__ import annotations

import asyncio
import base64
import json
import socket
import time
from collections.abc import AsyncIterator, Iterator
from http.server import BaseHTTPRequestHandler
from typing import Any

import pytest

pytest.importorskip("websockets")

from agentic_v2.integrations.mcp.discovery.tools import ToolDiscovery
from agentic_v2.integrations.mcp.protocol.client import (
    McpProtocolClient,
    McpProtocolError,
)
from agentic_v2.integrations.mcp.runtime.manager import McpConnectionManager
from agentic_v2.integrations.mcp.transports import http as http_mod
from agentic_v2.integrations.mcp.transports.http import StreamableHttpTransport
from agentic_v2.integrations.mcp.types import (
    McpHttpConfig,
    McpServerConfig,
    TransportType,
)
from agentic_v2.settings import get_settings

from . import local_server
from .http_server import HttpServer, serve_http
from .local_server import CurrentServer, LocalServer

# A server can explain an HTTP error status with a JSON-RPC error.
REJECTED = b'{"jsonrpc":"2.0","id":null,"error":{"code":-32600,"message":"No"}}'


def _config(url: str, **headers: str) -> McpServerConfig:
    return McpServerConfig(
        name="remote",
        transport_type=TransportType.HTTP,
        http=McpHttpConfig(url=url, headers=headers),
    )


@pytest.fixture(autouse=True)
def allow_loopback(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("AGENTIC_BLOCK_PRIVATE_IPS", "false")
    get_settings.cache_clear()
    yield
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.fixture
def current() -> Iterator[HttpServer]:
    """A server that speaks 2026-07-28."""
    with serve_http(CurrentServer()) as http:
        yield http


@pytest.fixture
def older() -> Iterator[HttpServer]:
    """A server that needs the handshake."""
    with serve_http(LocalServer()) as http:
        yield http


@pytest.fixture
async def manager() -> AsyncIterator[McpConnectionManager]:
    manager = McpConnectionManager()
    yield manager
    await manager.disconnect_all()


def _raw(body: bytes, content_type: str = "text/event-stream") -> Any:
    def answer(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(200)
        handler.send_header("Content-Type", content_type)
        handler.end_headers()
        handler.wfile.write(body)

    return answer


def _status(code: int, **headers: str) -> Any:
    def answer(handler: Any) -> None:
        handler.answer(code, b"", headers)

    return answer


# --- requests ---------------------------------------------------------------


async def test_configured_headers_are_sent_with_every_request(
    current: HttpServer, manager: McpConnectionManager
) -> None:
    client = await manager.connect(_config(current.url, Authorization="Bearer t"))
    await client.request("tools/list")
    assert {h["authorization"] for _, h, _ in current.requests} == {"Bearer t"}


async def test_annotated_arguments_are_mirrored_into_headers(
    current: HttpServer, manager: McpConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    properties = {
        "text": {"type": "string", "x-mcp-header": "Text"},
        "where": {
            "type": "object",
            "properties": {"region": {"type": "string", "x-mcp-header": "Region"}},
        },
        "dry": {"type": "boolean", "x-mcp-header": "Dry-Run"},
        "times": {"type": "integer", "x-mcp-header": "Times"},
        "note": {"type": "string"},
    }
    schema = {"type": "object", "properties": properties}
    monkeypatch.setattr(
        local_server, "TOOLS", [{"name": "echo", "inputSchema": schema}]
    )
    discovery = ToolDiscovery()
    client = await manager.connect(_config(current.url))
    await discovery.discover_tools("remote", client)
    # A new connection has to learn the headers again.
    client = await manager.connect(_config(current.url), force_new=True)
    await discovery.discover_tools("remote", client)
    await client.call_tool(
        "echo",
        {"text": "Zoë", "where": {"region": "us-1"}, "dry": True, "note": "private"},
    )
    sent = {
        name: value
        for name, value in current.requests[-1][1].items()
        if name.startswith("mcp-param-")
    }
    encoded = base64.b64encode("Zoë".encode()).decode()
    assert sent == {
        "mcp-param-text": f"=?base64?{encoded}?=",
        "mcp-param-region": "us-1",
        "mcp-param-dry-run": "true",
    }


@pytest.mark.parametrize(
    "schema",
    [
        {"properties": {"a": {"type": "string", "x-mcp-header": "bad\r\nname"}}},
        {"properties": {"a": {"type": "number", "x-mcp-header": "A"}}},
        {
            "properties": {
                "a": {"type": "string", "x-mcp-header": "Same"},
                "b": {"type": "string", "x-mcp-header": "same"},
            }
        },
        {
            "properties": {
                "a": {
                    "type": "array",
                    "items": {"type": "string", "x-mcp-header": "A"},
                }
            }
        },
    ],
    ids=["not a token", "number", "duplicate", "inside a list"],
)
async def test_a_tool_with_an_invalid_header_annotation_is_dropped(
    schema: dict[str, Any],
    current: HttpServer,
    manager: McpConnectionManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    good = {"name": "good", "inputSchema": {"type": "object"}}
    monkeypatch.setattr(
        local_server, "TOOLS", [{"name": "bad", "inputSchema": schema}, good]
    )
    client = await manager.connect(_config(current.url))
    tools = await ToolDiscovery().discover_tools("remote", client)
    assert [tool.name for tool in tools] == ["good"]


# --- answers ----------------------------------------------------------------


async def test_an_event_stream_is_read_whatever_its_framing(
    current: HttpServer, manager: McpConnectionManager
) -> None:
    client = await manager.connect(_config(current.url))
    text = "one\u2028two"  # a line separator that is legal inside JSON
    body = json.dumps(
        {"jsonrpc": "2.0", "id": "ID", "result": {"text": text}},
        ensure_ascii=False,
        indent=1,
    )

    def answer(handler: Any) -> None:
        request_id = handler.server.requests[-1][2]["id"]
        lines = body.replace("ID", request_id).split("\n")
        stream = ": keep-alive\r\n\r\nid: 7\r\ndata:\r\n\r\n"
        stream += "".join(f"data: {line}\r\n" for line in lines) + "\r\n"
        _raw(stream.encode())(handler)

    current.scripted.append(answer)
    assert await client.request("anything") == {"text": text}


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (_raw(b": nothing more\n\n"), "without an answer"),
        (_raw(b"<html>", "text/html"), "text/html"),
        (_raw(b"not json", "application/json"), "not valid"),
        (_status(500), "HTTP 500"),
        (_status(202), "HTTP 202"),
    ],
    ids=["stream ends", "html", "bad json", "server error", "accepted"],
)
async def test_a_useless_answer_fails_that_request_only(
    answer: Any, message: str, current: HttpServer, manager: McpConnectionManager
) -> None:
    client = await manager.connect(_config(current.url))
    current.scripted.append(answer)
    async with asyncio.timeout(5):
        with pytest.raises(McpProtocolError, match=message):
            await client.request("tools/list")
        assert await client.request("tools/list")


@pytest.mark.parametrize("content_type", ["application/json", "text/event-stream"])
async def test_an_oversized_answer_is_refused(
    content_type: str,
    current: HttpServer,
    manager: McpConnectionManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = await manager.connect(_config(current.url))
    monkeypatch.setattr(http_mod, "MAX_MESSAGE_BYTES", 1000)
    current.scripted.append(_raw(b"data: " + b"x" * 5000, content_type))
    with pytest.raises(McpProtocolError, match="larger than"):
        await client.request("tools/list")


async def test_an_unanswered_notification_does_not_wait_forever(
    current: HttpServer, manager: McpConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = await manager.connect(_config(current.url))
    monkeypatch.setattr(http_mod, "_NOTIFY_TIMEOUT_SEC", 0.1, raising=False)
    current.scripted.append(lambda handler: time.sleep(2))
    async with asyncio.timeout(1):
        with pytest.raises(ConnectionError):
            await client.notify("notifications/cancelled")


async def test_a_request_that_times_out_closes_its_connection(
    current: HttpServer, manager: McpConnectionManager
) -> None:
    client = await manager.connect(_config(current.url))
    closed = asyncio.Event()
    loop = asyncio.get_running_loop()

    def answer(handler: Any) -> None:
        _raw(b": waiting\n\n")(handler)
        handler.wfile.flush()
        handler.connection.settimeout(5)
        if handler.connection.recv(1) == b"":
            loop.call_soon_threadsafe(closed.set)

    current.scripted.append(answer)
    with pytest.raises(TimeoutError):
        await client.request("tools/list", timeout=0.2)
    async with asyncio.timeout(5):
        await closed.wait()


# --- sessions with older servers --------------------------------------------


async def test_the_session_is_ended_on_disconnect(
    older: HttpServer, manager: McpConnectionManager
) -> None:
    await manager.connect(_config(older.url))
    assert older.sessions
    await manager.disconnect("remote")
    assert not older.sessions


@pytest.mark.parametrize("body", [b"", REJECTED])
async def test_an_expired_session_is_replaced_on_the_next_connect(
    older: HttpServer, manager: McpConnectionManager, body: bytes
) -> None:
    config = _config(older.url)
    client = await manager.connect(config)
    older.sessions.clear()
    older.scripted.append(lambda handler: handler.answer(404, body))
    with pytest.raises(McpProtocolError, match="session"):
        await client.request("tools/list")
    client = await manager.connect(config)
    assert await client.request("tools/list")


@pytest.mark.parametrize("body", [b"", REJECTED])
async def test_a_rejected_login_is_not_retried(
    current: HttpServer, manager: McpConnectionManager, body: bytes
) -> None:
    current.scripted += [lambda handler: handler.answer(401, body)] * 2
    with pytest.raises(RuntimeError, match="Auth failure"):
        await manager.connect(_config(current.url))
    assert not current.scripted


# --- where requests may go ---------------------------------------------------


@pytest.mark.parametrize(
    ("url", "allow_private"),
    [
        ("http://169.254.169.254/mcp", True),
        ("http://127.0.0.1:1/mcp", False),
        ("https://10.0.0.5/mcp", False),
    ],
)
async def test_a_blocked_address_is_never_contacted(
    url: str,
    allow_private: bool,
    manager: McpConnectionManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENTIC_BLOCK_PRIVATE_IPS", str(not allow_private))
    get_settings.cache_clear()
    with pytest.raises(ConnectionError, match="blocked"):
        await manager.connect(_config(url))


def _resolve_to(monkeypatch: pytest.MonkeyPatch, address: str) -> None:
    def getaddrinfo(host: str, *args: Any, **kwargs: Any) -> list[Any]:
        assert host == "mcp.example", "only the guard may look the name up"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0))]

    monkeypatch.setattr("agentic_v2.security.url_guard.socket.getaddrinfo", getaddrinfo)


async def test_requests_dial_the_checked_address_under_the_real_host_name(
    current: HttpServer, manager: McpConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport = StreamableHttpTransport(f"http://mcp.example:{current.server_port}/mcp")
    client = McpProtocolClient(transport)
    _resolve_to(monkeypatch, "127.0.0.1")
    await client.connect()
    await client.initialize()
    host = current.requests[0][1]["host"]
    assert host == f"mcp.example:{current.server_port}"

    # The name now points somewhere else, and the next request notices.
    seen = len(current.requests)
    _resolve_to(monkeypatch, "169.254.169.254")
    with pytest.raises(McpProtocolError, match="blocked"):
        await client.request("tools/list")
    assert len(current.requests) == seen
    await client.close()


async def test_a_redirect_is_refused(
    current: HttpServer, older: HttpServer, manager: McpConnectionManager
) -> None:
    client = await manager.connect(_config(current.url))
    current.scripted.append(_status(307, Location=older.url))
    with pytest.raises(McpProtocolError, match="redirect"):
        await client.request("tools/list")
    assert not older.requests


async def test_a_proxy_in_the_environment_is_ignored(
    current: HttpServer, manager: McpConnectionManager, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:1")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    client = await manager.connect(_config(current.url))
    assert await client.request("tools/list")
