"""Run history routes for the Agentic Workflows V2 server.

Provides:

* ``GET /api/runs`` -- list past runs with summary metadata.
* ``GET /api/runs/summary`` -- aggregate statistics across runs.
* ``GET /api/runs/{filename}`` -- full run detail with step data.
* ``GET /api/runs/{run_id}/stream`` -- SSE event stream for a running workflow.
* ``POST /api/runs/{run_id}/cancel`` -- cooperatively cancel an active run.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import os
import re
import uuid
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from ...contracts import StepStatus
from ...core.tenant import TenantContext, get_tenant_context
from ...governance.approval import ApprovalDecision, get_approval_provider
from ...models.model_utils import resolve_model_override
from ...ui_settings import ModelPack
from ...utils.path_safety import is_within_base

# LangChain imports — optional at the package level.
try:
    from ...langchain import load_workflow_config

    _LANGCHAIN_AVAILABLE = True
except ImportError:
    _LANGCHAIN_AVAILABLE = False
from ...workflows.run_logger import (
    RunLogger,
    RunSummaryPage,
    run_record_to_workflow_result,
)
from .. import websocket
from ..approval_queue import ApprovalQueue
from ..file_validation import reject_files_outside_base
from ..io_pool import run_blocking_io
from ..models import (
    ApprovalDecisionRequest,
    ApprovalDecisionResponse,
    ApprovalListResponse,
    BulkCancelRunsRequest,
    BulkDeleteRunsRequest,
    BulkRunActionResponse,
    BulkRunItemResult,
    CheckpointStepInfo,
    PendingApprovalItem,
    ResumePlanRoute,
    ResumePlanStep,
    RunCancelResponse,
    RunCheckpointsResponse,
    RunDeleteResponse,
    RunEvaluationDetail,
    RunEvaluationDetailResponse,
    RunForkRequest,
    RunForkResponse,
    RunReEvaluationRequest,
    RunResumePlanResponse,
    RunResumeRequest,
    RunResumeResponse,
    RunsSummaryResponse,
    RunSummaryModel,
)
from ..models_settings import (
    EvalCandidateSummary,
    EvalComparisonRequest,
    EvalComparisonResponse,
    build_criteria_deltas,
)
from ..run_registry import run_registry

logger = logging.getLogger(__name__)
router = APIRouter(tags=["workflows"])
run_logger = RunLogger()
_MAX_RUNS_LIMIT = 500
_MAX_EXPORT_ROWS = 5_000
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_RUN_LIST_CSV_COLUMNS = (
    "run_id",
    "filename",
    "workflow_name",
    "status",
    "success_rate",
    "total_duration_ms",
    "step_count",
    "failed_step_count",
    "start_time",
    "end_time",
    "evaluation_score",
    "evaluation_grade",
)
_RUN_STEP_CSV_COLUMNS = (
    "run_id",
    "workflow_name",
    "step_name",
    "status",
    "duration_ms",
    "tokens_used",
    "model_used",
    "tier",
    "error",
)


def _escape_csv_cell(value: Any) -> str:
    """Format a CSV cell value and neutralize spreadsheet formula prefixes."""
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    text = str(value)
    if text.startswith(_CSV_FORMULA_PREFIXES):
        return f"'{text}"
    return text


def _sanitize_download_stem(raw: str) -> str:
    """Sanitize a filename stem for safe inclusion in Content-Disposition."""
    stem = Path(raw).stem
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._-")
    return cleaned or "run"


def _render_runs_csv(items: list[dict[str, Any]]) -> str:
    """Serialize run summaries into a formula-safe CSV document."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(_RUN_LIST_CSV_COLUMNS)
    for item in items:
        writer.writerow(
            [_escape_csv_cell(item.get(col)) for col in _RUN_LIST_CSV_COLUMNS]
        )
    return buf.getvalue()


def _render_run_steps_csv(run_data: dict[str, Any]) -> str:
    """Serialize a single run's steps into a formula-safe CSV table."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(_RUN_STEP_CSV_COLUMNS)
    run_id = run_data.get("run_id")
    workflow_name = run_data.get("workflow_name")
    raw_steps = run_data.get("steps")
    steps = raw_steps if isinstance(raw_steps, list) else []
    for step in steps:
        if not isinstance(step, dict):
            continue
        writer.writerow(
            [
                _escape_csv_cell(run_id),
                _escape_csv_cell(workflow_name),
                _escape_csv_cell(step.get("step_name")),
                _escape_csv_cell(step.get("status")),
                _escape_csv_cell(step.get("duration_ms")),
                _escape_csv_cell(step.get("tokens_used")),
                _escape_csv_cell(step.get("model_used")),
                _escape_csv_cell(step.get("tier")),
                _escape_csv_cell(step.get("error")),
            ]
        )
    return buf.getvalue()


async def _query_run_summaries_page(
    tenant: TenantContext,
    *,
    workflow: str | None = None,
    limit: int = 50,
    cursor: str | None = None,
    status: str | None = None,
    query: str | None = None,
    since: str | None = None,
    until: str | None = None,
    include_total: bool = True,
) -> RunSummaryPage:
    """Execute a paginated/filtered run summary query on the blocking I/O pool."""
    tenant_logger = _tenant_run_logger(tenant)
    try:
        return await run_blocking_io(
            tenant_logger.list_run_summaries,
            workflow_name=workflow,
            limit=limit,
            cursor=cursor,
            status=status,
            query=query,
            since=since,
            until=until,
            return_page=True,
            include_total=include_total,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _tenant_run_logger(tenant: TenantContext) -> RunLogger:
    return run_logger.for_tenant(tenant.tenant_id)


def _resolve_run_or_404(identifier: str, tenant: TenantContext) -> Path:
    """Resolve a run filename or run id to an on-disk JSON path."""
    tenant_logger = _tenant_run_logger(tenant)
    resolved = tenant_logger.resolve_run_path(identifier)
    if resolved is None or not is_within_base(
        resolved.resolve(), tenant_logger.base_runs_dir
    ):
        raise HTTPException(status_code=404, detail=f"Run not found: {identifier}")
    return resolved


async def _resolve_and_load_run(
    identifier: str, tenant: TenantContext
) -> tuple[Path, dict[str, Any]]:
    """Resolve and load a persisted run record on the dedicated I/O pool."""

    def _sync_resolve_and_load() -> tuple[Path, dict[str, Any]]:
        path = _resolve_run_or_404(identifier, tenant)
        run_data = _tenant_run_logger(tenant).load_run(path)
        return path, run_data

    return await run_blocking_io(_sync_resolve_and_load)


@router.get("/runs", response_model=list[RunSummaryModel])
async def list_runs(
    request: Request,
    response: Response,
    workflow: str | None = None,
    limit: Annotated[int, Query(ge=1, le=_MAX_RUNS_LIMIT)] = 50,
    cursor: str | None = None,
    status: str | None = None,
    q: str | None = None,
    since: str | None = None,
    until: str | None = None,
    include_total: bool = True,
    *,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> list[dict[str, Any]]:
    """List past workflow runs with cursor pagination and server-side filters."""
    page = await _query_run_summaries_page(
        tenant,
        workflow=workflow,
        limit=limit,
        cursor=cursor,
        status=status,
        query=q,
        since=since,
        until=until,
        include_total=include_total,
    )
    if page.total_matched is not None:
        response.headers["X-Total-Matched"] = str(page.total_matched)
    if page.next_cursor is not None:
        response.headers["X-Next-Cursor"] = page.next_cursor

    results = page.items
    run_ids = [
        item["run_id"] for item in results if isinstance(item.get("run_id"), str)
    ]
    audit_meta: dict[str, Any] = {
        "count": len(results),
        "run_ids": run_ids,
        "limit": limit,
        "workflow": workflow,
    }
    if status is not None:
        audit_meta["status"] = status
    if q is not None:
        audit_meta["q"] = q
    if since is not None:
        audit_meta["since"] = since
    if until is not None:
        audit_meta["until"] = until
    if cursor is not None:
        audit_meta["cursor"] = cursor
    await _audit_data_accessed(
        request,
        tenant,
        "run.list",
        metadata=audit_meta,
    )
    return results


@router.get("/runs/export", response_model=None)
async def export_runs(
    request: Request,
    export_format: Annotated[Literal["json", "csv"], Query(alias="format")] = "json",
    workflow: str | None = None,
    status: str | None = None,
    q: str | None = None,
    since: str | None = None,
    until: str | None = None,
    *,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> Response:
    """Export filtered workflow run summaries as JSON or CSV."""
    page = await _query_run_summaries_page(
        tenant,
        workflow=workflow,
        limit=_MAX_EXPORT_ROWS,
        status=status,
        query=q,
        since=since,
        until=until,
    )
    total_matched = (
        page.total_matched if page.total_matched is not None else len(page.items)
    )
    truncated = total_matched > _MAX_EXPORT_ROWS

    await _audit_data_accessed(
        request,
        tenant,
        "run.export",
        metadata={
            "format": export_format,
            "count": len(page.items),
            "total_matched": total_matched,
            "truncated": truncated,
            "workflow": workflow,
            "status": status,
            "q": q,
            "since": since,
            "until": until,
        },
    )

    headers = {
        "X-Total-Matched": str(total_matched),
        "X-Export-Truncated": "true" if truncated else "false",
    }
    if export_format == "csv":
        body = _render_runs_csv(page.items)
        headers["Content-Disposition"] = 'attachment; filename="runs-export.csv"'
        return Response(
            content=body,
            media_type="text/csv; charset=utf-8",
            headers=headers,
        )

    body = json.dumps(page.items, indent=2)
    headers["Content-Disposition"] = 'attachment; filename="runs-export.json"'
    return Response(
        content=body,
        media_type="application/json; charset=utf-8",
        headers=headers,
    )


@router.get("/runs/summary", response_model=RunsSummaryResponse)
async def runs_summary(
    workflow: str | None = None,
    q: str | None = None,
    since: str | None = None,
    until: str | None = None,
    *,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> dict[str, Any]:
    """Aggregate stats across runs."""
    try:
        return await run_blocking_io(
            _tenant_run_logger(tenant).summary,
            workflow_name=workflow,
            query=q,
            since=since,
            until=until,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _dedupe_identifiers(items: list[str]) -> list[str]:
    """Deduplicate non-empty run identifiers while preserving request order."""
    seen: set[str] = set()
    ordered: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            ordered.append(item)
    return ordered


def _resolve_safe_run_path(identifier: str, tenant_logger: RunLogger) -> Path | None:
    """Resolve *identifier* inside *tenant_logger*'s base directory, or None."""
    resolved = tenant_logger.resolve_run_path(identifier)
    if resolved is None:
        return None
    if not is_within_base(resolved.resolve(), tenant_logger.base_runs_dir):
        return None
    return resolved


def _read_run_id_from_file(path: Path, tenant_logger: RunLogger) -> str | None:
    """Best-effort extract ``run_id`` from a persisted JSON run file."""
    try:
        data = tenant_logger.load_run(path)
    except (OSError, json.JSONDecodeError, ValueError):
        return None
    raw_id = data.get("run_id")
    return raw_id if isinstance(raw_id, str) and raw_id else None


@dataclass(frozen=True, slots=True)
class _CancelRunOutcome:
    """Result of attempting to cancel a single workflow run."""

    status: Literal["accepted", "already_cancelled", "not_found", "already_finished"]
    persisted_status: str | None = None


@dataclass(frozen=True, slots=True)
class _DeleteRunOutcome:
    """Result of attempting to delete a single persisted workflow run."""

    status: Literal["deleted", "active", "not_found"]
    filename: str | None = None
    run_id: str | None = None


def _build_cancel_audit_event(
    run_id: str,
    tenant: TenantContext,
    cancel_state: str,
    *,
    bulk: bool = False,
) -> dict[str, Any]:
    """Build an audit event payload for ``workflow.run_cancelled``."""
    metadata: dict[str, Any] = {
        "tenant_source": tenant.source,
        "cancel_state": cancel_state,
    }
    if bulk:
        metadata["bulk"] = True
    return {
        "event_type": "workflow.run_cancelled",
        "outcome": "success",
        "target": {"type": "run", "run_id": run_id},
        "run_id": run_id,
        "tenant_id": tenant.tenant_id,
        "metadata": metadata,
    }


def _build_delete_audit_event(
    filename: str,
    run_id: str | None,
    tenant: TenantContext,
    *,
    bulk: bool = False,
) -> dict[str, Any]:
    """Build an audit event payload for ``workflow.run_deleted``."""
    metadata: dict[str, Any] = {
        "tenant_source": tenant.source,
        "filename": filename,
    }
    if bulk:
        metadata["bulk"] = True
    return {
        "event_type": "workflow.run_deleted",
        "outcome": "success",
        "target": {
            "type": "run",
            "filename": filename,
            "run_id": run_id,
        },
        "run_id": run_id,
        "tenant_id": tenant.tenant_id,
        "metadata": metadata,
    }


async def _emit_audit_event(request: Request, event: dict[str, Any]) -> None:
    """Emit a single audit event using the lazily imported ``audit_request_event``."""
    from ..audit_log import audit_request_event

    await audit_request_event(
        request,
        event["event_type"],
        outcome=event["outcome"],
        target=event["target"],
        run_id=event["run_id"],
        tenant_id=event["tenant_id"],
        metadata=event["metadata"],
    )


def _try_cancel_active_run(
    run_id: str,
    tenant: TenantContext,
    *,
    approval_queue: ApprovalQueue | None,
    bulk: bool = False,
) -> tuple[_CancelRunOutcome | None, dict[str, Any] | None]:
    """Attempt cancellation against the active-run registry with fail-closed tenant check.

    Returns ``(None, None)`` when *run_id* is not currently active and callers
    should inspect persisted run metadata instead.
    """
    cancel_result = run_registry.cancel(run_id, tenant.tenant_id)
    if cancel_result == "accepted":
        # A waiting LangGraph step holds a worker thread until it gets an answer.
        if approval_queue is not None:
            approval_queue.deny_run(run_id)
        return (
            _CancelRunOutcome(status="accepted"),
            _build_cancel_audit_event(run_id, tenant, "accepted", bulk=bulk),
        )

    if cancel_result == "already_cancelled":
        return (
            _CancelRunOutcome(status="already_cancelled"),
            _build_cancel_audit_event(run_id, tenant, "already_cancelled", bulk=bulk),
        )

    # Active entry owned by another tenant must fail closed without leaking existence.
    active_entry = run_registry.get(run_id)
    if active_entry is not None and active_entry.tenant_id != tenant.tenant_id:
        return _CancelRunOutcome(status="not_found"), None

    return None, None


def _classify_persisted_cancel_status(
    persisted_status: str | None,
) -> _CancelRunOutcome:
    """Map a persisted run's normalized status string to a ``_CancelRunOutcome``."""
    if persisted_status is None:
        return _CancelRunOutcome(status="not_found")
    if persisted_status in {"cancelled", "canceled"}:
        return _CancelRunOutcome(status="already_cancelled")
    return _CancelRunOutcome(
        status="already_finished",
        persisted_status=persisted_status,
    )


def _check_active_run_for_delete(
    identifier: str,
    tenant: TenantContext,
) -> Literal["active", "not_found"] | None:
    """Check whether *identifier* refers to an active run before deleting.

    Cross-tenant active runs fail closed as ``"not_found"``; same-tenant active
    runs return ``"active"``; non-active identifiers return ``None``.
    """
    active_entry = run_registry.get(identifier)
    if active_entry is None:
        return None
    if active_entry.tenant_id != tenant.tenant_id:
        return "not_found"
    return "active"


def _resolve_safe_run_entries_batch(
    identifiers: list[str],
    tenant_logger: RunLogger,
) -> dict[str, tuple[Path, Any] | None]:
    """Batch-resolve identifiers and filter out any paths outside the tenant base dir."""
    resolved_map = tenant_logger.resolve_run_paths_batch(identifiers)
    resolved_out: dict[str, tuple[Path, Any] | None] = {}
    for ident in identifiers:
        entry = resolved_map.get(ident)
        if entry is None:
            resolved_out[ident] = None
            continue
        path, meta = entry
        if not is_within_base(path.resolve(), tenant_logger.base_runs_dir):
            resolved_out[ident] = None
            continue
        resolved_out[ident] = (path, meta)
    return resolved_out


def _cancel_outcome_to_bulk_result(
    run_id: str,
    outcome: _CancelRunOutcome,
) -> BulkRunItemResult:
    """Convert a ``_CancelRunOutcome`` to a ``BulkRunItemResult``."""
    if outcome.status == "accepted":
        return BulkRunItemResult(
            id=run_id,
            status="succeeded",
            reason="Cancellation requested",
        )
    if outcome.status == "already_cancelled":
        return BulkRunItemResult(
            id=run_id,
            status="skipped",
            reason="Run already cancelled",
        )
    if outcome.status == "already_finished":
        return BulkRunItemResult(
            id=run_id,
            status="skipped",
            reason=f"Run already finished with status '{outcome.persisted_status}'",
        )
    return BulkRunItemResult(
        id=run_id,
        status="failed",
        reason="Run not found",
    )


def _active_delete_status_to_bulk_result(
    identifier: str,
    active_status: Literal["active", "not_found"],
) -> BulkRunItemResult:
    """Convert an active-run delete guard result to a ``BulkRunItemResult``."""
    if active_status == "not_found":
        return BulkRunItemResult(
            id=identifier,
            status="failed",
            reason="Run not found",
        )
    return BulkRunItemResult(
        id=identifier,
        status="skipped",
        reason="Run is currently active; cancel it before deleting",
    )


def _build_bulk_run_action_response(
    ordered_ids: list[str],
    results_by_id: dict[str, BulkRunItemResult],
) -> BulkRunActionResponse:
    """Partition per-item results in request order into a ``BulkRunActionResponse``."""
    succeeded: list[BulkRunItemResult] = []
    skipped: list[BulkRunItemResult] = []
    failed: list[BulkRunItemResult] = []
    for identifier in ordered_ids:
        item = results_by_id[identifier]
        if item.status == "succeeded":
            succeeded.append(item)
        elif item.status == "skipped":
            skipped.append(item)
        else:
            failed.append(item)

    return BulkRunActionResponse(
        succeeded=succeeded,
        skipped=skipped,
        failed=failed,
        total=len(ordered_ids),
        succeeded_count=len(succeeded),
        skipped_count=len(skipped),
        failed_count=len(failed),
    )


async def _cancel_single_run(
    request: Request,
    run_id: str,
    tenant: TenantContext,
) -> _CancelRunOutcome:
    """Attempt cooperative cancellation of one run with tenant isolation and audit logging."""
    outcome, audit_event = _try_cancel_active_run(
        run_id,
        tenant,
        approval_queue=_get_active_approval_queue(request),
        bulk=False,
    )
    if outcome is not None:
        if audit_event is not None:
            await _emit_audit_event(request, audit_event)
        return outcome

    # Not currently active: inspect persisted run record for this tenant.
    tenant_logger = _tenant_run_logger(tenant)

    def _load_persisted_status() -> str | None:
        path = _resolve_safe_run_path(run_id, tenant_logger)
        if path is None:
            return None
        try:
            data = tenant_logger.load_run(path)
        except (OSError, json.JSONDecodeError, ValueError):
            return None
        return str(data.get("status", "")).strip().lower()

    persisted_status = await run_blocking_io(_load_persisted_status)
    persisted_outcome = _classify_persisted_cancel_status(persisted_status)
    if persisted_outcome.status == "already_cancelled":
        await _emit_audit_event(
            request,
            _build_cancel_audit_event(run_id, tenant, "already_cancelled", bulk=False),
        )
    return persisted_outcome


async def _delete_single_run(
    request: Request,
    identifier: str,
    tenant: TenantContext,
) -> _DeleteRunOutcome:
    """Delete one persisted non-active run file with tenant isolation and audit logging."""
    active_status = _check_active_run_for_delete(identifier, tenant)
    if active_status is not None:
        return _DeleteRunOutcome(status=active_status)

    tenant_logger = _tenant_run_logger(tenant)

    def _resolve_and_check() -> tuple[Path | None, str | None]:
        path = _resolve_safe_run_path(identifier, tenant_logger)
        if path is None:
            return None, None
        return path, _read_run_id_from_file(path, tenant_logger)

    resolved_path, run_id = await run_blocking_io(_resolve_and_check)
    if resolved_path is None:
        return _DeleteRunOutcome(status="not_found")

    if run_id is not None:
        active_by_id = _check_active_run_for_delete(run_id, tenant)
        if active_by_id is not None:
            return _DeleteRunOutcome(status=active_by_id)

    deleted = await run_blocking_io(tenant_logger.delete_run, resolved_path)
    if not deleted:
        return _DeleteRunOutcome(status="not_found")

    await _emit_audit_event(
        request,
        _build_delete_audit_event(resolved_path.name, run_id, tenant, bulk=False),
    )
    return _DeleteRunOutcome(
        status="deleted",
        filename=resolved_path.name,
        run_id=run_id,
    )


@router.post(
    "/runs/bulk-cancel",
    response_model=BulkRunActionResponse,
)
async def bulk_cancel_runs(
    request: Request,
    body: BulkCancelRunsRequest,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> BulkRunActionResponse:
    """Cooperatively cancel up to 200 workflow runs owned by the caller's tenant."""
    from ..audit_log import audit_request_events_batch

    run_ids = _dedupe_identifiers(body.run_ids)
    queue = _get_active_approval_queue(request)
    tenant_logger = _tenant_run_logger(tenant)

    results_by_id: dict[str, BulkRunItemResult] = {}
    persisted_candidates: list[str] = []
    audit_events: list[dict[str, Any]] = []

    for run_id in run_ids:
        outcome, audit_event = _try_cancel_active_run(
            run_id,
            tenant,
            approval_queue=queue,
            bulk=True,
        )
        if outcome is not None:
            if audit_event is not None:
                audit_events.append(audit_event)
            results_by_id[run_id] = _cancel_outcome_to_bulk_result(run_id, outcome)
            continue
        persisted_candidates.append(run_id)

    # Record accepted cancellations before the disk scan, which can still fail.
    if audit_events:
        await audit_request_events_batch(request, audit_events)

    if persisted_candidates:
        # Not currently active: batch-inspect persisted run metadata for this tenant.
        def _resolve_persisted_statuses() -> dict[str, str | None]:
            resolved_entries = _resolve_safe_run_entries_batch(
                persisted_candidates, tenant_logger
            )
            statuses: dict[str, str | None] = {}
            for rid in persisted_candidates:
                entry = resolved_entries.get(rid)
                if entry is None:
                    statuses[rid] = None
                    continue
                _, meta = entry
                if meta is None or not meta.is_valid_run:
                    statuses[rid] = None
                    continue
                statuses[rid] = (meta.status or "").strip().lower()
            return statuses

        persisted_statuses = await run_blocking_io(_resolve_persisted_statuses)
        for run_id in persisted_candidates:
            persisted_outcome = _classify_persisted_cancel_status(
                persisted_statuses.get(run_id)
            )
            results_by_id[run_id] = _cancel_outcome_to_bulk_result(
                run_id, persisted_outcome
            )

    return _build_bulk_run_action_response(run_ids, results_by_id)


@router.post(
    "/runs/bulk-delete",
    response_model=BulkRunActionResponse,
)
async def bulk_delete_runs(
    request: Request,
    body: BulkDeleteRunsRequest,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> BulkRunActionResponse:
    """Delete up to 200 persisted non-active run files owned by the caller's tenant."""
    from ..audit_log import audit_request_events_batch

    identifiers = _dedupe_identifiers(body.filenames)
    tenant_logger = _tenant_run_logger(tenant)

    results_by_id: dict[str, BulkRunItemResult] = {}
    persisted_candidates: list[str] = []

    for identifier in identifiers:
        active_status = _check_active_run_for_delete(identifier, tenant)
        if active_status is not None:
            results_by_id[identifier] = _active_delete_status_to_bulk_result(
                identifier, active_status
            )
            continue
        persisted_candidates.append(identifier)

    to_delete: list[tuple[str, Path, str | None]] = []
    if persisted_candidates:

        def _resolve_batch() -> dict[str, tuple[Path, str | None] | None]:
            resolved_entries = _resolve_safe_run_entries_batch(
                persisted_candidates, tenant_logger
            )
            resolved_out: dict[str, tuple[Path, str | None] | None] = {}
            for ident in persisted_candidates:
                entry = resolved_entries.get(ident)
                if entry is None:
                    resolved_out[ident] = None
                    continue
                path, meta = entry
                run_id = meta.run_id if meta is not None and meta.run_id else None
                resolved_out[ident] = (path, run_id)
            return resolved_out

        resolved_by_ident = await run_blocking_io(_resolve_batch)
        for identifier in persisted_candidates:
            resolved_entry = resolved_by_ident.get(identifier)
            if resolved_entry is None:
                results_by_id[identifier] = BulkRunItemResult(
                    id=identifier,
                    status="failed",
                    reason="Run not found",
                )
                continue

            resolved_path, run_id = resolved_entry
            if run_id is not None:
                active_by_id = _check_active_run_for_delete(run_id, tenant)
                if active_by_id is not None:
                    results_by_id[identifier] = _active_delete_status_to_bulk_result(
                        identifier, active_by_id
                    )
                    continue

            to_delete.append((identifier, resolved_path, run_id))

    audit_events: list[dict[str, Any]] = []
    delete_error: Exception | None = None
    if to_delete:

        delete_outcomes: list[tuple[str, Path, str | None, bool]] = []

        def _delete_batch() -> Exception | None:
            # Keep finished deletes so they are audited even when a later one fails.
            for ident, path, rid in to_delete:
                try:
                    deleted = tenant_logger.delete_run(path)
                except Exception as exc:
                    return exc
                delete_outcomes.append((ident, path, rid, deleted))
            return None

        delete_error = await run_blocking_io(_delete_batch)
        for identifier, resolved_path, run_id, deleted in delete_outcomes:
            if not deleted:
                results_by_id[identifier] = BulkRunItemResult(
                    id=identifier,
                    status="failed",
                    reason="Run not found",
                )
                continue

            audit_events.append(
                _build_delete_audit_event(resolved_path.name, run_id, tenant, bulk=True)
            )
            results_by_id[identifier] = BulkRunItemResult(
                id=identifier,
                status="succeeded",
            )

    if audit_events:
        await audit_request_events_batch(request, audit_events)

    if delete_error is not None:
        raise delete_error

    return _build_bulk_run_action_response(identifiers, results_by_id)


def _revalidate_steps(steps: list[Any], filename: str) -> list[Any]:
    """Revalidate raw step dicts through ``StepResultRecord``.

    Older on-disk run files that pre-date the formalized wire format may fail
    validation: in that case we log a warning and fall back to the raw stored
    dict for that step rather than 422-ing the whole response.
    """
    from ..models import StepResultRecord

    validated_steps: list[Any] = []
    for raw_step in steps:
        if not isinstance(raw_step, dict):
            validated_steps.append(raw_step)
            continue
        try:
            validated_steps.append(
                StepResultRecord.model_validate(raw_step).model_dump(mode="json")
            )
        except ValidationError as exc:
            logger.warning(
                "StepResultRecord read-time validation failed for run %s "
                "step %r; returning raw dict. error=%s",
                filename,
                raw_step.get("step_name", "<unknown>"),
                exc,
            )
            validated_steps.append(raw_step)
    return validated_steps


def _resolve_model_override(model_override: str) -> str | None:
    """Resolve a step model override the way a run does, or ``None``.

    Uses the runtime resolver so the backfill obeys the same ``env:`` rules:
    a variable not named for a model is refused rather than copied into the
    run record, and an unset one yields nothing instead of the reference.
    """
    try:
        return resolve_model_override(model_override) or None
    except ValueError:
        return None


def _infer_step_model(step: dict[str, Any], steps_cfg: dict[str, Any]) -> None:
    """Backfill ``model_used`` on a single step from its workflow config."""
    # Skip if we already have a model
    if step.get("model_used"):
        return

    # Skip tier 0 (no model)
    if step.get("tier") == 0:
        return

    s_name = step.get("step_name")
    if s_name not in steps_cfg:
        return

    step_cfg = steps_cfg[s_name]
    # 1. Check specific model override
    model = (
        _resolve_model_override(step_cfg.model_override)
        if step_cfg.model_override
        else None
    )
    if model:
        step["model_used"] = model
        # Mark as inferred (optional, maybe distinct UI style?)
        step["metadata"] = step.get("metadata", {})
        step["metadata"]["model_inferred"] = True


def _infer_missing_models(run_data: dict[str, Any], filename: str) -> None:
    """Best-effort retroactive model identification for run steps.

    If ``model_used`` is missing in the run log, try to infer it from the
    current workflow config.
    """
    workflow_name = run_data.get("workflow_name")
    if not (workflow_name and _LANGCHAIN_AVAILABLE):
        return
    try:
        config = load_workflow_config(workflow_name)
        steps_cfg = {s.name: s for s in config.steps}
        for step in run_data.get("steps", []):
            _infer_step_model(step, steps_cfg)
    except Exception as exc:
        # Workflow definition might have changed or been deleted; ignore errors
        # but log at debug level for operational diagnostics
        logger.debug(
            "Failed to infer model_used for run %s: %s",
            filename,
            exc,
            exc_info=True,
        )


@router.get(
    "/runs/{filename}",
    response_model=None,
    responses={404: {"description": "Run not found"}},
)
async def get_run(
    request: Request,
    filename: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> dict[str, Any]:
    """Get full run detail including all step data.

    Step records are revalidated through :class:`StepResultRecord` so the HTTP
    wire shape is enforced on the read path as well as at write time. Older
    on-disk run files that pre-date the formalized wire format may fail
    validation: in that case we log a warning and fall back to the raw stored
    dict for that step rather than 422-ing the whole response.
    """
    _, run_data = await _resolve_and_load_run(filename, tenant)
    await _audit_data_accessed(
        request,
        tenant,
        "run.detail",
        run_id=(
            run_data.get("run_id") if isinstance(run_data.get("run_id"), str) else None
        ),
    )

    steps = run_data.get("steps")
    if isinstance(steps, list):
        run_data["steps"] = _revalidate_steps(steps, filename)

    await run_blocking_io(_infer_missing_models, run_data, filename)

    return run_data


@router.delete(
    "/runs/{filename}",
    response_model=RunDeleteResponse,
    responses={
        404: {"description": "Run not found"},
        409: {"description": "Run is currently active and must be cancelled first"},
    },
)
async def delete_run(
    request: Request,
    filename: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> RunDeleteResponse:
    """Delete a persisted non-active run file owned by the caller's tenant."""
    outcome = await _delete_single_run(request, filename, tenant)
    if outcome.status == "active":
        raise HTTPException(
            status_code=409,
            detail="Run is currently active; cancel it before deleting.",
        )
    if outcome.status == "not_found":
        raise HTTPException(status_code=404, detail=f"Run not found: {filename}")
    return RunDeleteResponse(
        filename=outcome.filename or filename,
        run_id=outcome.run_id,
        deleted=True,
    )


@router.get(
    "/runs/{filename}/export",
    response_model=None,
    responses={404: {"description": "Run not found"}},
)
async def export_run_trace(
    request: Request,
    filename: str,
    export_format: Annotated[Literal["json", "csv"], Query(alias="format")] = "json",
    *,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> Response:
    """Download a single run trace as JSON (full record) or CSV (per-step table)."""
    _, run_data = await _resolve_and_load_run(filename, tenant)
    run_id = run_data.get("run_id") if isinstance(run_data.get("run_id"), str) else None
    await _audit_data_accessed(
        request,
        tenant,
        "run.trace_export",
        run_id=run_id,
        metadata={"format": export_format, "filename": filename},
    )

    steps = run_data.get("steps")
    if isinstance(steps, list):
        run_data["steps"] = _revalidate_steps(steps, filename)

    await run_blocking_io(_infer_missing_models, run_data, filename)

    stem = _sanitize_download_stem(run_id or filename)
    if export_format == "csv":
        body = _render_run_steps_csv(run_data)
        return Response(
            content=body,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{stem}-steps.csv"'},
        )

    body = json.dumps(run_data, indent=2)
    return Response(
        content=body,
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{stem}.json"'},
    )


@router.get(
    "/runs/{filename}/evaluation",
    response_model=RunEvaluationDetailResponse,
    responses={404: {"description": "Run not found"}},
)
async def get_run_evaluation(
    request: Request,
    filename: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> RunEvaluationDetailResponse:
    """Get full rubric evaluation detail for a scored workflow run."""
    _, run_data = await _resolve_and_load_run(filename, tenant)
    await _audit_data_accessed(
        request,
        tenant,
        "run.evaluation",
        run_id=(
            run_data.get("run_id") if isinstance(run_data.get("run_id"), str) else None
        ),
    )

    extra = run_data.get("extra") or {}
    evaluation_requested = bool(extra.get("evaluation_requested", False))
    evaluation_raw = (
        extra.get("evaluation") if isinstance(extra.get("evaluation"), dict) else None
    )

    evaluation: RunEvaluationDetail | None = None
    if evaluation_raw and evaluation_raw.get("enabled"):
        try:
            evaluation = RunEvaluationDetail.model_validate(evaluation_raw)
        except ValidationError as exc:
            logger.warning("Failed to parse evaluation for %s: %s", filename, exc)

    evaluation_error = (
        extra.get("evaluation_error")
        if isinstance(extra.get("evaluation_error"), str)
        else None
    )
    return RunEvaluationDetailResponse(
        filename=filename,
        run_id=run_data.get("run_id"),
        workflow_name=run_data.get("workflow_name"),
        status=run_data.get("status"),
        evaluation_requested=evaluation_requested,
        dataset=run_data.get("dataset"),
        evaluation=evaluation,
        evaluation_error=evaluation_error,
    )


def _load_workflow_definition_optional(workflow_name: Any) -> Any:
    """Best-effort load of the workflow definition for rubric derivation.

    A rescore must still work when the workflow definition has been renamed
    or deleted since the run was logged, so failures degrade to ``None``
    (the scorer falls back to its default rubric resolution).
    """
    if not (isinstance(workflow_name, str) and workflow_name and _LANGCHAIN_AVAILABLE):
        return None
    try:
        return load_workflow_config(workflow_name)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        logger.debug(
            "Could not load workflow definition %r for rescore: %s",
            workflow_name,
            exc,
        )
        return None
    except Exception:
        logger.exception("Could not load workflow %r for rescore", workflow_name)
        return None


@router.post(
    "/runs/{filename}/evaluate",
    response_model=RunEvaluationDetailResponse,
    responses={
        404: {"description": "Run not found"},
        422: {"description": "Run log cannot be replayed for evaluation"},
    },
)
async def evaluate_run(
    request: Request,
    filename: str,
    body: RunReEvaluationRequest | None = None,
    *,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> RunEvaluationDetailResponse:
    """Score a previously-completed run by replaying its captured log.

    Rebuilds a :class:`WorkflowResult` from the on-disk run record and pushes
    it through the same scoring path used when evaluation is enabled on a new
    run (``score_workflow_result``), then persists the evaluation back onto
    the run log so the runs list and evaluation pages pick it up.
    """
    from ...scoring.judge import LLMJudge
    from ..evaluation import (
        JudgeRequiredError,
        rehydrate_dataset_sample,
        score_workflow_result,
    )
    from ..execution import _resolve_judge_model

    tenant_logger = _tenant_run_logger(tenant)
    path, run_data = await _resolve_and_load_run(filename, tenant)

    try:
        result = run_record_to_workflow_result(run_data)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Run log cannot be replayed for evaluation: {exc}",
        ) from exc

    options = body or RunReEvaluationRequest()
    workflow_def = await run_blocking_io(
        _load_workflow_definition_optional, run_data.get("workflow_name")
    )
    judge_model = options.judge_model or _resolve_judge_model()
    judge = LLMJudge(model=judge_model) if judge_model else LLMJudge()

    stored_meta = (
        run_data.get("dataset") if isinstance(run_data.get("dataset"), dict) else None
    )
    tenant_id = tenant.tenant_id

    def _rehydrate_and_score() -> dict[str, Any]:
        # Rehydration reads dataset + golden files and judge scoring may call
        # an LLM — both stay off the event loop inside this worker thread.
        dataset_sample, rehydration_error = rehydrate_dataset_sample(
            stored_meta, tenant_id
        )
        dataset_meta = stored_meta
        if rehydration_error and dataset_meta is not None:
            dataset_meta = {**dataset_meta, "rehydration_error": rehydration_error}
        return score_workflow_result(
            result,
            dataset_meta=dataset_meta,
            dataset_sample=dataset_sample,
            rubric=options.rubric_id or options.rubric,
            workflow_definition=workflow_def,
            enforce_hard_gates=options.enforce_hard_gates,
            judge=judge,
        )

    try:
        scored = await asyncio.to_thread(_rehydrate_and_score)
    except JudgeRequiredError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Evaluation policy unmet (judge_required_unmet): {exc}",
        ) from exc

    await run_blocking_io(tenant_logger.annotate_run, path, evaluation=scored)

    from ..audit_log import audit_request_event

    await audit_request_event(
        request,
        "evaluation.rescored",
        outcome="success",
        target={"type": "run.evaluation", "filename": path.name},
        run_id=run_data.get("run_id"),
        tenant_id=tenant.tenant_id,
        metadata={
            "rubric_id": scored.get("rubric_id"),
            "weighted_score": scored.get("weighted_score"),
            "tenant_source": tenant.source,
        },
    )

    evaluation: RunEvaluationDetail | None = None
    try:
        evaluation = RunEvaluationDetail.model_validate(scored)
    except ValidationError as exc:
        logger.warning(
            "Rescored evaluation for %s failed response validation: %s",
            filename,
            exc,
        )

    return RunEvaluationDetailResponse(
        filename=path.name,
        run_id=run_data.get("run_id"),
        workflow_name=run_data.get("workflow_name"),
        status=run_data.get("status"),
        evaluation_requested=True,
        dataset=run_data.get("dataset"),
        evaluation=evaluation,
    )


def _score_run_candidate(
    label: str,
    identifier: str,
    tenant: TenantContext,
    options: EvalComparisonRequest,
    judge: Any,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """Load, replay, and score one comparison candidate.

    Returns ``(run_data, scored_payload, filename)``. Raises HTTP 404 when the
    run is missing, HTTP 422 when its log cannot be replayed or the
    judge-required policy is unmet.
    """
    from ..evaluation import (
        JudgeRequiredError,
        rehydrate_dataset_sample,
        score_workflow_result,
    )

    tenant_logger = _tenant_run_logger(tenant)
    path = _resolve_run_or_404(identifier, tenant)
    run_data = tenant_logger.load_run(path)
    try:
        result = run_record_to_workflow_result(run_data)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Candidate {label} ({identifier}) cannot be replayed: {exc}",
        ) from exc

    workflow_def = _load_workflow_definition_optional(run_data.get("workflow_name"))
    dataset_meta = (
        run_data.get("dataset") if isinstance(run_data.get("dataset"), dict) else None
    )
    dataset_sample, rehydration_error = rehydrate_dataset_sample(
        dataset_meta, tenant.tenant_id
    )
    if rehydration_error and dataset_meta is not None:
        dataset_meta = {**dataset_meta, "rehydration_error": rehydration_error}
    try:
        scored = score_workflow_result(
            result,
            dataset_meta=dataset_meta,
            dataset_sample=dataset_sample,
            rubric=options.rubric_id,
            workflow_definition=workflow_def,
            enforce_hard_gates=options.enforce_hard_gates,
            judge=judge,
        )
    except JudgeRequiredError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Evaluation policy unmet (judge_required_unmet): {exc}",
        ) from exc
    return run_data, scored, path.name


def _candidate_summary(
    run_data: dict[str, Any],
    scored: dict[str, Any],
    filename: str,
) -> EvalCandidateSummary:
    """Build the wire summary for one scored comparison candidate."""
    return EvalCandidateSummary(
        filename=filename,
        run_id=run_data.get("run_id"),
        workflow_name=run_data.get("workflow_name"),
        weighted_score=float(scored.get("weighted_score") or 0.0),
        overall_score=float(scored.get("overall_score") or 0.0),
        grade=str(scored.get("grade") or "F"),
        passed=bool(scored.get("passed")),
        criteria=scored.get("criteria") or [],
    )


@router.post(
    "/eval/compare",
    response_model=EvalComparisonResponse,
    responses={
        404: {"description": "Run not found"},
        422: {"description": "A run log cannot be replayed for evaluation"},
    },
)
async def compare_runs(
    request: Request,
    body: EvalComparisonRequest,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> EvalComparisonResponse:
    """Score two completed runs under one rubric and return the head-to-head.

    Both candidates are re-scored by replaying their captured run logs —
    no workflow re-execution, and nothing is persisted. Use this to
    compare prompt or workflow variants that ran against the same task.
    """
    from ...scoring.judge import LLMJudge
    from ..execution import _resolve_judge_model

    judge_model = body.judge_model or _resolve_judge_model()
    judge_a = LLMJudge(model=judge_model) if judge_model else LLMJudge()
    judge_b = LLMJudge(model=judge_model) if judge_model else LLMJudge()

    # Judge scoring is synchronous and may call an LLM — keep both candidates
    # off the event loop and score them concurrently with isolated judges.
    (
        (run_data_a, scored_a, filename_a),
        (run_data_b, scored_b, filename_b),
    ) = await asyncio.gather(
        asyncio.to_thread(_score_run_candidate, "A", body.run_a, tenant, body, judge_a),
        asyncio.to_thread(_score_run_candidate, "B", body.run_b, tenant, body, judge_b),
    )

    candidate_a = _candidate_summary(run_data_a, scored_a, filename_a)
    candidate_b = _candidate_summary(run_data_b, scored_b, filename_b)
    delta = candidate_a.weighted_score - candidate_b.weighted_score
    winner = "tie" if abs(delta) < 1e-9 else ("a" if delta > 0 else "b")

    from ..audit_log import audit_request_event

    await audit_request_event(
        request,
        "evaluation.compared",
        outcome="success",
        target={"type": "run.evaluation.compare", "a": filename_a, "b": filename_b},
        tenant_id=tenant.tenant_id,
        metadata={
            "winner": winner,
            "weighted_score_delta": delta,
            "tenant_source": tenant.source,
        },
    )

    return EvalComparisonResponse(
        candidate_a=candidate_a,
        candidate_b=candidate_b,
        criteria_deltas=build_criteria_deltas(
            scored_a.get("criteria") or [], scored_b.get("criteria") or []
        ),
        weighted_score_delta=delta,
        winner=winner,
        rubric_id=str(scored_a.get("rubric_id") or ""),
    )


async def _audit_data_accessed(
    request: Request,
    tenant: TenantContext,
    target_type: str,
    *,
    run_id: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    from ..audit_log import audit_request_event

    event_metadata: dict[str, Any] = {
        **(metadata or {}),
        "tenant_source": tenant.source,
    }
    await audit_request_event(
        request,
        "data.accessed",
        outcome="success",
        target={"type": target_type},
        run_id=run_id,
        tenant_id=tenant.tenant_id,
        metadata=event_metadata,
    )


def _is_terminal_stream_event(event: dict[str, Any]) -> bool:
    """Return True when *event* is the last one an SSE client should wait for."""
    event_type = event.get("type")
    if event_type in {"error", "evaluation_complete"}:
        return True
    return event_type == "workflow_end" and not event.get("evaluation_enabled")


@router.get("/runs/{run_id}/stream", response_model=None)
async def stream_run_events(
    run_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> StreamingResponse:
    """SSE stream of execution events for a running workflow.

    Requires the same authenticated tenant context as every other run-history
    route so an unauthenticated caller cannot tap a live execution feed by
    guessing a ``run_id``. The ``tenant`` dependency is resolved for its
    ownership check: a run owned by another tenant (or unknown) is a 404,
    matching the other run routes.

    The stream ends on ``error``, on ``evaluation_complete``, or on
    ``workflow_end`` when no evaluation follows (``evaluation_enabled`` false).
    """
    if not await run_blocking_io(
        websocket.manager.is_run_accessible,
        run_id,
        tenant.tenant_id,
        run_logger=run_logger,
    ):
        raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")

    async def event_generator() -> AsyncIterator[str]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        websocket.manager.register_sse_listener(run_id, queue)
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=30)
                    yield f"data: {json.dumps(event)}\n\n"
                    if _is_terminal_stream_event(event):
                        break
                except TimeoutError:
                    yield f"data: {json.dumps({'type': 'keepalive'})}\n\n"
        finally:
            websocket.manager.unregister_sse_listener(run_id, queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


def _parse_step_tier(raw_tier: Any) -> int | None:
    """Normalise a step tier value (int, enum, or 'tier_N' string) to int."""
    if raw_tier is None or isinstance(raw_tier, bool):
        return None
    if isinstance(raw_tier, int):
        return raw_tier
    if hasattr(raw_tier, "value"):
        return _parse_step_tier(raw_tier.value)
    if isinstance(raw_tier, str):
        cleaned = raw_tier.strip().lower().removeprefix("tier_").removeprefix("t")
        if cleaned.isdigit():
            return int(cleaned)
    return None


def _inspect_run_checkpoint(
    workflow_name: str,
    thread_id: str,
    failed_step: str | None,
    preferred_adapter: str | None = None,
) -> tuple[str | None, dict[str, Any] | None]:
    """Return ``(adapter_name, checkpoint_state)`` if an active checkpoint exists."""
    adapters_to_check = (
        [preferred_adapter]
        if preferred_adapter in {"langchain", "native"}
        else ["langchain", "native"]
    )

    for adapter in adapters_to_check:
        if adapter == "langchain" and _LANGCHAIN_AVAILABLE:
            try:
                from ..execution import _get_lc_runner

                snapshot = _get_lc_runner().get_resume_point(
                    workflow_name, thread_id=thread_id, failed_step=failed_step
                )
            except Exception:
                logger.debug(
                    "LangGraph checkpoint check failed for thread_id=%s",
                    thread_id,
                    exc_info=True,
                )
                snapshot = None
            if snapshot is not None:
                return "langchain", dict(snapshot)

        if adapter == "native":
            try:
                from ...adapters.registry import get_registry

                native_engine = get_registry().get_adapter("native")
                getter = getattr(native_engine, "get_checkpoint_state", None)
                native_state = (
                    getter(None, thread_id=thread_id) if callable(getter) else None
                )
            except Exception:
                logger.debug(
                    "Native checkpoint check failed for thread_id=%s",
                    thread_id,
                    exc_info=True,
                )
                native_state = None
            if isinstance(native_state, Mapping) and len(native_state) > 0:
                return "native", dict(native_state)

    return None, None


def _extract_reused_artifacts(
    run_steps: list[dict[str, Any]],
    adapter: str | None,
    checkpoint_state: dict[str, Any] | None,
) -> list[str]:
    """Collect deduplicated upstream artifact names from completed steps."""
    artifacts: list[str] = []
    seen: set[str] = set()

    def _add(name: str) -> None:
        if name and name not in seen:
            seen.add(name)
            artifacts.append(name)

    if adapter is not None:
        # A step downstream of the failure can have finished too, but on missing
        # input. Resume runs it again, so only the checkpoint says what is kept.
        run_steps = []

    if adapter == "native" and isinstance(checkpoint_state, Mapping):
        for step_name, step_data in checkpoint_state.items():
            if not isinstance(step_data, Mapping):
                continue
            if step_data.get("status") != StepStatus.SUCCESS.value:
                continue
            output_data = step_data.get("output_data")
            if isinstance(output_data, Mapping) and output_data:
                for key in output_data:
                    _add(str(key))
            else:
                _add(f"{step_name}_output")

    if adapter == "langchain" and isinstance(checkpoint_state, Mapping):
        values = checkpoint_state.get("values")
        if isinstance(values, Mapping):
            cp_steps = values.get("steps")
            if isinstance(cp_steps, Mapping):
                for step_name, step_data in cp_steps.items():
                    if not isinstance(step_data, Mapping):
                        continue
                    if step_data.get("status") != StepStatus.SUCCESS.value:
                        continue
                    outputs = step_data.get("outputs") or step_data.get("output")
                    if isinstance(outputs, Mapping) and outputs:
                        for key in outputs:
                            _add(str(key))
                    else:
                        _add(f"{step_name}_output")

    for step in run_steps:
        if not isinstance(step, Mapping):
            continue
        if step.get("status") != StepStatus.SUCCESS.value:
            continue
        step_name = str(step.get("step_name") or "")
        output = step.get("output")
        if isinstance(output, Mapping) and output:
            for key in output:
                _add(str(key))
        elif step_name:
            _add(f"{step_name}_output")

    return artifacts


def _build_downstream_steps(
    run_steps: list[dict[str, Any]],
    workflow_def: Any,
    failed_step: str | None,
    adapter: str | None,
    checkpoint_state: dict[str, Any] | None,
) -> list[ResumePlanStep]:
    """Compute the ordered list of steps to dispatch on resume with tiers."""
    completed_names: set[str] = {
        str(s.get("step_name"))
        for s in run_steps
        if isinstance(s, Mapping)
        and s.get("status") == StepStatus.SUCCESS.value
        and s.get("step_name")
    }
    if adapter == "native" and isinstance(checkpoint_state, Mapping):
        for name, data in checkpoint_state.items():
            if (
                isinstance(data, Mapping)
                and data.get("status") == StepStatus.SUCCESS.value
            ):
                completed_names.add(str(name))
    start_step = failed_step
    if adapter == "langchain" and isinstance(checkpoint_state, Mapping):
        # Every step the checkpoint hasn't finished runs again: the failed one,
        # those after it, and those that ran beside it.
        start_step = None
        completed_names = {
            str(name)
            for name, data in (checkpoint_state["values"].get("steps") or {}).items()
            if isinstance(data, Mapping)
            and data.get("status")
            in {StepStatus.SUCCESS.value, StepStatus.SKIPPED.value}
        }

    recorded_tiers: dict[str, int | None] = {
        str(s.get("step_name")): _parse_step_tier(s.get("tier"))
        for s in run_steps
        if isinstance(s, Mapping) and s.get("step_name")
    }

    if workflow_def is not None and getattr(workflow_def, "steps", None):
        cfg_steps = list(workflow_def.steps)
        start_idx = 0
        if start_step:
            for idx, step_cfg in enumerate(cfg_steps):
                if getattr(step_cfg, "name", None) == start_step:
                    start_idx = idx
                    break
        downstream: list[ResumePlanStep] = []
        for step_cfg in cfg_steps[start_idx:]:
            name = str(getattr(step_cfg, "name", ""))
            if not name or name in completed_names:
                continue
            tier = _parse_step_tier(getattr(step_cfg, "tier", None))
            if tier is None:
                tier = recorded_tiers.get(name)
            downstream.append(ResumePlanStep(step_name=name, tier=tier))
        if downstream:
            return downstream

    # Fallback when workflow YAML cannot be loaded.
    downstream = []
    seen_failed = start_step is None
    for step in run_steps:
        if not isinstance(step, Mapping):
            continue
        name = str(step.get("step_name") or "")
        if not name:
            continue
        if name == start_step:
            seen_failed = True
        if not seen_failed or name in completed_names:
            continue
        downstream.append(
            ResumePlanStep(step_name=name, tier=_parse_step_tier(step.get("tier")))
        )
    return downstream


def _resolve_active_tier_routes(
    tiers: list[int],
    model_pack: ModelPack | None = None,
) -> list[ResumePlanRoute]:
    """Resolve active model routes and fallback availability for *tiers*."""
    if not tiers:
        return []
    try:
        from ...models.model_registry import load_registry
        from ...ui_settings import load_ui_settings

        registry = load_registry()
        settings = load_ui_settings()
    except Exception:
        logger.debug("Could not load tier routing settings", exc_info=True)
        return [
            ResumePlanRoute(tier=tier, model=None, note="no model configured")
            for tier in tiers
        ]

    routes: list[ResumePlanRoute] = []
    for tier in tiers:
        default_chain = list(registry.tiers.get(tier, ()))
        if model_pack is not None and tier in model_pack.tier_chains:
            override = list(model_pack.tier_chains[tier])
        else:
            override = list(settings.tier_overrides.get(tier, []))
        effective: list[str] = []
        env_pin = os.getenv(
            f"AGENTIC_MODEL_TIER_{tier}"
        )  # env-pass: dynamic model tier config
        if env_pin and env_pin.strip():
            effective.append(env_pin.strip())
        for candidate in [*override, *default_chain]:
            if candidate not in effective:
                effective.append(candidate)

        primary = effective[0] if effective else None
        fallbacks = effective[1:] if len(effective) > 1 else []
        if not primary:
            note: str | None = "no model configured"
        elif fallbacks:
            note = "fallback enabled"
        else:
            note = "no fallback"
        routes.append(
            ResumePlanRoute(
                tier=tier,
                model=primary,
                note=note,
                fallback_models=fallbacks,
            )
        )
    return routes


def _suggest_fallback_model(
    failed_model: str | None,
    failed_tier: int | None,
    tier_routes: list[ResumePlanRoute],
) -> str | None:
    """Return an alternative model from active tier routes when a model failed."""
    if not failed_model or not tier_routes:
        return None
    target_routes = [
        route
        for route in tier_routes
        if failed_tier is None or route.tier == failed_tier
    ] or tier_routes
    for route in target_routes:
        for candidate in [route.model, *route.fallback_models]:
            if candidate and candidate != failed_model:
                return candidate
    return None


async def _sanitize_resume_payload(
    payload: dict[str, Any],
    app_state: Any,
) -> None:
    """Apply the same fail-closed input sanitization middleware as ``POST /api/run``."""
    from ..middleware import _fail_open_enabled

    sanitizer_not_configured = object()
    sanitization: Any = getattr(app_state, "sanitization", sanitizer_not_configured)
    if sanitization is sanitizer_not_configured:
        return
    if sanitization is None:
        if _fail_open_enabled():
            return
        raise HTTPException(
            status_code=503,
            detail="Service unavailable: sanitization layer not initialized",
        )

    input_text = json.dumps(payload, default=str)
    result = await sanitization.process(input_text, {"source": "api_resume_workflow"})
    if not result.is_safe:
        logger.warning(
            "Workflow resume blocked: classification=%s, findings=%d",
            result.classification.value,
            len(result.findings),
        )
        raise HTTPException(
            status_code=400,
            detail=f"Input blocked by security policy: {result.classification.value}",
        )


def _no_checkpoint_reason(run_data: dict[str, Any]) -> str:
    parent_run_id = (run_data.get("extra") or {}).get("parent_run_id")
    if parent_run_id:
        return (
            "This run was itself resumed, and its checkpoints belong to run "
            f"{parent_run_id}. Resume that run instead."
        )
    return (
        "No active checkpoint is available for this run. Checkpoints are held in "
        "memory for LangChain runs only and do not survive a server restart; use "
        "'Replay with same inputs' to run from step 1."
    )


def _recorded_routing(
    run_data: dict[str, Any],
) -> tuple[ModelPack | None, str, str | None]:
    """Return the ``(model_pack, source, model_override)`` that a run used."""
    routing = (run_data.get("extra") or {}).get("routing") or {}
    raw_pack = routing.get("pack")
    pack = ModelPack.model_validate(raw_pack) if raw_pack else None
    return (
        pack,
        str(routing.get("source") or "default"),
        routing.get("requested_model_override"),
    )


def _build_resume_plan(
    run_id: str,
    run_data: dict[str, Any],
    preferred_adapter: str | None = None,
) -> RunResumePlanResponse:
    """Inspect a run log + active checkpointers and build a resume plan."""
    actual_run_id = (
        str(run_data["run_id"])
        if isinstance(run_data.get("run_id"), str) and run_data.get("run_id")
        else run_id
    )
    workflow_name = str(run_data.get("workflow_name") or "")
    raw_steps = run_data.get("steps")
    run_steps: list[dict[str, Any]] = (
        [s for s in raw_steps if isinstance(s, dict)]
        if isinstance(raw_steps, list)
        else []
    )

    failed_step_record = next(
        (s for s in run_steps if s.get("status") == StepStatus.FAILED.value),
        None,
    )
    failed_step = (
        str(failed_step_record.get("step_name"))
        if failed_step_record and failed_step_record.get("step_name")
        else None
    )
    failure_reason = (
        str(failed_step_record.get("error"))
        if failed_step_record and failed_step_record.get("error")
        else None
    )
    failed_model = (
        str(failed_step_record.get("model_used"))
        if failed_step_record and failed_step_record.get("model_used")
        else None
    )
    failed_tier = (
        _parse_step_tier(failed_step_record.get("tier")) if failed_step_record else None
    )

    model_pack, _, _ = _recorded_routing(run_data)
    workflow_def = _load_workflow_definition_optional(workflow_name)
    reused_artifacts = _extract_reused_artifacts(run_steps, None, None)
    downstream_steps = _build_downstream_steps(
        run_steps, workflow_def, failed_step, None, None
    )
    active_tiers = sorted(
        {
            step.tier
            for step in downstream_steps
            if step.tier is not None and step.tier > 0
        }
    )
    tier_routes = _resolve_active_tier_routes(active_tiers, model_pack)

    if run_data.get("status") != StepStatus.FAILED.value and failed_step is None:
        return RunResumePlanResponse(
            run_id=actual_run_id,
            workflow_name=workflow_name,
            available=False,
            reason="Only failed runs can be resumed from a failed step.",
            reused_artifacts=reused_artifacts,
            downstream_steps=downstream_steps,
            tier_routes=tier_routes,
        )

    adapter, checkpoint_state = _inspect_run_checkpoint(
        workflow_name,
        actual_run_id,
        failed_step,
        preferred_adapter=preferred_adapter,
    )
    if adapter is None:
        return RunResumePlanResponse(
            run_id=actual_run_id,
            workflow_name=workflow_name,
            available=False,
            reason=_no_checkpoint_reason(run_data),
            failed_step=failed_step,
            failure_reason=failure_reason,
            failed_model=failed_model,
            reused_artifacts=reused_artifacts,
            downstream_steps=downstream_steps,
            tier_routes=tier_routes,
        )

    reused_artifacts = _extract_reused_artifacts(run_steps, adapter, checkpoint_state)
    downstream_steps = _build_downstream_steps(
        run_steps, workflow_def, failed_step, adapter, checkpoint_state
    )
    active_tiers = sorted(
        {
            step.tier
            for step in downstream_steps
            if step.tier is not None and step.tier > 0
        }
    )
    tier_routes = _resolve_active_tier_routes(active_tiers, model_pack)
    suggested_model = (
        _suggest_fallback_model(failed_model, failed_tier, tier_routes)
        if adapter == "langchain"
        else None
    )

    return RunResumePlanResponse(
        run_id=actual_run_id,
        workflow_name=workflow_name,
        available=True,
        reason=None,
        adapter=adapter,
        failed_step=failed_step,
        failure_reason=failure_reason,
        failed_model=failed_model,
        suggested_model_override=suggested_model,
        reused_artifacts=reused_artifacts,
        downstream_steps=downstream_steps,
        tier_routes=tier_routes,
    )


@router.get(
    "/runs/{run_id}/resume-plan",
    response_model=RunResumePlanResponse,
    responses={404: {"description": "Run not found"}},
)
async def get_run_resume_plan(
    request: Request,
    run_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> RunResumePlanResponse:
    """Inspect checkpoint availability and build a failed-step resume plan."""
    _, run_data = await _resolve_and_load_run(run_id, tenant)
    plan = await asyncio.to_thread(_build_resume_plan, run_id, run_data)
    await _audit_data_accessed(
        request,
        tenant,
        "run.resume_plan",
        run_id=plan.run_id,
        metadata={"available": plan.available, "adapter": plan.adapter},
    )
    return plan


@router.post(
    "/runs/{run_id}/resume",
    response_model=RunResumeResponse,
    responses={
        400: {"description": "Bad Request"},
        404: {"description": "Run not found"},
        409: {"description": "Checkpoint unavailable or run id conflict"},
        422: {"description": "Invalid resume parameters"},
        503: {"description": "Service Unavailable"},
    },
)
async def resume_run(
    run_id: str,
    http_request: Request,
    body: RunResumeRequest | None = None,
    *,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> RunResumeResponse:
    """Resume a failed workflow run from its latest active checkpoint.

    The resumed run keeps the model pack and model override of the original run
    unless the request names another override.
    """
    from ..audit_log import audit_request_event
    from ..execution import _resume_and_log, claim_resume, release_resume

    options = body or RunResumeRequest()
    _, run_data = await _resolve_and_load_run(run_id, tenant)

    captured_inputs = (
        dict(run_data["inputs"]) if isinstance(run_data.get("inputs"), dict) else {}
    )
    await _sanitize_resume_payload(
        {
            "run_id": run_id,
            "model_override": options.model_override,
            "adapter": options.adapter,
            "inputs": captured_inputs,
        },
        http_request.app.state,
    )

    plan = await asyncio.to_thread(
        _build_resume_plan, run_id, run_data, options.adapter
    )
    if not plan.available or not plan.adapter:
        raise HTTPException(
            status_code=409,
            detail=plan.reason or "No active checkpoint is available for this run.",
        )

    if options.model_override is not None and plan.adapter != "langchain":
        raise HTTPException(
            status_code=422,
            detail="model_override requires the langchain adapter",
        )
    model_pack, model_pack_source, recorded_override = _recorded_routing(run_data)
    model_override = options.model_override
    if model_override is None and plan.adapter == "langchain":
        model_override = recorded_override

    resumed_run_id = f"{plan.workflow_name}-{uuid.uuid4().hex[:8]}"
    if not websocket.manager.bind_run_tenant(resumed_run_id, tenant.tenant_id):
        raise HTTPException(
            status_code=409,
            detail=f"Run id already in use: {resumed_run_id}",
        )
    if not claim_resume(plan.run_id):
        raise HTTPException(
            status_code=409,
            detail=f"Run {plan.run_id} is already being resumed.",
        )

    task = run_registry.submit(
        resumed_run_id,
        tenant.tenant_id,
        _resume_and_log(
            plan.workflow_name,
            resumed_run_id,
            plan.run_id,
            captured_inputs,
            adapter_name=plan.adapter,
            tenant_id=tenant.tenant_id,
            model_override=model_override,
            model_pack=model_pack,
            model_pack_source=model_pack_source,
            resumed_from_step=plan.failed_step,
        ),
    )
    # A callback also runs when the task is stopped before it starts.
    task.add_done_callback(lambda _task: release_resume(plan.run_id))

    await audit_request_event(
        http_request,
        "workflow.run_resumed",
        outcome="success",
        target={"workflow": plan.workflow_name, "parent_run_id": plan.run_id},
        run_id=resumed_run_id,
        tenant_id=tenant.tenant_id,
        metadata={
            "adapter": plan.adapter,
            "parent_run_id": plan.run_id,
            "failed_step": plan.failed_step,
            "model_override": model_override,
            "tenant_source": tenant.source,
        },
    )
    return RunResumeResponse(
        run_id=resumed_run_id,
        parent_run_id=plan.run_id,
        status=StepStatus.PENDING,
    )


_NON_SERIALIZABLE_REPR_RE = re.compile(
    r"<(?:[A-Za-z_][\w.]*\s+object\s+at\s+0x[0-9a-fA-F]+|_io\.[\w.]+|function\s+[\w.<>]+|module\s+'[^']+')[^>]*>"
)


def _contains_non_serializable_sentinel(value: Any) -> str | None:
    """Return a short marker if *value* contains a non-serializable runtime repr."""

    def _scan(node: Any) -> str | None:
        if isinstance(node, str):
            match = _NON_SERIALIZABLE_REPR_RE.search(node)
            if match:
                return match.group(0)[:80]
            return None
        if isinstance(node, Mapping):
            if node.get("__non_serializable__") or (
                node.get("__type__") == "non_serializable"
            ):
                return str(
                    node.get("__non_serializable__")
                    or node.get("type")
                    or "non_serializable"
                )[:80]
            for item in node.values():
                found = _scan(item)
                if found is not None:
                    return found
            return None
        if isinstance(node, list):
            for item in node:
                found = _scan(item)
                if found is not None:
                    return found
        return None

    return _scan(value)


def _collect_live_checkpoint_history(
    workflow_name: str,
    thread_id: str,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any] | None]:
    """Query LangGraph checkpoint history and native CheckpointStore for *thread_id*.

    Returns ``(lg_snapshots_by_next_step, native_checkpoint_state)``.
    """
    lg_by_step: dict[str, dict[str, Any]] = {}
    if _LANGCHAIN_AVAILABLE and workflow_name:
        try:
            from ..execution import _get_lc_runner

            history = _get_lc_runner().get_checkpoint_history(
                workflow_name, thread_id=thread_id, limit=50
            )
            for snapshot in history or []:
                if not isinstance(snapshot, Mapping):
                    continue
                next_steps = snapshot.get("next") or []
                for next_step in next_steps:
                    name = str(next_step)
                    if name and name not in lg_by_step:
                        lg_by_step[name] = dict(snapshot)
        except Exception:
            logger.debug(
                "LangGraph checkpoint history unavailable for thread_id=%s",
                thread_id,
                exc_info=True,
            )

    native_state: dict[str, Any] | None = None
    try:
        from ...adapters.registry import get_registry

        native_engine = get_registry().get_adapter("native")
        getter = getattr(native_engine, "get_checkpoint_state", None)
        raw_native = getter(None, thread_id=thread_id) if callable(getter) else None
        if isinstance(raw_native, Mapping) and len(raw_native) > 0:
            native_state = dict(raw_native)
    except Exception:
        logger.debug(
            "Native checkpoint lookup unavailable for thread_id=%s",
            thread_id,
            exc_info=True,
        )

    return lg_by_step, native_state


def _build_fork_dag_maps(
    run_steps: list[dict[str, Any]],
    cfg_steps: list[Any],
) -> tuple[
    dict[str, list[str]] | None,
    dict[str, list[str]] | None,
    list[str] | None,
    set[str],
]:
    """Precompute request-scoped DAG maps and succeeded step names."""
    succeeded_names: set[str] = {
        str(s.get("step_name"))
        for s in run_steps
        if isinstance(s, Mapping)
        and s.get("status") == StepStatus.SUCCESS.value
        and s.get("step_name")
    }
    if not cfg_steps:
        return None, None, None, succeeded_names

    ordered_names = [
        str(getattr(s, "name", "")) for s in cfg_steps if getattr(s, "name", None)
    ]
    deps_map: dict[str, list[str]] = {}
    dependents: dict[str, list[str]] = {name: [] for name in ordered_names}
    for s in cfg_steps:
        name = str(getattr(s, "name", ""))
        if not name:
            continue
        deps = [str(d) for d in (getattr(s, "depends_on", None) or [])]
        deps_map[name] = deps
        for dep in deps:
            dependents.setdefault(dep, []).append(name)

    return deps_map, dependents, ordered_names, succeeded_names


def _upstream_ancestors(
    step_name: str,
    run_steps: list[dict[str, Any]],
    workflow_def: Any,
    *,
    deps_map: Mapping[str, list[str]] | None = None,
    ordered_names: list[str] | None = None,
) -> list[str]:
    """Return ordered upstream dependency step names required before *step_name*."""
    if deps_map is None:
        cfg_steps = (
            list(workflow_def.steps)
            if workflow_def is not None and getattr(workflow_def, "steps", None)
            else []
        )
        if cfg_steps:
            deps_map = {
                str(getattr(s, "name", "")): [
                    str(d) for d in (getattr(s, "depends_on", None) or [])
                ]
                for s in cfg_steps
                if getattr(s, "name", None)
            }
            if ordered_names is None:
                ordered_names = [
                    str(getattr(s, "name", ""))
                    for s in cfg_steps
                    if getattr(s, "name", None)
                ]

    if deps_map is not None:
        ancestors: set[str] = set()
        stack = list(deps_map.get(step_name, []))
        while stack:
            dep = stack.pop()
            if dep in ancestors:
                continue
            ancestors.add(dep)
            stack.extend(deps_map.get(dep, []))
        names = ordered_names if ordered_names is not None else list(deps_map)
        return [name for name in names if name in ancestors]

    # Sequential fallback when workflow YAML is unavailable.
    preceding: list[str] = []
    for step in run_steps:
        name = str(step.get("step_name") or "")
        if name == step_name:
            break
        if name:
            preceding.append(name)
    return preceding


def _evaluate_step_forkability(
    step_name: str,
    *,
    ancestors: list[str],
    step_by_name: dict[str, dict[str, Any]],
    has_live_snapshot: bool,
    sentinel_cache: dict[str, str | None] | None = None,
) -> tuple[bool, str | None]:
    """Return ``(forkable, non_forkable_reason)`` for *step_name*."""
    if has_live_snapshot:
        return True, None

    target_entry = step_by_name.get(step_name) or {}
    target_meta = target_entry.get("metadata")
    if isinstance(target_meta, Mapping) and target_meta.get("requires_live_runtime"):
        return (
            False,
            f"Step '{step_name}' requires non-serializable live runtime objects "
            "absent from the persisted run log.",
        )

    for dep in ancestors:
        dep_entry = step_by_name.get(dep)
        if dep_entry is None:
            return (
                False,
                f"Upstream step '{dep}' has no recorded output in the run log.",
            )
        dep_status = str(dep_entry.get("status") or "unknown")
        if dep_status != StepStatus.SUCCESS.value:
            return (
                False,
                f"Upstream step '{dep}' did not complete successfully "
                f"(status: {dep_status}); fork from '{dep}' or earlier instead.",
            )
        dep_meta = dep_entry.get("metadata")
        if isinstance(dep_meta, Mapping) and (
            dep_meta.get("non_serializable")
            or dep_meta.get("requires_live_runtime")
            or dep_meta.get("non_serializable_outputs")
        ):
            return (
                False,
                f"Upstream step '{dep}' depends on non-serializable runtime "
                "objects absent from the persisted run log.",
            )
        if sentinel_cache is not None:
            if dep not in sentinel_cache:
                sentinel_cache[dep] = _contains_non_serializable_sentinel(
                    dep_entry.get("output")
                )
            sentinel = sentinel_cache[dep]
        else:
            sentinel = _contains_non_serializable_sentinel(dep_entry.get("output"))
        if sentinel is not None:
            return (
                False,
                f"Upstream step '{dep}' output contains non-serializable runtime "
                f"object ({sentinel}) absent from the persisted run log.",
            )

    return True, None


@dataclass(frozen=True)
class _ForkStepValidation:
    """Single-step validation and partition metadata for ``POST /runs/{run_id}/fork``."""

    actual_run_id: str
    workflow_name: str
    workflow_def: Any
    step_exists: bool
    forkable: bool
    non_forkable_reason: str | None
    source: Literal["live_checkpoint", "native_checkpoint", "run_log"]
    live_snapshot: dict[str, Any] | None
    step_partition: tuple[list[str], list[str]] | None


def _validate_fork_step(
    run_id: str,
    run_data: dict[str, Any],
    from_step: str,
) -> _ForkStepValidation:
    """Validate forkability and compute the step partition for a single *from_step*."""
    from ..execution import compute_fork_step_partition

    actual_run_id = (
        str(run_data["run_id"])
        if isinstance(run_data.get("run_id"), str) and run_data.get("run_id")
        else run_id
    )
    workflow_name = str(run_data.get("workflow_name") or "")
    raw_steps = run_data.get("steps")
    run_steps: list[dict[str, Any]] = (
        [s for s in raw_steps if isinstance(s, dict)]
        if isinstance(raw_steps, list)
        else []
    )
    step_by_name: dict[str, dict[str, Any]] = {
        str(s.get("step_name")): s for s in run_steps if s.get("step_name")
    }

    workflow_def = _load_workflow_definition_optional(workflow_name)
    cfg_steps = (
        list(workflow_def.steps)
        if workflow_def is not None and getattr(workflow_def, "steps", None)
        else []
    )
    deps_map, dependents, cfg_ordered_names, succeeded_names = _build_fork_dag_maps(
        run_steps, cfg_steps
    )

    known_steps: set[str] = set(step_by_name)
    if cfg_ordered_names:
        known_steps.update(cfg_ordered_names)

    if from_step not in known_steps:
        return _ForkStepValidation(
            actual_run_id=actual_run_id,
            workflow_name=workflow_name,
            workflow_def=workflow_def,
            step_exists=False,
            forkable=False,
            non_forkable_reason=None,
            source="run_log",
            live_snapshot=None,
            step_partition=None,
        )

    lg_by_step, native_state = _collect_live_checkpoint_history(
        workflow_name, actual_run_id
    )
    live_snapshot = lg_by_step.get(from_step)
    ancestors = _upstream_ancestors(
        from_step,
        run_steps,
        workflow_def,
        deps_map=deps_map,
        ordered_names=cfg_ordered_names,
    )
    native_covers_ancestors = bool(
        native_state is not None
        and ancestors
        and all(
            isinstance(native_state.get(dep), Mapping)
            and native_state[dep].get("status") == StepStatus.SUCCESS.value
            for dep in ancestors
        )
    )

    source: Literal["live_checkpoint", "native_checkpoint", "run_log"]
    if live_snapshot is not None:
        source = "live_checkpoint"
    elif native_covers_ancestors:
        source = "native_checkpoint"
    else:
        source = "run_log"

    forkable, reason = _evaluate_step_forkability(
        from_step,
        ancestors=ancestors,
        step_by_name=step_by_name,
        has_live_snapshot=live_snapshot is not None,
    )
    step_partition: tuple[list[str], list[str]] | None = None
    if forkable:
        step_partition = compute_fork_step_partition(
            run_steps,
            workflow_def,
            from_step,
            succeeded_names=succeeded_names,
            ordered_names=cfg_ordered_names,
            dependents=dependents,
        )

    return _ForkStepValidation(
        actual_run_id=actual_run_id,
        workflow_name=workflow_name,
        workflow_def=workflow_def,
        step_exists=True,
        forkable=forkable,
        non_forkable_reason=reason,
        source=source,
        live_snapshot=live_snapshot,
        step_partition=step_partition,
    )


def _build_run_checkpoints(
    run_id: str,
    run_data: dict[str, Any],
    run_log_path: Path | None,
    *,
    include_snapshots: bool = True,
    check_files: bool = True,
) -> tuple[RunCheckpointsResponse, dict[str, dict[str, Any]], dict[str, Any] | None]:
    """Assemble unified checkpoint and forkability metadata for all steps of a run."""
    from ..execution import compute_fork_step_partition, detect_run_changed_files

    actual_run_id = (
        str(run_data["run_id"])
        if isinstance(run_data.get("run_id"), str) and run_data.get("run_id")
        else run_id
    )
    workflow_name = str(run_data.get("workflow_name") or "")
    raw_steps = run_data.get("steps")
    run_steps: list[dict[str, Any]] = (
        [s for s in raw_steps if isinstance(s, dict)]
        if isinstance(raw_steps, list)
        else []
    )
    step_by_name: dict[str, dict[str, Any]] = {
        str(s.get("step_name")): s for s in run_steps if s.get("step_name")
    }
    captured_inputs = (
        dict(run_data["inputs"])
        if include_snapshots and isinstance(run_data.get("inputs"), Mapping)
        else {}
    )

    workflow_def = _load_workflow_definition_optional(workflow_name)
    lg_by_step, native_state = _collect_live_checkpoint_history(
        workflow_name, actual_run_id
    )

    cfg_steps = (
        list(workflow_def.steps)
        if workflow_def is not None and getattr(workflow_def, "steps", None)
        else []
    )
    cfg_step_by_name: dict[str, Any] = {
        str(getattr(s, "name", "")): s for s in cfg_steps if getattr(s, "name", None)
    }

    deps_map, dependents, cfg_ordered_names, succeeded_names = _build_fork_dag_maps(
        run_steps, cfg_steps
    )
    step_artifact_keys: list[tuple[str, list[str]]] = []
    for step in run_steps:
        if step.get("status") != StepStatus.SUCCESS.value:
            continue
        s_name = str(step.get("step_name") or "")
        if not s_name:
            continue
        output = step.get("output")
        if isinstance(output, Mapping) and output:
            keys = [key_str for key in output if (key_str := str(key))]
        else:
            keys = [f"{s_name}_output"]
        step_artifact_keys.append((s_name, keys))

    ordered_step_names: list[str] = []
    seen_ordered: set[str] = set()
    for s in cfg_steps:
        name = str(getattr(s, "name", ""))
        if name and name not in seen_ordered:
            seen_ordered.add(name)
            ordered_step_names.append(name)
    for s in run_steps:
        name = str(s.get("step_name") or "")
        if name and name not in seen_ordered:
            seen_ordered.add(name)
            ordered_step_names.append(name)

    checkpoint_steps: list[CheckpointStepInfo] = []
    all_tiers: set[int] = set()
    sentinel_cache: dict[str, str | None] = {}
    for idx, step_name in enumerate(ordered_step_names):
        log_entry = step_by_name.get(step_name) or {}
        cfg_step = cfg_step_by_name.get(step_name)

        live_snapshot = lg_by_step.get(step_name)
        ancestors = _upstream_ancestors(
            step_name,
            run_steps,
            workflow_def,
            deps_map=deps_map,
            ordered_names=cfg_ordered_names,
        )
        native_covers_ancestors = bool(
            native_state is not None
            and ancestors
            and all(
                isinstance(native_state.get(dep), Mapping)
                and native_state[dep].get("status") == StepStatus.SUCCESS.value
                for dep in ancestors
            )
        )

        source: Literal["live_checkpoint", "native_checkpoint", "run_log"]
        checkpoint_id: str | None = None
        if live_snapshot is not None:
            source = "live_checkpoint"
            raw_cp_id = live_snapshot.get("checkpoint_id")
            checkpoint_id = str(raw_cp_id) if raw_cp_id else None
        elif native_covers_ancestors:
            source = "native_checkpoint"
        else:
            source = "run_log"

        forkable, reason = _evaluate_step_forkability(
            step_name,
            ancestors=ancestors,
            step_by_name=step_by_name,
            has_live_snapshot=live_snapshot is not None,
            sentinel_cache=sentinel_cache,
        )

        reused_names, downstream_names = compute_fork_step_partition(
            run_steps,
            workflow_def,
            step_name,
            succeeded_names=succeeded_names,
            ordered_names=cfg_ordered_names,
            dependents=dependents,
        )
        reused_set = set(reused_names)
        reused_artifacts: list[str] = []
        seen_artifacts: set[str] = set()
        for art_step_name, art_keys in step_artifact_keys:
            if art_step_name not in reused_set:
                continue
            for art_key in art_keys:
                if art_key not in seen_artifacts:
                    seen_artifacts.add(art_key)
                    reused_artifacts.append(art_key)

        downstream_plan: list[ResumePlanStep] = []
        for ds_name in downstream_names:
            ds_cfg = cfg_step_by_name.get(ds_name)
            ds_log = step_by_name.get(ds_name) or {}
            tier = _parse_step_tier(
                getattr(ds_cfg, "tier", None) if ds_cfg is not None else None
            )
            if tier is None:
                tier = _parse_step_tier(ds_log.get("tier"))
            if tier is not None and tier > 0:
                all_tiers.add(tier)
            downstream_plan.append(ResumePlanStep(step_name=ds_name, tier=tier))

        step_tier = _parse_step_tier(log_entry.get("tier"))
        if step_tier is None and cfg_step is not None:
            step_tier = _parse_step_tier(getattr(cfg_step, "tier", None))
        if step_tier is not None and step_tier > 0:
            all_tiers.add(step_tier)

        inputs_snapshot: dict[str, Any]
        if include_snapshots:
            raw_input = log_entry.get("input")
            inputs_snapshot = dict(raw_input) if isinstance(raw_input, Mapping) else {}
            if not inputs_snapshot and idx == 0 and captured_inputs:
                inputs_snapshot = dict(captured_inputs)
        else:
            inputs_snapshot = {}

        duration_raw = log_entry.get("duration_ms")
        duration_ms = (
            float(duration_raw)
            if isinstance(duration_raw, (int, float))
            and not isinstance(duration_raw, bool)
            else None
        )

        checkpoint_steps.append(
            CheckpointStepInfo(
                step_name=step_name,
                status=str(log_entry.get("status") or "pending"),
                tier=step_tier,
                duration_ms=duration_ms,
                model_used=(
                    str(log_entry.get("model_used"))
                    if log_entry.get("model_used")
                    else None
                ),
                forkable=forkable,
                non_forkable_reason=reason,
                source=source,
                checkpoint_id=checkpoint_id,
                reused_artifacts=reused_artifacts,
                downstream_steps=downstream_plan,
                inputs_snapshot=inputs_snapshot,
            )
        )

    if check_files:
        changed_files, changed_files_notice = detect_run_changed_files(
            run_log_path, run_data
        )
    else:
        changed_files = []
        changed_files_notice = ""
    model_pack, _, _ = _recorded_routing(run_data)
    tier_routes = _resolve_active_tier_routes(sorted(all_tiers), model_pack)
    has_live = bool(lg_by_step or native_state)
    default_source: Literal["live_checkpoint", "native_checkpoint", "run_log"] = (
        "live_checkpoint"
        if lg_by_step
        else ("native_checkpoint" if native_state else "run_log")
    )

    response = RunCheckpointsResponse(
        run_id=actual_run_id,
        workflow_name=workflow_name,
        status=str(run_data.get("status")) if run_data.get("status") else None,
        has_live_checkpoint=has_live,
        default_source=default_source,
        changed_files=changed_files,
        changed_files_notice=changed_files_notice,
        steps=checkpoint_steps,
        tier_routes=tier_routes,
    )
    return response, lg_by_step, native_state


@router.get(
    "/runs/{run_id}/checkpoints",
    response_model=RunCheckpointsResponse,
    responses={404: {"description": "Run not found"}},
)
async def get_run_checkpoints(
    request: Request,
    run_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
    include_snapshots: bool = True,
    check_files: bool = True,
) -> RunCheckpointsResponse:
    """List every step of a run with live checkpoint and run-log forkability."""
    path, run_data = await _resolve_and_load_run(run_id, tenant)
    checkpoints, _, _ = await asyncio.to_thread(
        _build_run_checkpoints,
        run_id,
        run_data,
        path,
        include_snapshots=include_snapshots,
        check_files=check_files,
    )
    await _audit_data_accessed(
        request,
        tenant,
        "run.checkpoints",
        run_id=checkpoints.run_id,
        metadata={
            "has_live_checkpoint": checkpoints.has_live_checkpoint,
            "step_count": len(checkpoints.steps),
            "changed_files_count": len(checkpoints.changed_files),
        },
    )
    return checkpoints


@router.post(
    "/runs/{run_id}/fork",
    response_model=RunForkResponse,
    responses={
        400: {"description": "Bad Request"},
        404: {"description": "Run not found"},
        409: {"description": "Run id conflict"},
        422: {"description": "Invalid fork parameters or non-forkable step"},
        503: {"description": "Service Unavailable"},
    },
)
async def fork_run(
    run_id: str,
    body: RunForkRequest,
    http_request: Request,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> RunForkResponse:
    """Fork a historical run from an arbitrary step without mutating the parent.

    Rehydrates upstream step outputs from a live checkpoint (when available and
    ``use_live_checkpoint=True``) or directly from the persisted run JSON log,
    merges optional ``input_overrides`` through the same sanitization and
    schema validation as ``POST /api/run``, and streams execution on a fresh
    ``run_id`` / WebSocket channel.
    """
    from ...workflow_contract import validate_workflow_inputs
    from ..audit_log import audit_request_event
    from ..execution import (
        _fork_and_log,
        detect_run_changed_files,
        rehydrate_fork_state,
    )

    path, run_data = await _resolve_and_load_run(run_id, tenant)

    captured_inputs = (
        dict(run_data["inputs"]) if isinstance(run_data.get("inputs"), Mapping) else {}
    )
    overrides = dict(body.input_overrides or {})
    merged_inputs = {**captured_inputs, **overrides}

    await _sanitize_resume_payload(
        {
            "run_id": run_id,
            "from_step": body.from_step,
            "model_override": body.model_override,
            "adapter": body.adapter,
            "inputs": merged_inputs,
            "input_overrides": overrides,
        },
        http_request.app.state,
    )

    validation = await asyncio.to_thread(
        _validate_fork_step, run_id, run_data, body.from_step
    )
    workflow_name = validation.workflow_name
    workflow_def = validation.workflow_def

    if workflow_def is not None:
        try:
            validated = validate_workflow_inputs(workflow_def, merged_inputs)
            merged_inputs = {**merged_inputs, **validated}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    reject_files_outside_base(workflow_def, merged_inputs)

    if not validation.step_exists:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown step '{body.from_step}' for workflow '{workflow_name}'",
        )
    if not validation.forkable:
        raise HTTPException(
            status_code=422,
            detail=validation.non_forkable_reason
            or f"Step '{body.from_step}' is not forkable.",
        )

    adapter_name = body.adapter or "langchain"
    if adapter_name not in {"langchain", "native"}:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported adapter for fork: {adapter_name}",
        )
    if body.model_override is not None and adapter_name != "langchain":
        raise HTTPException(
            status_code=422,
            detail="model_override requires the langchain adapter",
        )

    rehydrated_from: Literal["live_checkpoint", "native_checkpoint", "run_log"] = (
        "run_log"
    )
    live_values: Mapping[str, Any] | None = None
    if body.use_live_checkpoint and validation.source == "live_checkpoint":
        snapshot = validation.live_snapshot
        if snapshot is not None and isinstance(snapshot.get("values"), Mapping):
            rehydrated_from = "live_checkpoint"
            live_values = snapshot["values"]
    elif body.use_live_checkpoint and validation.source == "native_checkpoint":
        rehydrated_from = "native_checkpoint"

    model_pack, model_pack_source, recorded_override = _recorded_routing(run_data)
    model_override = body.model_override
    if model_override is None and adapter_name == "langchain":
        model_override = recorded_override

    fork_run_id = f"{workflow_name}-{uuid.uuid4().hex[:8]}"
    if not websocket.manager.bind_run_tenant(fork_run_id, tenant.tenant_id):
        raise HTTPException(
            status_code=409,
            detail=f"Run id already in use: {fork_run_id}",
        )

    changed_files_result = await asyncio.to_thread(
        detect_run_changed_files, path, run_data
    )
    rehydrated = await asyncio.to_thread(
        rehydrate_fork_state,
        run_data,
        workflow_cfg=workflow_def,
        from_step=body.from_step,
        fork_run_id=fork_run_id,
        run_log_path=path,
        live_checkpoint_values=live_values,
        rehydrated_from=rehydrated_from,
        input_overrides=overrides,
        step_partition=validation.step_partition,
        changed_files_result=changed_files_result,
    )
    rehydrated.merged_inputs = merged_inputs

    run_registry.submit(
        fork_run_id,
        tenant.tenant_id,
        _fork_and_log(
            workflow_name,
            fork_run_id,
            validation.actual_run_id,
            body.from_step,
            rehydrated,
            workflow_cfg=workflow_def,
            adapter_name=adapter_name,
            tenant_id=tenant.tenant_id,
            model_override=model_override,
            model_pack=model_pack,
            model_pack_source=model_pack_source,
        ),
    )

    await audit_request_event(
        http_request,
        "workflow.run_forked",
        outcome="success",
        target={
            "workflow": workflow_name,
            "forked_from_run": validation.actual_run_id,
            "forked_from_step": body.from_step,
        },
        run_id=fork_run_id,
        tenant_id=tenant.tenant_id,
        metadata={
            "adapter": adapter_name,
            "forked_from_run": validation.actual_run_id,
            "forked_from_step": body.from_step,
            "rehydrated_from": rehydrated_from,
            "model_override": model_override,
            "has_input_overrides": bool(overrides),
            "changed_files_count": len(rehydrated.changed_files),
            "tenant_source": tenant.source,
        },
    )

    return RunForkResponse(
        run_id=fork_run_id,
        parent_run_id=validation.actual_run_id,
        forked_from_run=validation.actual_run_id,
        forked_from_step=body.from_step,
        rehydrated_from=rehydrated_from,
        status=StepStatus.PENDING,
        changed_files=rehydrated.changed_files,
        changed_files_notice=rehydrated.changed_files_notice,
    )


@router.post(
    "/runs/{run_id}/cancel",
    response_model=RunCancelResponse,
    status_code=202,
    responses={
        200: {"description": "Run already cancelled"},
        202: {"description": "Cancellation accepted"},
        404: {"description": "Run not found"},
        409: {"description": "Run already finished with a terminal status"},
    },
)
async def cancel_run(
    request: Request,
    response: Response,
    run_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> RunCancelResponse:
    """Cooperatively cancel an active workflow run owned by the caller's tenant.

    Returns:
        - ``202`` when cancellation is newly accepted for an active run.
        - ``200`` when the run is already cancelling or already cancelled.
        - ``409`` when the run already finished with another terminal status.
        - ``404`` when the run is unknown or owned by a different tenant.
    """
    outcome = await _cancel_single_run(request, run_id, tenant)
    if outcome.status == "accepted":
        response.status_code = 202
        return RunCancelResponse(
            run_id=run_id,
            status=StepStatus.CANCELLED,
            message="Cancellation requested",
        )
    if outcome.status == "already_cancelled":
        response.status_code = 200
        return RunCancelResponse(
            run_id=run_id,
            status=StepStatus.CANCELLED,
            message="Run already cancelled",
        )
    if outcome.status == "not_found":
        raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
    raise HTTPException(
        status_code=409,
        detail=f"Run '{run_id}' already finished with status '{outcome.persisted_status}'",
    )


def _get_active_approval_queue(request: Request) -> ApprovalQueue | None:
    """Resolve the active ApprovalQueue from app.state or the global provider."""
    app_state = getattr(getattr(request, "app", None), "state", None)
    queue = getattr(app_state, "approval_queue", None)
    if isinstance(queue, ApprovalQueue):
        return queue
    provider = get_approval_provider()
    if isinstance(provider, ApprovalQueue):
        return provider
    return None


async def _ensure_run_accessible_no_pool(run_id: str, tenant: TenantContext) -> None:
    """Verify *tenant* owns *run_id* without using the shared worker thread pool.

    Approval routes must never block on ``asyncio.to_thread`` because waiting
    LangGraph steps can occupy the default thread pool (ADR-067). Active runs
    return immediately from memory; persisted-run lookups run on the dedicated
    server I/O thread pool.
    """
    owner = websocket.manager._run_tenants.get(run_id)
    if owner is not None:
        if owner != tenant.tenant_id:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        return
    # Not an active in-memory run: check persisted run records for this tenant
    # on the dedicated I/O pool (never the default asyncio.to_thread pool).
    tenant_logger = _tenant_run_logger(tenant)
    resolved = await run_blocking_io(tenant_logger.resolve_run_path, run_id)
    if resolved is None:
        raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")


def _approval_caller_actor(request: Request, tenant: TenantContext) -> dict[str, Any]:
    """Identify the caller for approval decision audit records.

    OIDC-authenticated callers carry a concrete subject; shared API key callers
    record that the API key was used (ADR-067).
    """
    if tenant.actor_subject:
        return {
            "type": "oidc_user",
            "subject": tenant.actor_subject,
            "auth_method": "oidc",
        }
    headers = getattr(request, "headers", None)
    has_key = bool(
        headers is not None
        and (headers.get("authorization") or headers.get("x-api-key"))
    )
    if has_key:
        return {"type": "api_key", "auth_method": "api_key"}
    return {"type": "anonymous", "auth_method": "none"}


@router.get(
    "/runs/{run_id}/approvals",
    response_model=ApprovalListResponse,
    responses={404: {"description": "Run not found"}},
)
async def list_run_approvals(
    request: Request,
    run_id: str,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> ApprovalListResponse:
    """List pending tool-call approval requests for a live workflow run."""
    await _ensure_run_accessible_no_pool(run_id, tenant)
    queue = _get_active_approval_queue(request)
    items = queue.list_pending(run_id) if queue is not None else []
    return ApprovalListResponse(
        run_id=run_id,
        approvals=[PendingApprovalItem.model_validate(item) for item in items],
    )


@router.post(
    "/runs/{run_id}/approvals/{approval_id}",
    response_model=ApprovalDecisionResponse,
    responses={
        404: {"description": "Run or approval request not found"},
        409: {"description": "Approval request already decided or timed out"},
    },
)
async def decide_run_approval(
    request: Request,
    run_id: str,
    approval_id: str,
    body: ApprovalDecisionRequest,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> ApprovalDecisionResponse:
    """Approve or deny a waiting tool call for a live workflow run."""
    await _ensure_run_accessible_no_pool(run_id, tenant)
    queue = _get_active_approval_queue(request)
    if queue is None:
        raise HTTPException(
            status_code=404,
            detail=f"Approval request not found: {approval_id}",
        )

    decision_enum = ApprovalDecision(body.decision)
    result = queue.decide(run_id, approval_id, decision_enum)

    if result.status == "not_found":
        raise HTTPException(
            status_code=404,
            detail=f"Approval request not found: {approval_id}",
        )

    if result.status == "conflict":
        raise HTTPException(
            status_code=409,
            detail={
                "message": (
                    f"Approval request {approval_id} is no longer pending "
                    f"(resolved as {result.reason})."
                ),
                "approval_id": approval_id,
                "status": result.reason,
                "tool_name": result.tool_name,
            },
        )

    from ..audit_log import audit_request_event

    await audit_request_event(
        request,
        "approval.decided",
        outcome="success" if decision_enum is ApprovalDecision.APPROVED else "denied",
        actor=_approval_caller_actor(request, tenant),
        target={
            "type": "tool.approval",
            "approval_id": approval_id,
            "tool_name": result.tool_name,
            "step_name": result.step_name,
        },
        run_id=run_id,
        tenant_id=tenant.tenant_id,
        metadata={
            "decision": body.decision,
            "tool_name": result.tool_name,
            "step_name": result.step_name,
            "tenant_source": tenant.source,
        },
    )

    return ApprovalDecisionResponse(
        approval_id=approval_id,
        run_id=run_id,
        tool_name=result.tool_name,
        step_name=result.step_name,
        decision=body.decision,
    )
