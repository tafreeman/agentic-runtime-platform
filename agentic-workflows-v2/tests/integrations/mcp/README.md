# MCP integration tests

This directory tests the repository's MCP (Model Context Protocol) client library with
mocks, local temporary files, and a small server that runs on the same machine, so it
needs no network and no third-party MCP server. From the repository root:

```powershell
python -m pytest agentic-workflows-v2\tests\integrations\mcp -q
```

While you work on one part of the client, run only the file that covers it:

```powershell
python -m pytest `
  agentic-workflows-v2\tests\integrations\mcp\test_tool_adapter.py `
  -q
```

The files split the client by behavior:

| File | Behavior |
| --- | --- |
| `test_config_loader.py` | Config parsing, variables, precedence, and caching |
| `test_connection_manager.py` | Connect, reuse, retry, auth suppression, and cleanup |
| `test_protocol_client_concurrency.py` | Concurrent JSON-RPC requests |
| `test_tool_adapter.py` | Schema passthrough, content, errors, and timeouts |
| `test_error_envelope.py` | Error category and retryability contract |
| `test_local_server.py` | Handshake, listing, reading, and calling over stdio and WebSocket |
| `test_output_safety.py` | Size estimates, truncation, storage, and paths |

`conftest.py` contains shared mock clients, transports, responses, and server
configurations.

When adding a test:

- use `pytest.mark.asyncio` for async behavior;
- use temporary directories for output storage;
- to check that client and server understand each other, use `local_server.py`,
  over stdio or a loopback WebSocket, and nothing outside this machine;
- assert the structured error envelope, not only its display text;
- cover valid empty results separately from access or protocol failures.

The current suite does not cover third-party MCP servers, and tests for those need an
opt-in marker, bounded timeouts, and credential isolation.
