"""The MCP protocol versions this client speaks.

Up to 2025-11-25 a connection starts with an ``initialize`` handshake. From
2026-07-28 there is no handshake: every request says which version it uses.
See ADR-065.
"""

HANDSHAKE_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
LATEST_HANDSHAKE_VERSION = HANDSHAKE_VERSIONS[-1]
CURRENT_VERSION = "2026-07-28"

# Keys of the ``_meta`` object that every 2026-07-28 request carries.
META_PROTOCOL_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CLIENT_INFO = "io.modelcontextprotocol/clientInfo"
META_CLIENT_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
META_SERVER_INFO = "io.modelcontextprotocol/serverInfo"
