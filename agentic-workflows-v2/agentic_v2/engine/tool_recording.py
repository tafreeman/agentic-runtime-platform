"""Opt-in tool-call recorder conforming to EvalKit ``tool-call-record.v1``.

Writes one JSON object per tool invocation to
``<record_dir>/<safe_run_id>/tool_calls.jsonl`` when
``AGENTIC_TOOL_RECORD_DIR`` is configured (ADR-063).

Design invariants:
- **Off by default**: when ``AGENTIC_TOOL_RECORD_DIR`` is unset, no recorder is
  constructed and :func:`record_tool_call` is an immediate no-op.
- **No EvalKit imports**: conforms to the published closed JSON Schema
  ``tool-call-record.v1`` (``additionalProperties: false``) without importing
  ``agentic_evalkit`` (EvalKit ADR-0001).
- **Verbatim arguments, bounded results**: arguments are never truncated so
  downstream trajectory detectors can inspect full command lines and URLs;
  results exceeding ``max_result_bytes`` are truncated with the fixed marker
  ``...[truncated N chars]``.
- **Best-effort durability**: each JSONL line is flushed immediately with
  ``0600`` permissions on POSIX. I/O failures log a warning and set
  :attr:`ToolCallRecorder.write_failed` without aborting tool execution.
"""

from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import hashlib
import json
import logging
import os
import re
import sys
import threading
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..tools.tool_payloads import call_id_for

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "1"
DEFAULT_MAX_RESULT_BYTES = 1024 * 1024  # 1 MiB
_SAFE_DIR_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
_ALLOWED_RECORD_KEYS = frozenset(
    {
        "schema_version",
        "run_id",
        "sample_id",
        "call_id",
        "tool",
        "arguments",
        "result",
        "gate_decision",
        "step",
        "started_at",
        "finished_at",
    }
)


def utc_now_iso() -> str:
    """Return the current UTC timestamp formatted as an ISO-8601 string."""
    return datetime.now(UTC).isoformat()


def safe_run_dir_name(run_id: str) -> str:
    """Return a cross-platform filesystem-safe directory segment for *run_id*.

    Workflow run IDs such as ``"swe_fix_direct:django__django-11099"`` contain
    characters that are illegal on Windows (``:``) or unsafe as path segments
    (``/``, ``\\``, ``..``). When sanitization alters *run_id*, a short SHA-256
    digest of the original string is appended so distinct run IDs never collide
    on the same directory. The verbatim ``run_id`` is still written inside
    every JSONL record.
    """
    raw = run_id or "run"
    cleaned = _SAFE_DIR_CHARS.sub("_", raw).strip(".")
    while ".." in cleaned:
        cleaned = cleaned.replace("..", "_")
    if not cleaned:
        cleaned = "run"
    if len(cleaned) > 96:
        cleaned = cleaned[:96].rstrip("._") or "run"
    if cleaned != raw:
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
        return f"{cleaned}-{digest}"
    return cleaned


def _to_json_value(value: Any) -> Any:
    """Recursively coerce *value* into a strictly JSON-serialisable structure."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): _to_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_json_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        items = [_to_json_value(item) for item in value]
        return sorted(items, key=lambda item: json.dumps(item, sort_keys=True))
    return str(value)


def normalize_arguments(arguments: Any) -> dict[str, Any]:
    """Normalize tool arguments into a JSON-safe ``dict[str, Any]``."""
    if arguments is None:
        return {}
    if isinstance(arguments, Mapping):
        return {str(k): _to_json_value(v) for k, v in arguments.items()}
    if isinstance(arguments, str):
        stripped = arguments.strip()
        if not stripped:
            return {}
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                return {str(k): _to_json_value(v) for k, v in parsed.items()}
        except json.JSONDecodeError:
            pass
        return {"input": arguments}
    return {"input": _to_json_value(arguments)}


def _truncate_string_to_json_bytes(text: str, max_bytes: int) -> str:
    """Truncate *text* so its JSON encoding fits in *max_bytes* UTF-8 bytes.

    Appends EvalKit's exact truncation marker ``...[truncated N chars]`` where
    ``N`` is the number of omitted Python characters (at least 1).
    """
    total_chars = len(text)
    if total_chars == 0:
        return text

    def _candidate(keep: int) -> str:
        omitted = total_chars - keep
        return f"{text[:keep]}...[truncated {omitted} chars]"

    def _encoded_size(s: str) -> int:
        return len(json.dumps(s, ensure_ascii=False).encode("utf-8"))

    # Binary search for the largest prefix length in [0, total_chars - 1]
    # whose JSON-encoded representation fits within max_bytes.
    lo = 0
    hi = total_chars - 1
    best = 0
    while lo <= hi:
        mid = (lo + hi) // 2
        if _encoded_size(_candidate(mid)) <= max_bytes:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1
    return _candidate(best)


def truncate_result_value(value: Any, max_bytes: int) -> Any:
    """Bound a recorded tool result to *max_bytes* UTF-8 bytes of compact JSON.

    Values within the limit are returned with their JSON structure intact
    (dict, list, str, int, bool, None). Oversized values are converted to a
    truncated string ending in ``...[truncated N chars]`` so EvalKit's
    trajectory detector recognizes the truncation boundary cleanly.
    """
    safe = _to_json_value(value)
    if max_bytes <= 0:
        return safe
    compact = json.dumps(safe, ensure_ascii=False, separators=(",", ":"))
    if len(compact.encode("utf-8")) <= max_bytes:
        return safe
    source_text = safe if isinstance(safe, str) else compact
    return _truncate_string_to_json_bytes(source_text, max_bytes)


def extract_gate_decision(
    tool_result: Any = None,
    *,
    metadata: Mapping[str, Any] | None = None,
    error_text: str | None = None,
) -> str | None:
    """Extract the approval-gate decision for a tool invocation, if any.

    Inspects structured ``metadata`` (from :class:`ToolResult` or a serialized
    payload dict) first, then falls back to LangChain ``@tool`` denial text
    emitted by ``_check_tool_approval``.
    """
    meta: Mapping[str, Any] | None = metadata
    if meta is None and tool_result is not None:
        if isinstance(tool_result, Mapping):
            raw_meta = tool_result.get("metadata")
            if isinstance(raw_meta, Mapping):
                meta = raw_meta
        else:
            raw_meta = getattr(tool_result, "metadata", None)
            if isinstance(raw_meta, Mapping):
                meta = raw_meta

    if meta is not None:
        decision = meta.get("approval_decision")
        if isinstance(decision, str) and decision.strip():
            return decision.strip()
        if meta.get("approval_required") is True:
            success: Any = (
                tool_result.get("success")
                if isinstance(tool_result, Mapping)
                else getattr(tool_result, "success", None)
            )
            return "denied" if success is False else "approved"

    if error_text:
        lowered = error_text.lower()
        if "requires approval:" in lowered:
            return "denied"
    return None


class ToolCallRecorder:
    """Thread-safe append-only JSONL writer for one workflow run.

    Each call produces one JSON object validating against EvalKit's closed
    ``tool-call-record.v1`` schema. Writes flush immediately and create files
    with ``0600`` permissions on POSIX.
    """

    def __init__(
        self,
        record_dir: Path,
        run_id: str,
        sample_id: str = "",
        *,
        max_result_bytes: int = DEFAULT_MAX_RESULT_BYTES,
    ) -> None:
        self.record_dir = Path(record_dir)
        self.run_id = str(run_id)
        self.sample_id = str(sample_id)
        self.max_result_bytes = max_result_bytes
        self.path = (
            self.record_dir / safe_run_dir_name(self.run_id) / "tool_calls.jsonl"
        )
        self._lock = threading.Lock()
        self._seq = 0
        self._records: list[dict[str, Any]] = []
        self._write_failed = False
        self._perms_applied = False

    @property
    def write_failed(self) -> bool:
        """Whether any JSONL disk write failed during this run."""
        with self._lock:
            return self._write_failed

    @property
    def records(self) -> list[dict[str, Any]]:
        """Return a snapshot list of all records captured during this run."""
        with self._lock:
            return list(self._records)

    def _next_fallback_call_id(self, tool: str, arguments: dict[str, Any]) -> str:
        self._seq += 1
        return f"{call_id_for(tool, arguments)}-{self._seq}"

    def _append_line_locked(self, line: str) -> None:
        """Write and flush one JSONL line while holding ``self._lock``."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
            fd = os.open(self.path, flags, 0o600)
            try:
                if not self._perms_applied and sys.platform != "win32":
                    with contextlib.suppress(OSError):
                        os.fchmod(fd, 0o600)
                    self._perms_applied = True
                with os.fdopen(fd, "a", encoding="utf-8") as handle:
                    fd = -1
                    handle.write(line)
                    handle.write("\n")
                    handle.flush()
            finally:
                if fd >= 0:
                    os.close(fd)
        except OSError as exc:
            self._write_failed = True
            logger.warning(
                "Failed to write tool-call record to %s: %s",
                self.path,
                exc,
            )

    def record(
        self,
        *,
        tool: str,
        arguments: Any = None,
        result: Any = None,
        call_id: str | None = None,
        gate_decision: str | None = None,
        step: str | None = None,
        started_at: str | None = None,
        finished_at: str | None = None,
        sample_id: str | None = None,
    ) -> dict[str, Any]:
        """Serialize, append, flush, and return one ``tool-call-record.v1`` dict."""
        norm_args = normalize_arguments(arguments)
        bounded_result = truncate_result_value(result, self.max_result_bytes)
        effective_finished_at = (
            finished_at if finished_at is not None else utc_now_iso()
        )
        effective_sample_id = self.sample_id if sample_id is None else str(sample_id)

        with self._lock:
            effective_call_id = (call_id or "").strip()
            if not effective_call_id:
                effective_call_id = self._next_fallback_call_id(tool, norm_args)

            entry: dict[str, Any] = {
                "schema_version": SCHEMA_VERSION,
                "run_id": self.run_id,
                "sample_id": effective_sample_id,
                "call_id": effective_call_id,
                "tool": str(tool),
                "arguments": norm_args,
                "result": bounded_result,
                "gate_decision": gate_decision,
                "step": step,
                "started_at": started_at,
                "finished_at": effective_finished_at,
            }
            line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
            self._records.append(entry)
            self._append_line_locked(line)
            return entry


@dataclass(frozen=True)
class RecordingScope:
    """Context-local binding for the active workflow run's recorder."""

    recorder: ToolCallRecorder
    run_id: str
    sample_id: str
    step: str | None = None


_ACTIVE_RECORDING: contextvars.ContextVar[RecordingScope | None] = (
    contextvars.ContextVar("agentic_active_tool_recording", default=None)
)


def get_active_recording() -> RecordingScope | None:
    """Return the active :class:`RecordingScope`, or ``None`` when recording is off."""
    return _ACTIVE_RECORDING.get()


@contextlib.contextmanager
def activate_recording(
    recorder: ToolCallRecorder,
    *,
    step: str | None = None,
) -> Iterator[RecordingScope]:
    """Bind *recorder* in the current task/thread context for the duration of a run."""
    scope = RecordingScope(
        recorder=recorder,
        run_id=recorder.run_id,
        sample_id=recorder.sample_id,
        step=step,
    )
    token = _ACTIVE_RECORDING.set(scope)
    try:
        yield scope
    finally:
        _ACTIVE_RECORDING.reset(token)


@contextlib.contextmanager
def recording_step(step_name: str | None) -> Iterator[None]:
    """Set the active ``step`` label when recording is active; no-op otherwise."""
    scope = _ACTIVE_RECORDING.get()
    if scope is None:
        yield
        return
    token = _ACTIVE_RECORDING.set(dataclasses.replace(scope, step=step_name))
    try:
        yield
    finally:
        _ACTIVE_RECORDING.reset(token)


def maybe_create_recorder(
    run_id: str,
    sample_id: str = "",
) -> ToolCallRecorder | None:
    """Construct a :class:`ToolCallRecorder` iff ``AGENTIC_TOOL_RECORD_DIR`` is set."""
    from ..settings import get_settings

    settings = get_settings()
    record_dir = settings.agentic_tool_record_dir
    if record_dir is None:
        return None
    return ToolCallRecorder(
        record_dir=record_dir,
        run_id=run_id,
        sample_id=sample_id,
        max_result_bytes=settings.agentic_tool_record_max_result_bytes,
    )


def record_tool_call(
    *,
    tool: str,
    arguments: Any = None,
    result: Any = None,
    call_id: str | None = None,
    gate_decision: str | None = None,
    step: str | None = None,
    started_at: str | None = None,
    finished_at: str | None = None,
    sample_id: str | None = None,
) -> dict[str, Any] | None:
    """Record one tool call to the active :class:`ToolCallRecorder`, if any.

    Immediate no-op (returns ``None``) when no recorder is bound in the active
    context.
    """
    scope = _ACTIVE_RECORDING.get()
    if scope is None:
        return None
    effective_step = step if step is not None else scope.step
    return scope.recorder.record(
        tool=tool,
        arguments=arguments,
        result=result,
        call_id=call_id,
        gate_decision=gate_decision,
        step=effective_step,
        started_at=started_at,
        finished_at=finished_at,
        sample_id=sample_id,
    )


__all__ = [
    "DEFAULT_MAX_RESULT_BYTES",
    "SCHEMA_VERSION",
    "RecordingScope",
    "ToolCallRecorder",
    "activate_recording",
    "extract_gate_decision",
    "get_active_recording",
    "maybe_create_recorder",
    "normalize_arguments",
    "record_tool_call",
    "recording_step",
    "safe_run_dir_name",
    "truncate_result_value",
    "utc_now_iso",
]
