"""Serve the local MCP servers over loopback HTTP, as strictly as the spec asks."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .local_server import CURRENT_VERSION, META, CurrentServer, LocalServer


class HttpServer(ThreadingHTTPServer):
    """An MCP endpoint that records the requests it gets."""

    daemon_threads = True

    def __init__(self, server: LocalServer) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.mcp = server
        self.requests: list[tuple[str, dict[str, str], dict[str, Any]]] = []
        self.sessions: set[str] = set()
        self.version = ""
        # Answers the next POSTs in place of the server, one entry each.
        self.scripted: list[Callable[[BaseHTTPRequestHandler], None]] = []

    @property
    def url(self) -> str:
        """The address of the MCP endpoint."""
        return f"http://127.0.0.1:{self.server_port}/mcp"


class _Handler(BaseHTTPRequestHandler):
    server: HttpServer

    def log_message(self, *args: Any) -> None:
        """Keep the test output clean."""

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        headers = {name.lower(): value for name, value in self.headers.items()}
        self.server.requests.append(("POST", headers, body))
        if self.server.scripted:
            self.server.scripted.pop(0)(self)
            return
        check = (
            self._check_current
            if isinstance(self.server.mcp, CurrentServer)
            else self._check_handshake
        )
        if problem := check(headers, body):
            self.answer(problem, b"")
            return
        messages = self.server.mcp.reply(body)
        if "id" not in body:
            self.answer(202, b"")
        elif "error" in messages[0]:
            # Only the current protocol gives these errors an HTTP error status.
            unknown = messages[0]["error"]["code"] == -32601
            current = isinstance(self.server.mcp, CurrentServer)
            status = (404 if unknown else 400) if current else 200
            self.answer(status, json.dumps(messages[0]))
        elif body["method"] == "initialize":
            session = f"session-{len(self.server.sessions) + 1}"
            self.server.sessions.add(session)
            self.server.version = messages[0]["result"]["protocolVersion"]
            self.answer(200, json.dumps(messages[0]), {"Mcp-Session-Id": session})
        elif body["method"] == "tools/call":
            # The final response comes last on a stream.
            self.stream("".join(event(m) for m in reversed(messages)))
        else:
            self.answer(200, json.dumps(messages[0]))

    def do_DELETE(self) -> None:
        self.server.requests.append(("DELETE", {}, {}))
        self.server.sessions.discard(self.headers.get("Mcp-Session-Id", ""))
        self.answer(200, b"")

    def _check_handshake(self, headers: dict[str, str], body: dict[str, Any]) -> int:
        if body["method"] == "initialize":
            return 0
        if "mcp-session-id" not in headers:
            return 400
        if headers["mcp-session-id"] not in self.server.sessions:
            return 404
        return 0 if headers["mcp-protocol-version"] == self.server.version else 400

    def _check_current(self, headers: dict[str, str], body: dict[str, Any]) -> int:
        params = body["params"]
        name = params.get("name") or params.get("uri")
        expected = {
            "mcp-protocol-version": params["_meta"][META + "protocolVersion"],
            "mcp-method": body["method"],
            **({"mcp-name": name} if name else {}),
        }
        accepts = headers["accept"]
        ok = (
            all(headers.get(key) == value for key, value in expected.items())
            and "application/json" in accepts
            and "text/event-stream" in accepts
        )
        return 0 if ok else 400

    def answer(
        self, status: int, body: str | bytes, headers: dict[str, str] | None = None
    ) -> None:
        """Send one JSON answer."""
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def stream(self, body: str) -> None:
        """Send an event stream that ends when the connection closes."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())


def event(message: dict[str, Any]) -> str:
    """One server-sent event that carries *message*."""
    return f"event: message\ndata: {json.dumps(message)}\n\n"


@contextmanager
def serve_http(server: LocalServer) -> Iterator[HttpServer]:
    """Run *server* on a free loopback port."""
    http = HttpServer(server)
    thread = threading.Thread(target=http.serve_forever, args=(0.01,), daemon=True)
    thread.start()
    try:
        yield http
    finally:
        http.shutdown()
        http.server_close()


__all__ = ["CURRENT_VERSION", "HttpServer", "event", "serve_http"]
