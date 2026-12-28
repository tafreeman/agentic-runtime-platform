"""Tool call ids and tool result payload helpers.

Holds the size limit for tool results, the name rule for MCP tools, the
deterministic call id, and the functions that turn a tool result into a bounded JSON payload. It imports only
the standard library, so both ``tools`` and ``engine`` can use it without
depending on each other. ``engine.tool_execution`` re-exports these names.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

MAX_TOOL_RESULT_CHARS = 12000


def is_mcp_tool_name(name: str) -> bool:
    """Return whether a step's ``tools:`` entry names an MCP tool (ADR-066)."""
    return name.startswith("mcp_")


def call_id_for(tool_name: str, tool_args: dict[str, Any]) -> str:
    """Deterministic, process-stable call id for a tool call.

    Used as the fallback identifier when a provider omits a tool-call ``id``.
    Derived with :mod:`hashlib` (not the builtin ``hash``) so the value is
    stable across processes regardless of ``PYTHONHASHSEED``.
    """
    material = f"{tool_name}\x00{json.dumps(tool_args, sort_keys=True, default=str)}"
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]
    return f"tool-{digest}"


def truncate_tool_result(text: str) -> str:
    """Bound tool payload size to avoid runaway context growth."""
    if len(text) <= MAX_TOOL_RESULT_CHARS:
        return text
    return text[:MAX_TOOL_RESULT_CHARS] + "\n[truncated]"


def tool_result_to_payload(tool_result: Any) -> dict[str, Any]:
    """Build the untruncated dict payload for a ToolResult-like object."""
    return {
        "success": bool(getattr(tool_result, "success", False)),
        "data": getattr(tool_result, "data", None),
        "error": getattr(tool_result, "error", None),
        "metadata": getattr(tool_result, "metadata", {}),
        "execution_time_ms": getattr(tool_result, "execution_time_ms", 0.0),
        "tool_name": getattr(tool_result, "tool_name", ""),
    }


def serialize_tool_result(tool_result: Any) -> str:
    """Serialize a ToolResult-like object as compact JSON."""
    payload = tool_result_to_payload(tool_result)
    return truncate_tool_result(json.dumps(payload, default=str))
