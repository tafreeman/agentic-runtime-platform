"""A small MCP server that answers with the shapes the specification gives.

``reply`` holds the protocol. The tests serve it over a loopback WebSocket,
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


class LocalServer:
    """One client session."""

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

        after: list[dict[str, Any]] = []
        if method == "initialize":
            result: Any = {
                "protocolVersion": params["protocolVersion"],
                "capabilities": CAPABILITIES,
                "serverInfo": {"name": "local", "version": "1.0"},
            }
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "resources/list":
            result = {"resources": RESOURCES}
        elif method == "resources/read":
            result = {"contents": CONTENTS[params["uri"]]}
        elif method == "prompts/list":
            result = {"prompts": PROMPTS}
        elif method == "prompts/get":
            text = f"Greet {params.get('arguments', {}).get('who', 'nobody')}"
            content = {"type": "text", "text": text}
            result = {"messages": [{"role": "user", "content": content}]}
        elif method == "tools/call":
            text = params["arguments"]["text"] * params["arguments"].get("times", 1)
            result = {"content": [{"type": "text", "text": text}]}
            after = [{"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}]
        else:
            return [self._error(message, -32601, "Method not found")]
        return [{"jsonrpc": "2.0", "id": message["id"], "result": result}, *after]

    @staticmethod
    def _error(message: dict[str, Any], code: int, text: str) -> dict[str, Any]:
        error = {"code": code, "message": text}
        return {"jsonrpc": "2.0", "id": message["id"], "error": error}


def main(args: list[str]) -> None:
    """Serve stdio.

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
    server = LocalServer()
    for line in sys.stdin:
        for message in server.reply(json.loads(line)):
            print(json.dumps(message), flush=True)
    if "--stubborn" in args:
        time.sleep(60)


if __name__ == "__main__":
    main(sys.argv[1:])
