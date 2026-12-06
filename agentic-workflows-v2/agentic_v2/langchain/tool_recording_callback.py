"""LangChain callback adapter for opt-in ARP tool-call recording (ADR-063).

Attaches to ``run_config["callbacks"]`` inside :class:`WorkflowRunner` only
when recording is active. Captures full arguments, untruncated results (bounded
only by ``ToolCallRecorder.max_result_bytes``), provider ``tool_call_id`` when
exposed, workflow ``step`` name, gate denial decisions, and UTC timestamps.
"""

from __future__ import annotations

import ast
import json
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler

from ..engine.tool_recording import (
    ToolCallRecorder,
    extract_gate_decision,
    get_active_recording,
    normalize_arguments,
    utc_now_iso,
)

if TYPE_CHECKING:
    from collections.abc import Callable


@dataclass(frozen=True)
class _PendingToolCall:
    """In-flight metadata tracked between ``on_tool_start`` and end/error."""

    tool: str
    arguments: dict[str, Any]
    call_id: str | None
    step: str | None
    started_at: str


def _parse_langchain_tool_inputs(
    inputs: dict[str, Any] | None,
    input_str: str,
) -> dict[str, Any]:
    """Extract structured tool arguments from LangChain's callback payload.

    LangChain 1.x passes structured ``inputs`` on newer paths and may pass a
    JSON string or Python ``repr(dict)`` in ``input_str`` on older/sync paths.
    """
    if isinstance(inputs, Mapping):
        return normalize_arguments(inputs)

    stripped = input_str.strip() if isinstance(input_str, str) else ""
    if not stripped:
        return {}

    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return normalize_arguments(parsed)
    except json.JSONDecodeError:
        pass

    try:
        literal = ast.literal_eval(stripped)
        if isinstance(literal, dict):
            return normalize_arguments(literal)
    except (SyntaxError, ValueError):
        pass

    return {"input": input_str}


def _unwrap_tool_output(output: Any) -> tuple[Any, str | None, str | None]:
    """Unwrap a LangChain ``ToolMessage`` (if given) into ``(value, call_id, name)``."""
    tool_call_id = getattr(output, "tool_call_id", None)
    tool_name = getattr(output, "name", None)
    if hasattr(output, "content") and (
        isinstance(tool_call_id, str) or type(output).__name__ == "ToolMessage"
    ):
        return (
            output.content,
            tool_call_id if isinstance(tool_call_id, str) and tool_call_id else None,
            tool_name if isinstance(tool_name, str) and tool_name else None,
        )
    return output, None, None


class ToolRecordingCallbackHandler(BaseCallbackHandler):
    """Record LangChain / LangGraph tool invocations via :class:`ToolCallRecorder`.

    Thread-safe: LangGraph's ``ToolNode`` may execute synchronous ``@tool``
    functions on worker threads, so pending call state is guarded by a lock
    and the recorder reference is held directly on the handler rather than
    relying solely on a ``ContextVar``.
    """

    raise_error: bool = False

    def __init__(
        self,
        recorder: ToolCallRecorder,
        *,
        step_resolver: Callable[[], str | None] | None = None,
    ) -> None:
        super().__init__()
        self._recorder = recorder
        self._step_resolver = step_resolver
        self._lock = threading.Lock()
        self._pending: dict[str, _PendingToolCall] = {}

    @property
    def recorder(self) -> ToolCallRecorder:
        """The bound :class:`ToolCallRecorder` instance."""
        return self._recorder

    def _resolve_step(self, metadata: dict[str, Any] | None) -> str | None:
        if isinstance(metadata, Mapping):
            arp_step = metadata.get("arp_step")
            if isinstance(arp_step, str) and arp_step:
                return arp_step
        if self._step_resolver is not None:
            resolved = self._step_resolver()
            if resolved:
                return resolved
        scope = get_active_recording()
        if scope is not None and scope.step:
            return scope.step
        return None

    def on_tool_start(
        self,
        serialized: dict[str, Any],
        input_str: str,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        inputs: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """Capture start timestamp, tool name, arguments, and step label."""
        del parent_run_id, tags
        raw_name = (
            serialized.get("name") if isinstance(serialized, Mapping) else None
        ) or kwargs.get("name")
        tool_name = str(raw_name) if raw_name else "unknown"
        arguments = _parse_langchain_tool_inputs(inputs, input_str)

        raw_call_id = kwargs.get("tool_call_id")
        if not raw_call_id and isinstance(metadata, Mapping):
            raw_call_id = metadata.get("tool_call_id")
        call_id = (
            str(raw_call_id).strip()
            if isinstance(raw_call_id, str) and raw_call_id.strip()
            else None
        )

        pending = _PendingToolCall(
            tool=tool_name,
            arguments=arguments,
            call_id=call_id,
            step=self._resolve_step(metadata),
            started_at=utc_now_iso(),
        )
        with self._lock:
            self._pending[str(run_id)] = pending

    def on_tool_end(
        self,
        output: Any,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        **kwargs: Any,
    ) -> None:
        """Emit the completed tool call record to the bound recorder."""
        del parent_run_id
        with self._lock:
            pending = self._pending.pop(str(run_id), None)

        value, msg_call_id, msg_name = _unwrap_tool_output(output)
        tool_name = (
            pending.tool
            if pending is not None and pending.tool != "unknown"
            else (msg_name or str(kwargs.get("name") or "unknown"))
        )
        call_id = (
            (pending.call_id if pending is not None else None)
            or msg_call_id
            or (str(kwargs["tool_call_id"]) if kwargs.get("tool_call_id") else None)
        )
        error_text = value if isinstance(value, str) else None
        gate_decision = extract_gate_decision(value, error_text=error_text)

        self._recorder.record(
            tool=tool_name,
            arguments=pending.arguments if pending is not None else {},
            result=value,
            call_id=call_id,
            gate_decision=gate_decision,
            step=pending.step if pending is not None else self._resolve_step(None),
            started_at=pending.started_at if pending is not None else None,
            finished_at=utc_now_iso(),
        )

    def on_tool_error(
        self,
        error: BaseException,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        **kwargs: Any,
    ) -> None:
        """Emit a failed tool call record when a LangChain tool raises."""
        del parent_run_id
        with self._lock:
            pending = self._pending.pop(str(run_id), None)

        tool_name = (
            pending.tool
            if pending is not None
            else str(kwargs.get("name") or "unknown")
        )
        error_str = f"{type(error).__name__}: {error}"
        gate_decision = extract_gate_decision(error_text=str(error))

        self._recorder.record(
            tool=tool_name,
            arguments=pending.arguments if pending is not None else {},
            result={"error": error_str},
            call_id=pending.call_id if pending is not None else None,
            gate_decision=gate_decision,
            step=pending.step if pending is not None else self._resolve_step(None),
            started_at=pending.started_at if pending is not None else None,
            finished_at=utc_now_iso(),
        )


__all__ = ["ToolRecordingCallbackHandler"]
