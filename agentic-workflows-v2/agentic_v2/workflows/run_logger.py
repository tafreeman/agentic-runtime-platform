"""Structured JSON run logger for workflow evaluations.

Captures per-step and per-workflow data for offline evaluation:
- Step: input, output, model, tier, duration, tokens, errors, retries
- Workflow: status, success_rate, total_duration, dataset metadata

Runs are stored as JSON files under a configurable directory (default: runs/).
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import shutil
import stat
import threading
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, overload

from ..contracts import StepResult, StepResultRecord, StepStatus, WorkflowResult
from ..core.tenant import (
    DEFAULT_RUNS_DIR,
    DEFAULT_TENANT_ID,
    sanitize_tenant_id,
    tenant_run_dir,
)

logger = logging.getLogger(__name__)

_JSON_SUFFIX = ".json"


@dataclass(frozen=True, slots=True)
class RunSummaryPage:
    """Paginated slice of run summaries with cursor and optional total count."""

    items: list[dict[str, Any]]
    next_cursor: str | None
    total_matched: int | None


def _encode_run_cursor(filename: str) -> str:
    """Encode a run filename sort key into an opaque URL-safe cursor token."""
    return base64.urlsafe_b64encode(filename.encode("utf-8")).decode("ascii")


def _decode_run_cursor(cursor: str) -> str:
    """Decode an opaque cursor token back to a run filename sort key."""
    if not cursor or not cursor.strip():
        raise ValueError("Invalid cursor: empty value")
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii"))
        decoded = raw.decode("utf-8")
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise ValueError("Invalid cursor") from exc
    if not decoded or "/" in decoded or "\\" in decoded:
        raise ValueError("Invalid cursor")
    return decoded


def _normalize_run_status(raw: str | None) -> str:
    """Normalize persisted or queried run statuses for filtering."""
    value = (raw or "").strip().lower()
    if value == "canceled":
        return StepStatus.CANCELLED.value
    return value


def _matches_run_status(meta_status: str | None, filter_status: str) -> bool:
    """Return True when a run's status matches the requested filter status."""
    target = _normalize_run_status(filter_status)
    if not target or target == "all":
        return True
    actual = _normalize_run_status(meta_status)
    if target == StepStatus.RUNNING.value:
        return actual in {StepStatus.RUNNING.value, "in_progress"}
    if target == StepStatus.FAILED.value:
        return actual in {StepStatus.FAILED.value, "error"}
    if target == StepStatus.SUCCESS.value:
        return actual in {StepStatus.SUCCESS.value, "completed"}
    return actual == target


def _coerce_utc_datetime(
    value: datetime | str | None, *, field: str
) -> datetime | None:
    """Coerce an optional ISO-8601 string or datetime into a UTC-aware datetime."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return (
            value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        )
    parsed = _parse_start_time_utc(value.strip())
    if parsed is None:
        raise ValueError(f"Invalid {field} timestamp: {value!r}")
    return parsed.astimezone(UTC)


def _matches_run_query(meta: _RunFileMetadata, query_lower: str) -> bool:
    """Return True when *query_lower* matches workflow_name, run_id, or filename."""
    if meta.workflow_name and query_lower in meta.workflow_name.lower():
        return True
    if meta.run_id and query_lower in meta.run_id.lower():
        return True
    return query_lower in meta.filename.lower()


@dataclass(frozen=True, slots=True)
class _RunFileMetadata:
    """Compact immutable metadata projection cached per resolved run file."""

    mtime_ns: int
    file_size: int
    is_valid_run: bool
    filename: str
    run_id: str | None = None
    workflow_name: str | None = None
    status: str | None = None
    success_rate: float | None = None
    total_duration_ms: float | None = None
    step_count: int | None = None
    failed_step_count: int | None = None
    start_time: str | None = None
    end_time: str | None = None
    evaluation_score: float | None = None
    evaluation_grade: str | None = None
    total_tokens: int = 0
    start_time_utc: datetime | None = None
    is_ephemeral: bool = False
    routing_pack_id: str | None = None
    routing_pack_version: int | None = None

    def to_summary_dict(self) -> dict[str, Any]:
        """Return a ``RunSummaryModel``-compatible dictionary."""
        return {
            "filename": self.filename,
            "run_id": self.run_id,
            "workflow_name": self.workflow_name,
            "status": self.status,
            "success_rate": self.success_rate,
            "total_duration_ms": self.total_duration_ms,
            "step_count": self.step_count,
            "failed_step_count": self.failed_step_count,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "evaluation_score": self.evaluation_score,
            "evaluation_grade": self.evaluation_grade,
        }


# Process-wide, thread-safe metadata cache shared across RunLogger instances.
# Keyed by canonical resolved path string so separate RunLogger.for_tenant()
# instances reuse cached metadata without leaking across tenant directories.
_METADATA_CACHE_LOCK = threading.Lock()
_METADATA_CACHE: dict[str, _RunFileMetadata] = {}
# Resolved directory string -> set of cached resolved file path strings in dir.
_DIR_FILES_INDEX: dict[str, set[str]] = {}
# Resolved directory string -> {run_id -> set of resolved file path strings}.
_RUN_ID_INDEX: dict[str, dict[str, set[str]]] = {}


def clear_metadata_cache() -> None:
    """Clear the process-wide run metadata cache (primarily for tests)."""
    with _METADATA_CACHE_LOCK:
        _METADATA_CACHE.clear()
        _DIR_FILES_INDEX.clear()
        _RUN_ID_INDEX.clear()


def _parse_start_time_utc(raw: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp into a UTC-aware datetime, or None."""
    if raw is None:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def _as_optional_float(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _as_optional_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _as_optional_str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _build_metadata_from_record(
    filename: str,
    record: Any,
    *,
    mtime_ns: int,
    file_size: int,
) -> _RunFileMetadata:
    """Project a parsed JSON object into a compact ``_RunFileMetadata``."""
    if not isinstance(record, dict):
        return _RunFileMetadata(
            mtime_ns=mtime_ns,
            file_size=file_size,
            is_valid_run=False,
            filename=filename,
        )

    run_id = _as_optional_str(record.get("run_id"))
    extra = record.get("extra")
    extra_dict = extra if isinstance(extra, dict) else {}
    routing = extra_dict.get("routing")
    routing_dict = routing if isinstance(routing, dict) else {}
    pack = routing_dict.get("pack")
    pack_dict = pack if isinstance(pack, dict) else {}
    routing_pack_id = _as_optional_str(pack_dict.get("id"))
    routing_pack_version = _as_optional_int(pack_dict.get("version"))

    status = _as_optional_str(record.get("status"))
    workflow_name = _as_optional_str(record.get("workflow_name"))
    if status is None or workflow_name is None:
        return _RunFileMetadata(
            mtime_ns=mtime_ns,
            file_size=file_size,
            is_valid_run=False,
            filename=filename,
            run_id=run_id,
            routing_pack_id=routing_pack_id,
            routing_pack_version=routing_pack_version,
        )

    evaluation = extra_dict.get("evaluation")
    eval_dict = evaluation if isinstance(evaluation, dict) else {}
    record_metadata = record.get("metadata")
    meta_dict = record_metadata if isinstance(record_metadata, dict) else {}
    is_ephemeral = bool(
        extra_dict.get("ephemeral") is True
        or extra_dict.get("execution_kind") == "step_test"
        or meta_dict.get("ephemeral") is True
        or meta_dict.get("execution_kind") == "step_test"
    )

    total_tokens = 0
    raw_steps = record.get("steps")
    if isinstance(raw_steps, list):
        for step in raw_steps:
            if isinstance(step, dict):
                tokens = step.get("tokens_used")
                if isinstance(tokens, int) and not isinstance(tokens, bool):
                    total_tokens += tokens

    start_time = _as_optional_str(record.get("start_time"))
    return _RunFileMetadata(
        mtime_ns=mtime_ns,
        file_size=file_size,
        is_valid_run=True,
        filename=filename,
        run_id=run_id,
        workflow_name=workflow_name,
        status=status,
        success_rate=_as_optional_float(record.get("success_rate")),
        total_duration_ms=_as_optional_float(record.get("total_duration_ms")),
        step_count=_as_optional_int(record.get("step_count")),
        failed_step_count=_as_optional_int(record.get("failed_step_count")),
        start_time=start_time,
        end_time=_as_optional_str(record.get("end_time")),
        evaluation_score=_as_optional_float(eval_dict.get("weighted_score")),
        evaluation_grade=_as_optional_str(eval_dict.get("grade")),
        total_tokens=total_tokens,
        start_time_utc=_parse_start_time_utc(start_time),
        is_ephemeral=is_ephemeral,
        routing_pack_id=routing_pack_id,
        routing_pack_version=routing_pack_version,
    )


def _cache_put_locked(dir_key: str, path_key: str, meta: _RunFileMetadata) -> None:
    """Insert or update a metadata entry and secondary indexes (caller holds lock)."""
    previous = _METADATA_CACHE.get(path_key)
    if previous is not None and previous.run_id and previous.run_id != meta.run_id:
        dir_run_ids = _RUN_ID_INDEX.get(dir_key)
        if dir_run_ids is not None:
            paths = dir_run_ids.get(previous.run_id)
            if paths is not None:
                paths.discard(path_key)
                if not paths:
                    del dir_run_ids[previous.run_id]
            if not dir_run_ids:
                del _RUN_ID_INDEX[dir_key]

    _METADATA_CACHE[path_key] = meta
    _DIR_FILES_INDEX.setdefault(dir_key, set()).add(path_key)
    if meta.run_id:
        _RUN_ID_INDEX.setdefault(dir_key, {}).setdefault(meta.run_id, set()).add(
            path_key
        )


def _cache_evict_locked(dir_key: str, path_key: str) -> None:
    """Remove a metadata entry and secondary indexes (caller holds lock)."""
    previous = _METADATA_CACHE.pop(path_key, None)
    dir_files = _DIR_FILES_INDEX.get(dir_key)
    if dir_files is not None:
        dir_files.discard(path_key)
        if not dir_files:
            del _DIR_FILES_INDEX[dir_key]

    if previous is not None and previous.run_id:
        dir_run_ids = _RUN_ID_INDEX.get(dir_key)
        if dir_run_ids is not None:
            paths = dir_run_ids.get(previous.run_id)
            if paths is not None:
                paths.discard(path_key)
                if not paths:
                    del dir_run_ids[previous.run_id]
            if not dir_run_ids:
                del _RUN_ID_INDEX[dir_key]


def _canonical_path_keys(path: Path) -> tuple[str, str]:
    """Return ``(dir_key, path_key)`` using resolved canonical paths."""
    resolved = path.resolve()
    return str(resolved.parent), str(resolved)


def _filename_matches_workflow(filename: str, safe_workflow_name: str) -> bool:
    """Return True if *filename* matches ``*_{safe_workflow_name}_*.json``."""
    if not filename.endswith(_JSON_SUFFIX):
        return False
    stem = filename[: -len(_JSON_SUFFIX)]
    return f"_{safe_workflow_name}_" in stem


def _sanitize_filename_segment(value: str) -> str:
    """Return a filesystem-safe filename segment."""
    return "".join(
        char if char.isalnum() or char in {"-", "_"} else "_" for char in value
    )


def _copy_access_metadata(src: Path, temp_path: Path, fd: int, mode: int) -> None:
    """Carry the original record's access controls onto its replacement.

    Restores the exact mode bits (``os.open`` is umask-filtered), then makes a
    best-effort copy of extended attributes (which hold POSIX ACLs and security
    labels) and ownership. Ownership needs privilege and is skipped silently
    when not permitted; mode is always restored.
    """
    if hasattr(os, "fchmod"):
        os.fchmod(fd, mode)
    try:
        shutil.copystat(src, temp_path)  # includes xattrs/ACLs on Linux
    except OSError as exc:
        logger.debug("Could not copy run-record metadata for %s: %s", src, exc)
    if hasattr(os, "fchown"):
        try:
            info = src.stat()
            os.fchown(fd, info.st_uid, info.st_gid)
        except OSError as exc:
            logger.debug("Could not preserve run-record ownership: %s", exc)
    if hasattr(os, "fchmod"):
        os.fchmod(fd, mode)  # chown/copystat may clear bits


def _write_json_atomic(path: Path, record: dict[str, Any]) -> None:
    """Write ``record`` to ``path`` via a temp file (no half-written reads)."""
    # Short independent basename: the destination may already be near the
    # filesystem's filename-length limit.
    temp_path = path.with_name(f".{uuid.uuid4().hex[:12]}.tmp")
    # Replacing swaps the inode, so the temp file must be *created* with the
    # record's existing permissions (never wider, even briefly); new records
    # get the umask-filtered default.
    existing_mode: int | None
    try:
        existing_mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        existing_mode = None
    mode = 0o666 if existing_mode is None else existing_mode
    payload = json.dumps(record, indent=2, default=_safe_serialize)
    try:
        fd = os.open(temp_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode)
        if existing_mode is not None:
            _copy_access_metadata(path, temp_path, fd, existing_mode)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def _safe_serialize(obj: Any) -> Any:
    """Make an object JSON-serializable."""
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, StepStatus):
        return obj.value
    # _NullSafe sentinels from expression evaluation should serialize as None
    if type(obj).__name__ == "_NullSafe":
        return None
    if hasattr(obj, "model_dump") and callable(obj.model_dump):
        return obj.model_dump(mode="json")
    if isinstance(obj, Path):
        return str(obj)
    return str(obj)


def _truncate(value: Any, max_len: int = 10_000) -> Any:
    """Truncate very long string values for readable logs.

    Default limit is generous (10k chars) so generated code is fully
    captured.  Only truly enormous blobs get trimmed.
    """
    if isinstance(value, str) and len(value) > max_len:
        return value[:max_len] + f"... ({len(value)} chars)"
    if isinstance(value, dict):
        return {k: _truncate(v, max_len) for k, v in value.items()}
    if isinstance(value, list):
        return [_truncate(v, max_len) for v in value]
    return value


def build_step_record(step: StepResult) -> dict[str, Any]:
    """Build a structured record for a single step.

    The returned dict is validated through :class:`StepResultRecord`
    before being returned. Any mismatch between this function and the
    Pydantic model surfaces via a structured WARNING log; the call returns
    a minimal fallback record (with the original validation error
    preserved under ``metadata.validation_error``) so that one malformed
    step cannot destroy the entire run log on disk.
    """
    from pydantic import ValidationError

    step_name = step.step_name
    status_value = step.status.value
    metadata = step.metadata or {}

    record = {
        "step_name": step_name,
        "status": status_value,
        "agent_role": step.agent_role,
        "tier": step.tier,
        "model_used": step.model_used,
        "duration_ms": step.duration_ms,
        "retry_count": step.retry_count,
        "tokens_used": metadata.get("tokens_used"),
        "input": _truncate(step.input_data),
        "output": _truncate(step.output_data),
        "error": step.error,
        "error_type": step.error_type,
        "start_time": step.start_time.isoformat() if step.start_time else None,
        "end_time": step.end_time.isoformat() if step.end_time else None,
        "metadata": {k: v for k, v in metadata.items() if k != "tokens_used"} or None,
    }

    try:
        dumped: dict[str, Any] = StepResultRecord.model_validate(record).model_dump(
            mode="json"
        )
        return dumped
    except ValidationError as exc:
        # Defensive per-step fallback: log loudly and emit a minimal valid
        # record so build_run_record() can still serialise the rest of the run.
        # The error detail is preserved under metadata.validation_error so it
        # surfaces in the on-disk run log and in the API response.
        logger.warning(
            "StepResultRecord validation failed for step %r (status=%s); "
            "writing fallback record. errors=%s",
            step_name,
            status_value,
            exc.errors(),
        )
        fallback: dict[str, Any] = StepResultRecord(
            step_name=str(step_name),
            status="error",
            input={},
            output={},
            error=f"build_step_record validation failed: {exc}",
            error_type="ValidationError",
            metadata={
                "validation_error": exc.errors(),
                "original_status": status_value,
            },
        ).model_dump(mode="json")
        return fallback


def _extract_evaluation_score(extra: dict[str, Any] | None) -> float | None:
    """Pull a numeric evaluation score from the ``extra`` metadata block."""
    if not isinstance(extra, dict):
        return None
    evaluation = extra.get("evaluation")
    if not isinstance(evaluation, dict):
        return None
    weighted = evaluation.get("weighted_score")
    overall = evaluation.get("overall_score")
    if isinstance(weighted, (int, float)):
        return float(weighted)
    if isinstance(overall, (int, float)):
        return float(overall)
    return None


def _has_meaningful_content(final_out: dict[str, Any]) -> bool:
    """Return True if final_output has at least one non-null leaf value."""
    has_top_level = any(
        v not in (None, "", {}, [])
        for v in final_out.values()
        if not isinstance(v, dict)
    )
    has_nested = any(
        inner_v not in (None, "", {}, [])
        for v in final_out.values()
        if isinstance(v, dict)
        for inner_v in v.values()
    )
    return has_top_level or has_nested


def build_run_record(
    result: WorkflowResult,
    *,
    dataset_meta: dict[str, Any] | None = None,
    workflow_inputs: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a complete run record from a WorkflowResult.

    Args:
        result: The completed workflow result.
        dataset_meta: The _meta dict from the dataset adapter (source, task_id, etc.)
        workflow_inputs: The raw inputs passed to the workflow.
        extra: Any additional metadata to attach.
    """
    evaluation_score = _extract_evaluation_score(extra)

    # When no evaluation ran, fall back to success_rate only if final outputs
    # are non-trivially populated. A hollow completion (all outputs None/empty)
    # with no evaluation should not report 100 — cap at success_rate so the
    # score reflects execution fidelity rather than output quality.
    fallback_score = result.success_rate
    if evaluation_score is None:
        # If every output is null/empty, cap the score at 50 as a hollow-completion
        # signal — steps ran but produced nothing meaningful.
        final_out = result.final_output or {}
        if final_out and not _has_meaningful_content(final_out):
            fallback_score = min(result.success_rate, 50.0)

    record: dict[str, Any] = {
        "run_id": result.workflow_id,
        "workflow_name": result.workflow_name,
        "status": result.overall_status.value,
        "score": (evaluation_score if evaluation_score is not None else fallback_score),
        "success_rate": result.success_rate,
        "total_duration_ms": result.total_duration_ms,
        "total_retries": result.total_retries,
        "step_count": len(result.steps),
        "failed_step_count": len(result.failed_steps),
        "start_time": result.start_time.isoformat(),
        "end_time": result.end_time.isoformat() if result.end_time else None,
        "dataset": dataset_meta,
        "inputs": _truncate(workflow_inputs) if workflow_inputs else None,
        "steps": [build_step_record(s) for s in result.steps],
        "final_output": _truncate(result.final_output),
    }

    if extra:
        record["extra"] = extra

    return record


def _coerce_step_status(raw: Any) -> StepStatus:
    """Map a stored status string back onto :class:`StepStatus`.

    Fallback step records may carry statuses outside the enum (e.g.
    ``"error"``); those coerce to ``FAILED`` so a replayed result stays
    scoreable rather than raising.
    """
    try:
        return StepStatus(str(raw))
    except ValueError:
        return StepStatus.FAILED


def run_record_to_workflow_result(record: dict[str, Any]) -> WorkflowResult:
    """Rebuild a :class:`WorkflowResult` from an on-disk run record.

    Inverse of :func:`build_run_record` for the fields scoring consumes
    (steps with I/O and timing, overall status, final output). Used to
    replay a completed run's captured log through the evaluation judge
    without re-executing the workflow.

    Raises:
        ValueError: If the record is not a run record (no steps list or
            missing identity fields).
    """
    if not isinstance(record, dict):
        raise ValueError("run record must be a mapping")
    raw_steps = record.get("steps")
    if not isinstance(raw_steps, list):
        raise ValueError("run record has no steps list")
    run_id = record.get("run_id")
    workflow_name = record.get("workflow_name")
    if not (isinstance(run_id, str) and run_id):
        raise ValueError("run record has no run_id")
    if not (isinstance(workflow_name, str) and workflow_name):
        raise ValueError("run record has no workflow_name")

    steps = []
    for raw in raw_steps:
        if not isinstance(raw, dict):
            continue
        metadata = dict(raw.get("metadata") or {})
        if raw.get("tokens_used") is not None:
            metadata["tokens_used"] = raw["tokens_used"]
        payload: dict[str, Any] = {
            "step_name": str(raw.get("step_name") or "<unknown>"),
            "status": _coerce_step_status(raw.get("status")),
            "agent_role": raw.get("agent_role"),
            "tier": raw.get("tier"),
            "model_used": raw.get("model_used"),
            "input_data": raw.get("input") or {},
            "output_data": raw.get("output") or {},
            "error": raw.get("error"),
            "error_type": raw.get("error_type"),
            "retry_count": int(raw.get("retry_count") or 0),
            "metadata": metadata,
        }
        if raw.get("start_time"):
            payload["start_time"] = raw["start_time"]
        if raw.get("end_time"):
            payload["end_time"] = raw["end_time"]
        steps.append(StepResult.model_validate(payload))

    result_payload: dict[str, Any] = {
        "workflow_id": run_id,
        "workflow_name": workflow_name,
        "steps": steps,
        "overall_status": _coerce_step_status(record.get("status")),
        "final_output": (
            record.get("final_output")
            if isinstance(record.get("final_output"), dict)
            else {}
        ),
    }
    if record.get("start_time"):
        result_payload["start_time"] = record["start_time"]
    if record.get("end_time"):
        result_payload["end_time"] = record["end_time"]
    result: WorkflowResult = WorkflowResult.model_validate(result_payload)
    return result


class RunLogger:
    """Persists workflow run records as JSON files.

    Usage:
        rl = RunLogger()               # defaults to runs/ dir
        rl.log(result, dataset_meta={...}, workflow_inputs={...})
    """

    def __init__(
        self,
        runs_dir: Path | str | None = None,
        *,
        tenant_id: str | None = None,
    ):
        self._base_runs_dir = Path(runs_dir) if runs_dir else DEFAULT_RUNS_DIR
        self._tenant_id = sanitize_tenant_id(tenant_id) if tenant_id else None
        self._runs_dir = (
            tenant_run_dir(self._tenant_id, base_dir=self._base_runs_dir)
            if self._tenant_id
            else self._base_runs_dir
        )
        self._runs_dir.mkdir(parents=True, exist_ok=True)

    @property
    def runs_dir(self) -> Path:
        return self._runs_dir

    @property
    def base_runs_dir(self) -> Path:
        return self._base_runs_dir

    @property
    def tenant_id(self) -> str | None:
        return self._tenant_id

    def for_tenant(self, tenant_id: str) -> RunLogger:
        """Return a tenant-scoped logger rooted at ``runs/{tenant_id}``."""
        return RunLogger(self._base_runs_dir, tenant_id=tenant_id)

    def _search_dirs(self) -> list[Path]:
        dirs = [self._runs_dir]
        if (
            self._tenant_id == DEFAULT_TENANT_ID
            and self._base_runs_dir != self._runs_dir
        ):
            dirs.append(self._base_runs_dir)
        return dirs

    def log(
        self,
        result: WorkflowResult,
        *,
        dataset_meta: dict[str, Any] | None = None,
        workflow_inputs: dict[str, Any] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> Path:
        """Serialize a workflow result to a JSON file.

        Returns:
            Path to the written JSON file.
        """
        record = build_run_record(
            result,
            dataset_meta=dataset_meta,
            workflow_inputs=workflow_inputs,
            extra=extra,
        )

        ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        workflow_name = _sanitize_filename_segment(result.workflow_name)
        run_id = _sanitize_filename_segment(result.workflow_id)
        status = _sanitize_filename_segment(result.overall_status.value)
        filename = f"{ts}_{workflow_name}_{run_id}_{status}{_JSON_SUFFIX}"
        path = self._runs_dir / filename

        _write_json_atomic(path, record)
        self._cache_written_record(path, record)
        logger.info("Run logged: %s", path)
        return path

    def _cache_written_record(self, path: Path, record: dict[str, Any]) -> None:
        """Populate or refresh the metadata cache right after an atomic write."""
        try:
            st = path.stat()
        except OSError:
            return
        dir_key, path_key = _canonical_path_keys(path)
        meta = _build_metadata_from_record(
            path.name,
            record,
            mtime_ns=st.st_mtime_ns,
            file_size=st.st_size,
        )
        with _METADATA_CACHE_LOCK:
            _cache_put_locked(dir_key, path_key, meta)

    def _parse_file_metadata(
        self,
        path: Path,
        filename: str,
        st: os.stat_result,
    ) -> _RunFileMetadata | None:
        """Read and parse a single run JSON file into compact metadata.

        Full step payloads are discarded immediately after projection. Corrupt
        JSON files are cached as ``is_valid_run=False`` so warm polls do not
        re-parse them until their ``(mtime_ns, file_size)`` changes.
        """
        try:
            record = self.load_run(path)
        except FileNotFoundError:
            return None
        except Exception as exc:
            logger.warning("Failed to load run %s: %s", filename, exc)
            return _RunFileMetadata(
                mtime_ns=st.st_mtime_ns,
                file_size=st.st_size,
                is_valid_run=False,
                filename=filename,
            )
        return _build_metadata_from_record(
            filename,
            record,
            mtime_ns=st.st_mtime_ns,
            file_size=st.st_size,
        )

    def _get_or_load_metadata(
        self,
        path: Path,
        *,
        dir_key: str | None = None,
        path_key: str | None = None,
        stat_result: os.stat_result | None = None,
    ) -> _RunFileMetadata | None:
        """Return cached metadata if ``(mtime_ns, file_size)`` matches, else parse."""
        if dir_key is None or path_key is None:
            dir_key, path_key = _canonical_path_keys(path)

        if stat_result is None:
            try:
                stat_result = path.stat()
            except FileNotFoundError:
                with _METADATA_CACHE_LOCK:
                    _cache_evict_locked(dir_key, path_key)
                return None
            except OSError:
                return None

        with _METADATA_CACHE_LOCK:
            cached = _METADATA_CACHE.get(path_key)
        if (
            cached is not None
            and cached.mtime_ns == stat_result.st_mtime_ns
            and cached.file_size == stat_result.st_size
        ):
            return cached

        meta = self._parse_file_metadata(path, path.name, stat_result)
        if meta is None:
            with _METADATA_CACHE_LOCK:
                _cache_evict_locked(dir_key, path_key)
            return None

        with _METADATA_CACHE_LOCK:
            _cache_put_locked(dir_key, path_key, meta)
        return meta

    def _scan_dir_json_entries(
        self,
        directory: Path,
        *,
        safe_workflow_name: str | None = None,
    ) -> tuple[str, list[tuple[Path, str, os.DirEntry[str]]]]:
        """Scan *directory* via ``os.scandir()``, evicting deleted cache entries.

        Returns ``(dir_key, entries)`` where *entries* holds matching
        ``(path, path_key, dir_entry)`` tuples without stat'ing or parsing files.
        """
        try:
            dir_key = str(directory.resolve())
        except OSError:
            return str(directory), []

        with _METADATA_CACHE_LOCK:
            previous_keys = set(_DIR_FILES_INDEX.get(dir_key, ()))

        seen_all_json: set[str] = set()
        matched: list[tuple[Path, str, os.DirEntry[str]]] = []
        prefix = f"{dir_key}{os.sep}"
        try:
            with os.scandir(directory) as it:
                for entry in it:
                    name = entry.name
                    if not name.endswith(_JSON_SUFFIX):
                        continue
                    try:
                        if not entry.is_file():
                            continue
                    except OSError:
                        continue
                    path_key = (
                        str(Path(entry.path).resolve())
                        if entry.is_symlink()
                        else f"{prefix}{name}"
                    )
                    seen_all_json.add(path_key)
                    if (
                        safe_workflow_name is not None
                        and not _filename_matches_workflow(name, safe_workflow_name)
                    ):
                        continue
                    matched.append((Path(entry.path), path_key, entry))
        except OSError:
            return dir_key, []

        stale = previous_keys - seen_all_json
        if stale:
            with _METADATA_CACHE_LOCK:
                for stale_key in stale:
                    _cache_evict_locked(dir_key, stale_key)

        return dir_key, matched

    def list_runs(self, workflow_name: str | None = None) -> list[Path]:
        """List all logged run files, optionally filtered by workflow name."""
        safe_name = _sanitize_filename_segment(workflow_name) if workflow_name else ""
        pattern = f"*_{safe_name}_*.json" if workflow_name else "*.json"
        paths: list[Path] = []
        for directory in self._search_dirs():
            paths.extend(directory.glob(pattern))
        matched = sorted(set(paths))
        if workflow_name and safe_name != workflow_name:
            # Sanitizing is lossy ("a/b" and "a_b" collide), so confirm the
            # recorded name rather than trusting the filename segment.
            matched = [p for p in matched if self._recorded_name(p) == workflow_name]
        return matched

    def recent_pack_run_ids(
        self,
        pack_id: str,
        version: int,
        *,
        scan_limit: int = 50,
        limit: int = 10,
    ) -> list[str]:
        """Return up to *limit* recent run IDs that used ``(pack_id, version)``.

        Scans at most the *scan_limit* most recent run files (ordered identically
        to ``list_runs()``) via the process-wide metadata cache so warm lookups
        avoid re-parsing unchanged run JSON files.  Matching run IDs are returned
        in ascending order (oldest to newest), falling back to ``path.stem`` when
        ``run_id`` is missing.
        """
        if scan_limit <= 0 or limit <= 0:
            return []

        candidates: list[tuple[Path, str, str, os.DirEntry[str]]] = []
        seen_keys: set[str] = set()
        for directory in self._search_dirs():
            dir_key, entries = self._scan_dir_json_entries(directory)
            for path, path_key, entry in entries:
                if path_key in seen_keys:
                    continue
                seen_keys.add(path_key)
                candidates.append((path, dir_key, path_key, entry))

        candidates.sort(key=lambda item: item[0])
        recent_candidates = candidates[-scan_limit:]

        run_ids: list[str] = []
        for path, dir_key, path_key, entry in recent_candidates:
            try:
                st = entry.stat()
            except FileNotFoundError:
                with _METADATA_CACHE_LOCK:
                    _cache_evict_locked(dir_key, path_key)
                continue
            except OSError:
                continue
            meta = self._get_or_load_metadata(
                path,
                dir_key=dir_key,
                path_key=path_key,
                stat_result=st,
            )
            if meta is None:
                continue
            if meta.routing_pack_id == pack_id and meta.routing_pack_version == version:
                run_ids.append(meta.run_id or path.stem)
        return run_ids[-limit:]

    @overload
    def list_run_summaries(
        self,
        workflow_name: str | None = None,
        limit: int = 50,
        *,
        cursor: str | None = None,
        status: str | None = None,
        query: str | None = None,
        since: datetime | str | None = None,
        until: datetime | str | None = None,
        return_page: Literal[False] = False,
        include_total: bool = True,
    ) -> list[dict[str, Any]]: ...

    @overload
    def list_run_summaries(
        self,
        workflow_name: str | None = None,
        limit: int = 50,
        *,
        cursor: str | None = None,
        status: str | None = None,
        query: str | None = None,
        since: datetime | str | None = None,
        until: datetime | str | None = None,
        return_page: Literal[True],
        include_total: bool = True,
    ) -> RunSummaryPage: ...

    def list_run_summaries(
        self,
        workflow_name: str | None = None,
        limit: int = 50,
        *,
        cursor: str | None = None,
        status: str | None = None,
        query: str | None = None,
        since: datetime | str | None = None,
        until: datetime | str | None = None,
        return_page: bool = False,
        include_total: bool = True,
    ) -> list[dict[str, Any]] | RunSummaryPage:
        """List recent valid run summaries backed by the process-wide metadata cache.

        Supports keyset cursor pagination (``cursor``) and server-side filtering
        by ``workflow_name``, ``status`` (normalizing ``"canceled"`` to
        ``"cancelled"``), substring ``query``, and UTC ``since``/``until`` bounds.
        When ``return_page=True``, returns a :class:`RunSummaryPage` containing
        ``items``, ``next_cursor``, and ``total_matched`` (which is ``None`` when
        ``include_total=False``).
        """
        cursor_filename = _decode_run_cursor(cursor) if cursor is not None else None
        since_utc = _coerce_utc_datetime(since, field="since")
        until_utc = _coerce_utc_datetime(until, field="until")
        status_filter = (
            status.strip() if isinstance(status, str) and status.strip() else None
        )
        if status_filter and status_filter.lower() == "all":
            status_filter = None
        query_lower = (
            query.strip().lower() if isinstance(query, str) and query.strip() else None
        )

        if limit <= 0:
            if return_page:
                return RunSummaryPage(
                    items=[],
                    next_cursor=None,
                    total_matched=0 if include_total else None,
                )
            return []

        safe_name = _sanitize_filename_segment(workflow_name) if workflow_name else None
        needs_name_confirm = bool(workflow_name and safe_name != workflow_name)

        candidates: list[tuple[Path, str, str, os.DirEntry[str]]] = []
        seen_keys: set[str] = set()
        cached_by_dir: dict[str, dict[str, _RunFileMetadata]] = {}
        for directory in self._search_dirs():
            dir_key, entries = self._scan_dir_json_entries(
                directory, safe_workflow_name=safe_name
            )
            if dir_key not in cached_by_dir:
                with _METADATA_CACHE_LOCK:
                    dir_paths = _DIR_FILES_INDEX.get(dir_key)
                    cached_by_dir[dir_key] = (
                        {
                            p: _METADATA_CACHE[p]
                            for p in dir_paths
                            if p in _METADATA_CACHE
                        }
                        if dir_paths
                        else {}
                    )
            for path, path_key, entry in entries:
                if path_key in seen_keys:
                    continue
                seen_keys.add(path_key)
                candidates.append((path, dir_key, path_key, entry))

        candidates.sort(key=lambda item: (item[0].name, str(item[0])), reverse=True)

        results: list[dict[str, Any]] = []
        total_matched = 0
        has_more = False
        need_total = return_page and include_total
        pending_updates: list[tuple[str, str, _RunFileMetadata]] = []
        pending_evictions: list[tuple[str, str]] = []

        try:
            for path, dir_key, path_key, entry in candidates:
                # When exact total_matched is not needed, candidates at or above
                # the cursor filename can be skipped before stat/parse because
                # candidates are sorted descending by (path.name, str(path)).
                if (
                    not need_total
                    and cursor_filename is not None
                    and path.name >= cursor_filename
                ):
                    continue

                try:
                    st = entry.stat()
                except FileNotFoundError:
                    pending_evictions.append((dir_key, path_key))
                    continue
                except OSError:
                    continue

                cached_for_dir = cached_by_dir[dir_key]
                cached = cached_for_dir.get(path_key)
                if (
                    cached is not None
                    and cached.mtime_ns == st.st_mtime_ns
                    and cached.file_size == st.st_size
                ):
                    meta: _RunFileMetadata | None = cached
                else:
                    parsed = self._parse_file_metadata(path, path.name, st)
                    if parsed is None:
                        pending_evictions.append((dir_key, path_key))
                        continue
                    meta = parsed
                    pending_updates.append((dir_key, path_key, meta))
                    cached_for_dir[path_key] = meta

                if meta is None or not meta.is_valid_run or meta.is_ephemeral:
                    continue
                if needs_name_confirm and meta.workflow_name != workflow_name:
                    continue
                if status_filter is not None and not _matches_run_status(
                    meta.status, status_filter
                ):
                    continue
                if query_lower is not None and not _matches_run_query(
                    meta, query_lower
                ):
                    continue
                if since_utc is not None:
                    if meta.start_time_utc is None or meta.start_time_utc < since_utc:
                        continue
                if until_utc is not None:
                    if meta.start_time_utc is None or meta.start_time_utc > until_utc:
                        continue

                if need_total:
                    total_matched += 1

                if cursor_filename is not None and meta.filename >= cursor_filename:
                    continue

                if len(results) < limit:
                    results.append(meta.to_summary_dict())
                    if not return_page and len(results) >= limit:
                        break
                else:
                    has_more = True
                    if not need_total:
                        break
        finally:
            if pending_updates or pending_evictions:
                with _METADATA_CACHE_LOCK:
                    for u_dir_key, u_path_key, u_meta in pending_updates:
                        _cache_put_locked(u_dir_key, u_path_key, u_meta)
                    for e_dir_key, e_path_key in pending_evictions:
                        _cache_evict_locked(e_dir_key, e_path_key)

        if return_page:
            next_cursor = (
                _encode_run_cursor(results[-1]["filename"])
                if has_more and results
                else None
            )
            return RunSummaryPage(
                items=results,
                next_cursor=next_cursor,
                total_matched=total_matched if include_total else None,
            )
        return results

    def _recorded_name(self, path: Path) -> str | None:
        """Return the ``workflow_name`` stored in a run record, if readable."""
        meta = self._get_or_load_metadata(path)
        if meta is None or not meta.is_valid_run:
            return None
        return meta.workflow_name

    def load_run(self, path: Path) -> dict[str, Any]:
        """Load a run record from disk."""
        record: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return record

    def delete_run(self, path: Path) -> bool:
        """Delete a persisted run JSON file and evict it from the metadata cache.

        Returns ``True`` when the file existed and was removed, or ``False`` if
        it was already absent. Raises ``ValueError`` if *path* resolves outside
        ``base_runs_dir``.
        """
        resolved = path.resolve()
        base = self.base_runs_dir.resolve()
        if not resolved.is_relative_to(base):
            raise ValueError(f"Run path is outside base runs directory: {path}")

        dir_key, path_key = _canonical_path_keys(resolved)
        deleted = False
        try:
            resolved.unlink()
            deleted = True
        except FileNotFoundError:
            deleted = False
        finally:
            with _METADATA_CACHE_LOCK:
                _cache_evict_locked(dir_key, path_key)
        return deleted

    def annotate_run(self, path: Path, *, evaluation: dict[str, Any]) -> dict[str, Any]:
        """Attach (or replace) evaluation results on an existing run record.

        Rewrites the record in place on disk with ``extra.evaluation`` set,
        ``extra.evaluation_requested`` forced true, and the top-level
        ``score`` refreshed from the evaluation — the same shape
        ``_run_and_evaluate`` produces for runs scored at execution time, so
        the list/detail endpoints pick the rescore up unchanged.

        Returns the updated record.
        """
        record = self.load_run(path)
        stored = record.get("extra")
        extra = stored if isinstance(stored, dict) else {}
        merged = {
            **extra,
            "evaluation_requested": True,
            "evaluation": evaluation,
        }
        # A successful (re)score supersedes any persisted policy failure.
        merged.pop("evaluation_error", None)
        record["extra"] = merged
        score = _extract_evaluation_score(record["extra"])
        if score is not None:
            record["score"] = score
        _write_json_atomic(path, record)
        self._cache_written_record(path, record)
        logger.info("Run evaluation annotated: %s", path)
        return record

    def resolve_run_path(self, identifier: str) -> Path | None:
        """Resolve a run by exact filename or logical run id.

        Accepts either the on-disk JSON filename (for example
        ``20260502T181725Z_code_review_failed.json``) or a logical run id with
        or without the ``.json`` suffix (for example ``code_review-abc123`` or
        ``code_review-abc123.json``).
        """
        requested_name = Path(identifier).name
        if requested_name != identifier:
            return None

        direct = self._resolve_by_filename(requested_name)
        if direct is not None:
            return direct

        return self._resolve_by_run_id(requested_name, identifier)

    def resolve_run_paths_batch(
        self,
        identifiers: Sequence[str],
    ) -> dict[str, tuple[Path, _RunFileMetadata | None] | None]:
        """Resolve multiple run identifiers in a single batched pass.

        Returns a mapping from each requested identifier to
        ``(resolved_path, cached_metadata)`` when found, or ``None`` when
        unresolved or invalid.

        Resolution order:
        1. Exact (or ``.json``-suffixed) filenames across ``_search_dirs()``.
        2. Process-wide ``_RUN_ID_INDEX`` fast path under a single cache lock.
        3. At most one ``_scan_dir_json_entries`` pass per search directory for
           any remaining unresolved identifiers.
        """
        if not identifiers:
            return {}

        results: dict[str, tuple[Path, _RunFileMetadata | None] | None] = {}
        pending: list[str] = []
        for identifier in identifiers:
            if identifier in results:
                continue
            requested_name = Path(identifier).name
            if (
                not requested_name
                or requested_name in {".", ".."}
                or requested_name != identifier
            ):
                results[identifier] = None
                continue
            pending.append(identifier)

        if not pending:
            return results

        search_dirs = self._search_dirs()
        resolved_search_dirs: list[tuple[Path, str]] = []
        for directory in search_dirs:
            try:
                resolved_search_dirs.append((directory, str(directory.resolve())))
            except OSError:
                continue

        unresolved_after_filename: list[str] = []
        direct_hits: list[tuple[str, Path, str, str, os.stat_result]] = []

        # 1. Exact filename fast path (single lstat per candidate).
        for identifier in pending:
            candidate_names = [identifier]
            if not identifier.endswith(_JSON_SUFFIX):
                candidate_names.append(f"{identifier}{_JSON_SUFFIX}")

            hit: tuple[Path, str, str, os.stat_result] | None = None
            for candidate_name in candidate_names:
                for directory, dir_key in resolved_search_dirs:
                    candidate_path = directory / candidate_name
                    try:
                        lst = os.lstat(candidate_path)
                    except OSError:
                        continue
                    if stat.S_ISLNK(lst.st_mode):
                        try:
                            resolved_p = candidate_path.resolve()
                            st = resolved_p.stat()
                        except OSError:
                            continue
                        if not stat.S_ISREG(st.st_mode):
                            continue
                        hit = (
                            candidate_path,
                            str(resolved_p.parent),
                            str(resolved_p),
                            st,
                        )
                        break
                    if stat.S_ISREG(lst.st_mode):
                        hit = (
                            candidate_path,
                            dir_key,
                            f"{dir_key}{os.sep}{candidate_name}",
                            lst,
                        )
                        break
                if hit is not None:
                    break

            if hit is not None:
                direct_hits.append((identifier, *hit))
            else:
                unresolved_after_filename.append(identifier)

        if direct_hits:
            with _METADATA_CACHE_LOCK:
                cached_direct = {
                    path_key: _METADATA_CACHE.get(path_key)
                    for _, _, _, path_key, _ in direct_hits
                }
            for identifier, candidate_path, dir_key, path_key, st in direct_hits:
                cached = cached_direct.get(path_key)
                if (
                    cached is not None
                    and cached.mtime_ns == st.st_mtime_ns
                    and cached.file_size == st.st_size
                ):
                    results[identifier] = (candidate_path, cached)
                    continue
                meta = self._get_or_load_metadata(
                    candidate_path,
                    dir_key=dir_key,
                    path_key=path_key,
                    stat_result=st,
                )
                if meta is not None:
                    results[identifier] = (candidate_path, meta)
                else:
                    unresolved_after_filename.append(identifier)

        if not unresolved_after_filename:
            return results

        # 2. Cached _RUN_ID_INDEX fast path under a single lock acquisition.
        candidates_by_ident: dict[str, set[str]] = {}
        for identifier in unresolved_after_filename:
            cands = {identifier}
            if identifier.endswith(_JSON_SUFFIX):
                cands.add(identifier[: -len(_JSON_SUFFIX)])
            candidates_by_ident[identifier] = cands

        cached_by_ident: dict[str, list[tuple[Path, str, str]]] = {}
        with _METADATA_CACHE_LOCK:
            for _directory, dir_key in resolved_search_dirs:
                dir_index = _RUN_ID_INDEX.get(dir_key)
                if not dir_index:
                    continue
                for identifier in unresolved_after_filename:
                    for cand in candidates_by_ident[identifier]:
                        path_keys = dir_index.get(cand)
                        if path_keys:
                            bucket = cached_by_ident.setdefault(identifier, [])
                            for path_key in path_keys:
                                bucket.append((Path(path_key), dir_key, path_key))

        checked_keys: set[str] = set()
        meta_by_path_key: dict[str, _RunFileMetadata | None] = {}
        remaining: list[str] = []

        for identifier in unresolved_after_filename:
            cached_candidates = cached_by_ident.get(identifier)
            if not cached_candidates:
                remaining.append(identifier)
                continue
            cached_candidates.sort(key=lambda item: item[0], reverse=True)
            run_id_candidates = candidates_by_ident[identifier]
            seen_for_ident: set[str] = set()
            matched: tuple[Path, _RunFileMetadata] | None = None
            for path, dir_key, path_key in cached_candidates:
                if path_key in seen_for_ident:
                    continue
                seen_for_ident.add(path_key)
                if path_key in meta_by_path_key:
                    meta = meta_by_path_key[path_key]
                else:
                    checked_keys.add(path_key)
                    meta = self._get_or_load_metadata(
                        path, dir_key=dir_key, path_key=path_key
                    )
                    meta_by_path_key[path_key] = meta
                if meta is not None and meta.run_id in run_id_candidates:
                    matched = (path, meta)
                    break
            if matched is not None:
                results[identifier] = matched
            else:
                remaining.append(identifier)

        if not remaining:
            return results

        # 3. Single directory scan pass per search directory for all remaining IDs.
        wanted_by_run_id: dict[str, list[str]] = {}
        for identifier in remaining:
            results[identifier] = None
            for cand in candidates_by_ident[identifier]:
                wanted_by_run_id.setdefault(cand, []).append(identifier)

        still_wanted = set(remaining)
        scan_entries: list[tuple[Path, str, str, os.DirEntry[str]]] = []
        for directory in search_dirs:
            dir_key, entries = self._scan_dir_json_entries(directory)
            for path, path_key, entry in entries:
                if path_key in checked_keys:
                    continue
                scan_entries.append((path, dir_key, path_key, entry))

        scan_entries.sort(key=lambda item: item[0], reverse=True)
        for path, dir_key, path_key, entry in scan_entries:
            if not still_wanted:
                break
            if path_key in checked_keys:
                continue
            checked_keys.add(path_key)
            try:
                st = entry.stat()
            except OSError:
                continue
            meta = self._get_or_load_metadata(
                path,
                dir_key=dir_key,
                path_key=path_key,
                stat_result=st,
            )
            if meta is not None and meta.run_id and meta.run_id in wanted_by_run_id:
                for identifier in wanted_by_run_id[meta.run_id]:
                    if identifier in still_wanted:
                        results[identifier] = (path, meta)
                        still_wanted.remove(identifier)

        return results

    def _resolve_by_filename(self, requested_name: str) -> Path | None:
        """Find a run file by exact (or .json-suffixed) filename in search dirs."""
        candidate_names = [requested_name]
        if not requested_name.endswith(_JSON_SUFFIX):
            candidate_names.append(f"{requested_name}{_JSON_SUFFIX}")

        for candidate_name in candidate_names:
            for directory in self._search_dirs():
                candidate_path = directory / candidate_name
                if candidate_path.exists() and candidate_path.is_file():
                    return candidate_path
        return None

    def _resolve_by_run_id(self, requested_name: str, identifier: str) -> Path | None:
        """Find a run file whose stored ``run_id`` matches the identifier.

        Resolution order:
        1. Process-wide ``run_id`` cache index scoped to ``_search_dirs()``.
        2. Targeted filename glob ``*_{sanitized_run_id}_*.json`` across
           ``_search_dirs()`` with stored ``run_id`` verification.
        3. Metadata-cache directory scan fallback for legacy filenames that
           omit ``run_id``.
        """
        run_id_candidates = {requested_name}
        if requested_name.endswith(_JSON_SUFFIX):
            run_id_candidates.add(requested_name[: -len(_JSON_SUFFIX)])

        search_dirs = self._search_dirs()
        checked_keys: set[str] = set()

        # 1. Cached run_id index fast path.
        cached_candidates: list[tuple[Path, str, str]] = []
        with _METADATA_CACHE_LOCK:
            for directory in search_dirs:
                try:
                    dir_key = str(directory.resolve())
                except OSError:
                    continue
                dir_index = _RUN_ID_INDEX.get(dir_key)
                if not dir_index:
                    continue
                for cand in run_id_candidates:
                    for path_key in dir_index.get(cand, ()):
                        cached_candidates.append((Path(path_key), dir_key, path_key))

        cached_candidates.sort(key=lambda item: item[0], reverse=True)
        for path, dir_key, path_key in cached_candidates:
            if path_key in checked_keys:
                continue
            checked_keys.add(path_key)
            meta = self._get_or_load_metadata(path, dir_key=dir_key, path_key=path_key)
            if meta is not None and meta.run_id in run_id_candidates:
                return path

        # 2. Targeted filename glob fast path for new-format filenames.
        glob_paths: set[Path] = set()
        sanitized_candidates = {
            sanitized
            for cand in run_id_candidates
            if (sanitized := _sanitize_filename_segment(cand))
        }
        for directory in search_dirs:
            for sanitized in sanitized_candidates:
                glob_paths.update(directory.glob(f"*_{sanitized}_*.json"))

        for path in sorted(glob_paths, reverse=True):
            dir_key, path_key = _canonical_path_keys(path)
            if path_key in checked_keys:
                continue
            checked_keys.add(path_key)
            meta = self._get_or_load_metadata(path, dir_key=dir_key, path_key=path_key)
            if meta is not None and meta.run_id in run_id_candidates:
                return path

        # 3. Fallback metadata-cache scan for legacy filenames omitting run_id.
        fallback_entries: list[tuple[Path, str, str, os.DirEntry[str]]] = []
        for directory in search_dirs:
            dir_key, entries = self._scan_dir_json_entries(directory)
            for path, path_key, entry in entries:
                if path_key in checked_keys:
                    continue
                fallback_entries.append((path, dir_key, path_key, entry))

        fallback_entries.sort(key=lambda item: item[0], reverse=True)
        for path, dir_key, path_key, entry in fallback_entries:
            if path_key in checked_keys:
                continue
            checked_keys.add(path_key)
            try:
                st = entry.stat()
            except OSError:
                continue
            meta = self._get_or_load_metadata(
                path,
                dir_key=dir_key,
                path_key=path_key,
                stat_result=st,
            )
            if meta is not None and meta.run_id in run_id_candidates:
                return path

        return None

    def summary(
        self,
        workflow_name: str | None = None,
        *,
        query: str | None = None,
        since: datetime | str | None = None,
        until: datetime | str | None = None,
    ) -> dict[str, Any]:
        """Quick summary of all logged runs computed in a single streaming pass."""
        since_utc = _coerce_utc_datetime(since, field="since")
        until_utc = _coerce_utc_datetime(until, field="until")
        query_lower = (
            query.strip().lower() if isinstance(query, str) and query.strip() else None
        )
        safe_name = _sanitize_filename_segment(workflow_name) if workflow_name else None
        needs_name_confirm = bool(workflow_name and safe_name != workflow_name)

        total_runs = 0
        success_count = 0
        failed_count = 0
        running_count = 0
        cancelled_count = 0
        duration_sum = 0.0
        duration_count = 0
        workflows: set[str] = set()
        tokens_30d = 0
        cutoff = datetime.now(UTC) - timedelta(days=30)

        seen_global: set[str] = set()
        for directory in self._search_dirs():
            try:
                dir_key = str(directory.resolve())
            except OSError:
                continue

            with _METADATA_CACHE_LOCK:
                dir_paths = _DIR_FILES_INDEX.get(dir_key)
                cached_for_dir = (
                    {p: _METADATA_CACHE[p] for p in dir_paths if p in _METADATA_CACHE}
                    if dir_paths
                    else {}
                )

            seen_all_json: set[str] = set()
            updates: dict[str, _RunFileMetadata] = {}
            prefix = f"{dir_key}{os.sep}"

            try:
                with os.scandir(directory) as it:
                    for entry in it:
                        name = entry.name
                        if not name.endswith(_JSON_SUFFIX):
                            continue
                        try:
                            if not entry.is_file():
                                continue
                        except OSError:
                            continue
                        path_key = (
                            str(Path(entry.path).resolve())
                            if entry.is_symlink()
                            else f"{prefix}{name}"
                        )
                        seen_all_json.add(path_key)
                        if path_key in seen_global:
                            continue
                        seen_global.add(path_key)

                        if safe_name is not None and not _filename_matches_workflow(
                            name, safe_name
                        ):
                            continue

                        try:
                            st = entry.stat()
                        except OSError:
                            continue

                        cached = cached_for_dir.get(path_key)
                        if (
                            cached is not None
                            and cached.mtime_ns == st.st_mtime_ns
                            and cached.file_size == st.st_size
                        ):
                            meta = cached
                        else:
                            parsed = self._parse_file_metadata(
                                Path(entry.path), name, st
                            )
                            if parsed is None:
                                continue
                            meta = parsed
                            updates[path_key] = meta

                        if not meta.is_valid_run or meta.is_ephemeral:
                            continue
                        if needs_name_confirm and meta.workflow_name != workflow_name:
                            continue
                        if query_lower is not None and not _matches_run_query(
                            meta, query_lower
                        ):
                            continue
                        if since_utc is not None:
                            if (
                                meta.start_time_utc is None
                                or meta.start_time_utc < since_utc
                            ):
                                continue
                        if until_utc is not None:
                            if (
                                meta.start_time_utc is None
                                or meta.start_time_utc > until_utc
                            ):
                                continue

                        total_runs += 1
                        if _matches_run_status(meta.status, StepStatus.SUCCESS.value):
                            success_count += 1
                        elif _matches_run_status(meta.status, StepStatus.FAILED.value):
                            failed_count += 1
                        elif _matches_run_status(meta.status, StepStatus.RUNNING.value):
                            running_count += 1
                        elif _matches_run_status(
                            meta.status, StepStatus.CANCELLED.value
                        ):
                            cancelled_count += 1
                        if meta.total_duration_ms is not None:
                            duration_sum += meta.total_duration_ms
                            duration_count += 1
                        if meta.workflow_name is not None:
                            workflows.add(meta.workflow_name)
                        if (
                            meta.start_time_utc is not None
                            and meta.start_time_utc >= cutoff
                        ):
                            tokens_30d += meta.total_tokens
            except OSError:
                continue

            stale = set(cached_for_dir.keys()) - seen_all_json
            if updates or stale:
                with _METADATA_CACHE_LOCK:
                    for key, meta in updates.items():
                        _cache_put_locked(dir_key, key, meta)
                    for stale_key in stale:
                        _cache_evict_locked(dir_key, stale_key)

        if total_runs == 0:
            return {"total_runs": 0}

        return {
            "total_runs": total_runs,
            "success": success_count,
            "failed": failed_count,
            "running": running_count,
            "cancelled": cancelled_count,
            "avg_duration_ms": (
                duration_sum / duration_count if duration_count else None
            ),
            "workflows": sorted(workflows),
            "tokens_30d": tokens_30d,
        }
