"""HTTP headers that 2026-07-28 copies from the message body.

The rules are in the "Request Metadata" section of
https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http
"""

import base64
import re
from collections.abc import Iterator
from typing import Any

from agentic_v2.integrations.mcp.protocol.versions import META_PROTOCOL_VERSION

ANNOTATION = "x-mcp-header"

# The parameter that names what a request is about, by method.
_NAME_PARAMS = {"tools/call": "name", "prompts/get": "name", "resources/read": "uri"}
_HEADER_NAME = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
_PLAIN_VALUE = re.compile(r"[\x20-\x7e]*")
_ALLOWED_TYPES = ("string", "integer", "boolean")

# Property path of an argument, mapped to the header it is copied to.
HeaderMap = dict[tuple[str, ...], str]


def encode_value(value: Any) -> str:
    """Return *value* as header text, in Base64 when plain ASCII cannot hold it."""
    text = str(value).lower() if isinstance(value, bool) else str(value)
    plain = _PLAIN_VALUE.fullmatch(text) and text == text.strip()
    if plain and not (text.startswith("=?base64?") and text.endswith("?=")):
        return text
    return f"=?base64?{base64.b64encode(text.encode()).decode('ascii')}?="


def argument_headers(input_schema: Any) -> HeaderMap:
    """Return the arguments that a tool's schema asks to have copied to headers.

    Raises:
        ValueError: If an annotation breaks the specification's rules. The
            tool must then not be offered.
    """
    found: HeaderMap = {}
    for path, schema in _annotated(input_schema, ()):
        name = schema[ANNOTATION]
        if path is None:
            raise ValueError(f"{ANNOTATION} is only allowed on plain properties")
        if not isinstance(name, str) or not _HEADER_NAME.fullmatch(name):
            raise ValueError(f"{name!r} is not a valid header name")
        if schema.get("type") not in _ALLOWED_TYPES:
            raise ValueError(f"{'.'.join(path)} has a type that no header can carry")
        if name.lower() in (known.lower() for known in found.values()):
            raise ValueError(f"header {name!r} is used twice")
        found[path] = name
    return found


def _annotated(
    schema: Any, path: tuple[str, ...] | None
) -> Iterator[tuple[tuple[str, ...] | None, dict[str, Any]]]:
    """Yield each annotated schema with its property path.

    The path is None where the schema was reached through anything other than
    a chain of ``properties``, or is the root itself.
    """
    if isinstance(schema, list):
        for item in schema:
            yield from _annotated(item, None)
        return
    if not isinstance(schema, dict):
        return
    if ANNOTATION in schema:
        yield path or None, schema
    for keyword, value in schema.items():
        if keyword in ("default", "examples", "const", "enum"):
            continue  # data, not schemas
        if keyword == "properties" and isinstance(value, dict):
            for name, child in value.items():
                yield from _annotated(child, None if path is None else (*path, name))
        elif keyword in ("$defs", "definitions", "patternProperties") and isinstance(
            value, dict
        ):
            yield from _annotated(list(value.values()), None)
        else:
            yield from _annotated(value, None)


def request_headers(
    method: str, params: dict[str, Any], arguments: HeaderMap
) -> dict[str, str]:
    """Return the headers that a request needs, or none before 2026-07-28."""
    version = (params.get("_meta") or {}).get(META_PROTOCOL_VERSION)
    if version is None:
        return {}
    headers = {"MCP-Protocol-Version": version, "Mcp-Method": method}
    if method in _NAME_PARAMS:
        headers["Mcp-Name"] = encode_value(params.get(_NAME_PARAMS[method], ""))
    for path, name in arguments.items():
        value: Any = params.get("arguments")
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        if value is not None:
            headers[f"Mcp-Param-{name}"] = encode_value(value)
    return headers
