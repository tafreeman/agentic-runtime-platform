"""Two small MCP servers that answer with the shapes the specification gives.

``LocalServer`` speaks the versions that start with an ``initialize``
handshake and ``CurrentServer`` speaks 2026-07-28, which has none. ``reply``
holds the protocol. The tests serve both over loopback HTTP and WebSocket,
and run this file as a subprocess for stdio. The payloads match what the
official Python SDK's server sends.
"""

from __future__ import annotations

import json
import signal
import sys
import time
from pathlib import Path
from typing import Any

CAPABILITIES = {
    "tools": {"listChanged": True},
    "resources": {},  # an empty object still declares the capability
    "prompts": {"listChanged": False},
}
TOOLS = [
    {"name": "echo", "description": "Echo", "inputSchema": {"type": "object"}},
    {"description": "no name, so the client must skip it"},
]
NESTED_TOOL = {
    "name": "nested.tool",
    "description": "Takes an object",
    "inputSchema": {
        "type": "object",
        "properties": {
            "range": {
                "type": "object",
                "properties": {"first": {"type": "integer"}},
                "required": ["first"],
            }
        },
        "required": ["range"],
    },
}
RESOURCES = [
    {"uri": "demo://note", "name": "note", "mimeType": "text/plain"},
    {"uri": "demo://logo", "mimeType": "image/png"},
    {"uri": "demo://empty"},
    {"name": "no uri, so the client must skip it"},
]
PROMPTS = [{"name": "greet", "description": "Greet", "arguments": [{"name": "who"}]}]
CONTENTS = {
    "demo://note": [{"uri": "demo://note", "mimeType": "text/plain", "text": "hello"}],
    "demo://logo": [{"uri": "demo://logo", "mimeType": "image/png", "blob": "aGk="}],
    "demo://empty": [],
}


CURRENT_VERSION = "2026-07-28"
META = "io.modelcontextprotocol/"


class LocalServer:
    """One client session with a server that needs the handshake."""

    def __init__(self) -> None:
        self.ready = False

    def reply(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        """Return the messages the server sends in answer to *message*."""
        method, params = message["method"], message.get("params") or {}
        if method == "notifications/initialized":
            self.ready = True
        if "id" not in message:
            return []
        if method != "initialize" and not self.ready:
            return [self._error(message, -32600, "Not initialized")]

        if method == "initialize":
            result: Any = {
                "protocolVersion": params["protocolVersion"],
                "capabilities": CAPABILITIES,
                "serverInfo": {"name": "local", "version": "1.0"},
            }
        else:
            result = self._result(method, params)
        if result is None:
            return [self._error(message, -32601, "Method not found")]
        after: list[dict[str, Any]] = []
        if method == "tools/call":
            after = [{"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}]
        return [{"jsonrpc": "2.0", "id": message["id"], "result": result}, *after]

    @staticmethod
    def _result(method: str, params: dict[str, Any]) -> dict[str, Any] | None:
        if method == "tools/list":
            return {"tools": TOOLS}
        if method == "resources/list":
            return {"resources": RESOURCES}
        if method == "resources/read":
            return {"contents": CONTENTS[params["uri"]]}
        if method == "prompts/list":
            return {"prompts": PROMPTS}
        if method == "prompts/get":
            text = f"Greet {params.get('arguments', {}).get('who', 'nobody')}"
            content = {"type": "text", "text": text}
            return {"messages": [{"role": "user", "content": content}]}
        if method == "tools/call":
            text = params["arguments"]["text"] * params["arguments"].get("times", 1)
            return {"content": [{"type": "text", "text": text}]}
        return None

    @staticmethod
    def _error(message: dict[str, Any], code: int, text: str) -> dict[str, Any]:
        error = {"code": code, "message": text}
        return {"jsonrpc": "2.0", "id": message["id"], "error": error}


class CurrentServer(LocalServer):
    """A server that has only 2026-07-28 and checks every request for it."""

    def __init__(self, versions: tuple[str, ...] = (CURRENT_VERSION,)) -> None:
        super().__init__()
        self.versions = versions

    def reply(self, message: dict[str, Any]) -> list[dict[str, Any]]:
        """Return the one answer to *message*."""
        method, params = message["method"], message.get("params") or {}
        meta = params.get("_meta") or {}
        if META + "clientCapabilities" not in meta:
            return [self._error(message, -32602, "Missing request metadata")]
        if meta.get(META + "protocolVersion") not in self.versions:
            error = self._error(message, -32022, "Unsupported protocol version")
            error["error"]["data"] = {"supported": list(self.versions)}
            return [error]
        if method == "server/discover":
            result: Any = {
                "supportedVersions": list(self.versions),
                "capabilities": CAPABILITIES,
                "_meta": {META + "serverInfo": {"name": "local", "version": "1.0"}},
            }
        elif params.get("arguments", {}).get("text") == "ask me":
            result = {"resultType": "input_required", "inputRequests": {}}
        else:
            result = self._result(method, params)
        if result is None:
            return [self._error(message, -32601, "Method not found")]
        result = {"resultType": "complete", **result}
        return [{"jsonrpc": "2.0", "id": message["id"], "result": result}]


def main(args: list[str]) -> None:
    """Serve stdio.

    ``--current`` serves 2026-07-28 only. ``--exit-on-probe`` and
    ``--ignore-probe`` are older servers that stop, or say nothing, when the
    first message is not ``initialize``. ``--log FILE`` records each method,
    offers one more tool and stops after a call that says so.

    ``--hang-once FILE`` ignores the client on the first run, and
    ``--stubborn`` does not stop when it is asked to.
    """
    if "--stubborn" in args:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if "--hang-once" in args:
        marker = Path(args[args.index("--hang-once") + 1])
        if not marker.exists():
            marker.touch()
            time.sleep(60)
    sys.stderr.write("log line\n" * 20_000)  # 180 KB
    server = CurrentServer() if "--current" in args else LocalServer()
    log = Path(args[args.index("--log") + 1]) if "--log" in args else None
    if log:
        TOOLS.append(NESTED_TOOL)
    for line in sys.stdin:
        request = json.loads(line)
        if log:
            with log.open("a") as file:
                file.write(request["method"] + "\n")
        if request["method"] == "server/discover":
            if "--exit-on-probe" in args:
                return
            if "--ignore-probe" in args:
                continue
        for message in server.reply(request):
            print(json.dumps(message), flush=True)
        if log and "stop after this" in line:
            return
    if "--stubborn" in args:
        time.sleep(60)


if __name__ == "__main__":
    main(sys.argv[1:])
