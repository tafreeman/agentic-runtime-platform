"""Streamable HTTP transport for MCP servers.

Every message is its own POST, and the answer is either one JSON object or an
event stream that ends with the response. The transport serves both kinds of
server: before 2026-07-28 it carries the session id that the server handed
out, and from then on it copies parts of each request into headers.
"""

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Union

import httpx

from agentic_v2.integrations.mcp.protocol.headers import (
    HeaderMap,
    argument_headers,
    request_headers,
)
from agentic_v2.integrations.mcp.transports.base import McpTransport
from agentic_v2.integrations.mcp.types import (
    JsonRpcMessage,
    JsonRpcRequest,
    JsonRpcResponse,
)
from agentic_v2.security.url_guard import pin_request_target, validate_url_pinned
from agentic_v2.settings import get_settings

logger = logging.getLogger(__name__)

# Longest single answer or event accepted, as for stdio.
MAX_MESSAGE_BYTES = 16 * 1024 * 1024

# How long to wait for a response is the protocol client's decision, so only
# the steps before it are bounded here.
_TIMEOUT = httpx.Timeout(10.0, read=None)
_CLOSE_TIMEOUT_SEC = 5.0
# A notification gets no JSON-RPC answer, only an HTTP status.
_NOTIFY_TIMEOUT_SEC = 10.0

# JSON-RPC code for a request that got no usable answer. It is in the range
# that JSON-RPC leaves to implementations.
_NO_ANSWER = -32000

_LINE_END = re.compile(rb"\r\n|\n|\r")


class _AnswerError(Exception):
    """The server's answer cannot be used."""


class StreamableHttpTransport(McpTransport):
    """Transport for MCP servers behind an ``http://`` or ``https://`` URL."""

    def __init__(self, url: str, headers: dict[str, str] | None = None) -> None:
        """Initialize the transport.

        Args:
            url: Address of the server's MCP endpoint.
            headers: Optional headers to send with every request.
        """
        super().__init__()
        self.url = url
        self.headers = headers or {}
        self._http: httpx.AsyncClient | None = None
        self._in_flight: dict[Union[str, int], asyncio.Task[None]] = {}
        # What an ``initialize`` answer set, for servers that need a handshake.
        self._session_headers: dict[str, str] = {}
        self._argument_headers: dict[str, HeaderMap] = {}

    async def start(self) -> None:
        """Check the address and open the HTTP client.

        Raises:
            RuntimeError: If already started or closed.
            ConnectionError: If the SSRF guard blocks the address.
        """
        if self._started:
            raise RuntimeError("Transport already started")
        if self._closed:
            raise RuntimeError("Transport is closed")
        try:
            await self._target()
        except ValueError as e:
            raise ConnectionError(f"HTTP connection failed: {e}") from e
        # A proxy resolves the host itself and a redirect names a new one, and
        # neither passes the guard, so both are off.
        self._http = httpx.AsyncClient(
            timeout=_TIMEOUT, trust_env=False, follow_redirects=False
        )
        self._started = True

    async def send(self, message: JsonRpcMessage) -> None:
        """Send one message.

        A request is posted in the background, and its answer arrives through
        ``on_message``. If it cannot be answered, an error response does.

        Raises:
            RuntimeError: If the transport is not open.
            ConnectionError: If a notification is not accepted.
        """
        self._ensure_started()
        if isinstance(message, JsonRpcRequest):
            task = asyncio.create_task(self._post_request(message))
            self._in_flight[message.id] = task
            task.add_done_callback(lambda _: self._in_flight.pop(message.id, None))
            return
        try:
            async with (
                asyncio.timeout(_NOTIFY_TIMEOUT_SEC),
                self._post(message) as response,
            ):
                if response.is_error or response.has_redirect_location:
                    raise _AnswerError(_describe(response))
        except (httpx.HTTPError, ValueError, TimeoutError, _AnswerError) as e:
            reason = str(e) or type(e).__name__
            raise ConnectionError(f"HTTP send failed: {reason}") from e

    def abandon(self, request_id: Union[str, int]) -> None:
        """Stop waiting for a response by closing its connection."""
        if task := self._in_flight.get(request_id):
            task.cancel()

    async def close(self) -> None:
        """Drop open requests, end the server's session and close the client.

        Idempotent: safe to call multiple times.
        """
        http, self._http = self._http, None
        tasks = list(self._in_flight.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if http:
            await self._end_session(http)
            await http.aclose()
        self._emit_close()

    async def _end_session(self, http: httpx.AsyncClient) -> None:
        """Tell a server that gave out a session id that the session is over."""
        if "Mcp-Session-Id" not in self._session_headers:
            return
        try:
            async with asyncio.timeout(_CLOSE_TIMEOUT_SEC):
                url, host, extensions = await self._target()
                headers = httpx.Headers(self.headers)
                headers.update({**self._session_headers, **host})
                await http.delete(url, headers=headers, extensions=extensions)
        except (httpx.HTTPError, ValueError, TimeoutError) as e:
            logger.debug("Could not end the MCP session: %s", e)

    async def _target(self) -> tuple[str, dict[str, str], dict[str, Any] | None]:
        """Return the URL to dial, the ``Host`` header and httpx extensions.

        Runs before every request, so a host name that starts to resolve to a
        blocked address is caught while the connection is in use.

        Raises:
            ValueError: When the guard blocks the URL.
        """
        # getaddrinfo blocks; keep it off the event loop.
        error, pinned_ip = await asyncio.to_thread(
            validate_url_pinned,
            self.url,
            block_private=get_settings().agentic_block_private_ips,
        )
        if error:
            raise ValueError(error)
        url, host, extensions = pin_request_target(self.url, pinned_ip)
        return url, {"Host": host} if host else {}, extensions

    @asynccontextmanager
    async def _post(self, message: JsonRpcMessage) -> AsyncIterator[httpx.Response]:
        """Post *message* and yield the response before its body is read."""
        if not self._http:
            raise _AnswerError("the connection is closed")
        body = message.model_dump(exclude_none=True)
        params = body.get("params") or {}
        method = body.get("method", "")
        copied = request_headers(
            method, params, self._argument_headers.get(params.get("name", ""), {})
        )
        url, host, extensions = await self._target()
        headers = httpx.Headers(self.headers)
        headers.update(
            {
                **({} if copied or method == "initialize" else self._session_headers),
                **copied,
                **host,
                "Accept": "application/json, text/event-stream",
            }
        )
        async with self._http.stream(
            "POST", url, json=body, headers=headers, extensions=extensions
        ) as response:
            yield response

    async def _post_request(self, request: JsonRpcRequest) -> None:
        """Post a request and pass on everything the server answers."""
        try:
            async with self._post(request) as response:
                await self._read_answer(request, response)
        except _AnswerError as e:
            self._fail(request, str(e))
        except (httpx.HTTPError, ValueError) as e:
            self._fail(request, f"HTTP request failed: {str(e) or type(e).__name__}")

    async def _read_answer(
        self, request: JsonRpcRequest, response: httpx.Response
    ) -> None:
        """Pass on the messages in *response*, which must include the answer."""
        if response.status_code == 202:
            raise _AnswerError(_describe(response))  # for notifications only
        if response.status_code == 401:
            # The connection manager looks for the status, so a JSON-RPC error
            # in the body must not take its place.
            raise _AnswerError(_describe(response))
        if response.status_code == 404 and self._uses_session(request):
            # The body may hold a JSON-RPC error, but the status is what counts.
            # Closing makes the connection manager start a new session.
            self._session_headers = {}
            self._fail(request, "the server ended the session (HTTP 404)")
            self._emit_close()
            return
        content_type = response.headers.get("content-type", "").partition(";")[0]
        if response.is_success and content_type == "text/event-stream":
            async for data in _events(response):
                if self._accept(request, _parse(data), response):
                    return
            raise _AnswerError("the event stream ended without an answer")
        if content_type == "application/json":
            body = await _read_body(response)
            # An error status can carry the JSON-RPC error that explains it.
            if response.is_success or _is_error(body):
                if self._accept(request, _parse(body), response):
                    return
                raise _AnswerError("the server did not answer the request")
        raise _AnswerError(_describe(response))

    def _accept(
        self, request: JsonRpcRequest, data: Any, response: httpx.Response
    ) -> bool:
        """Pass on one message and return whether it answers *request*."""
        if not isinstance(data, dict):
            raise _AnswerError("the answer is not a JSON-RPC message")
        answers = "method" not in data
        if answers:
            # An error sent before the server read the request has no id.
            data["id"] = request.id
            result = data.get("result")
            if isinstance(result, dict):
                self._learn(request, result, response)
        self._emit_message(self._parse_json_rpc(data))
        return answers

    def _learn(
        self, request: JsonRpcRequest, result: dict[str, Any], response: httpx.Response
    ) -> None:
        """Remember what later requests need from this result."""
        if request.method == "initialize":
            self._session_headers = {
                "MCP-Protocol-Version": str(result.get("protocolVersion"))
            }
            if session_id := response.headers.get("mcp-session-id"):
                self._session_headers["Mcp-Session-Id"] = session_id
        elif request.method == "tools/list" and not self._session_headers:
            tools = result.get("tools")
            if isinstance(tools, list):
                result["tools"] = [tool for tool in tools if self._offer(tool)]

    def _offer(self, tool: Any) -> bool:
        """Return whether *tool* may be offered, and note its argument headers."""
        if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
            return True  # discovery reports these
        try:
            found = argument_headers(tool.get("inputSchema"))
        except (ValueError, RecursionError) as e:
            logger.warning("Skipping MCP tool %s: %s", tool["name"], e)
            return False
        self._argument_headers[tool["name"]] = found
        return True

    def _uses_session(self, request: JsonRpcRequest) -> bool:
        return "Mcp-Session-Id" in self._session_headers and (
            request.method != "initialize"
        )

    def _fail(self, request: JsonRpcRequest, reason: str) -> None:
        """Answer *request* with an error, so its caller stops waiting."""
        error = {"code": _NO_ANSWER, "message": reason}
        self._emit_message(JsonRpcResponse(id=request.id, error=error))


def _describe(response: httpx.Response) -> str:
    """Say what is wrong with a response that holds no JSON-RPC message."""
    if response.has_redirect_location:
        return f"HTTP {response.status_code} redirect refused"
    if response.status_code == 200:
        return f"unexpected content type {response.headers.get('content-type')!r}"
    return f"HTTP {response.status_code} {response.reason_phrase}"


def _parse(data: bytes) -> Any:
    try:
        return json.loads(data)
    except (ValueError, RecursionError) as e:
        raise _AnswerError(f"the answer is not valid JSON: {e}") from e


def _is_error(body: bytes) -> bool:
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return False
    return isinstance(data, dict) and isinstance(data.get("error"), dict)


async def _read_body(response: httpx.Response) -> bytes:
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body += chunk
        _check_size(len(body))
    return bytes(body)


async def _events(response: httpx.Response) -> AsyncIterator[bytes]:
    """Yield the data of each message in an event stream.

    httpx's own line reader also splits at characters such as U+2028, which
    are legal inside JSON text, so the lines are cut here.
    """
    line = bytearray()
    kind, data = b"", bytearray()
    after_cr = False
    async for chunk in response.aiter_bytes():
        if after_cr and chunk.startswith(b"\n"):
            chunk = chunk[1:]  # the second half of a CR LF
        after_cr = chunk.endswith(b"\r")
        *ends, rest = _LINE_END.split(chunk)
        for end in ends:
            line += end
            field, _, value = bytes(line).partition(b":")
            value = value.removeprefix(b" ")
            if not line:
                # Older servers open a stream with an event that has no data.
                if data.strip() and kind in (b"", b"message"):
                    yield bytes(data)
                kind, data = b"", bytearray()
            elif field == b"data":
                data += value + b"\n"
                _check_size(len(data))
            elif field == b"event":
                kind = value
            line.clear()
        line += rest
        _check_size(len(line))


def _check_size(size: int) -> None:
    if size > MAX_MESSAGE_BYTES:
        raise _AnswerError(f"the answer is larger than {MAX_MESSAGE_BYTES} bytes")
