"""Run history routes for the Agentic Workflows V2 server.

Provides:

* ``GET /api/runs`` -- list past runs with summary metadata.
* ``GET /api/runs/summary`` -- aggregate statistics across runs.
* ``GET /api/runs/{filename}`` -- full run detail with step data.
* ``GET /api/runs/{run_id}/stream`` -- SSE event stream for a running workflow.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated, Any

import yaml
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from ...core.tenant import TenantContext, get_tenant_context
from ...governance.approval import ApprovalDecision, get_approval_provider
from ...models.model_utils import resolve_model_override
from ...utils.path_safety import is_within_base

# LangChain imports — optional at the package level.
try:
    from ...langchain import load_workflow_config

    _LANGCHAIN_AVAILABLE = True
except ImportError:
    _LANGCHAIN_AVAILABLE = False
from ...workflows.run_logger import RunLogger, run_record_to_workflow_result
from .. import websocket
from ..approval_queue import ApprovalQueue
from ..models import (
    ApprovalDecisionRequest,
    ApprovalDecisionResponse,
    ApprovalListResponse,
    PendingApprovalItem,
    RunEvaluationDetail,
    RunEvaluationDetailResponse,
    RunReEvaluationRequest,
    RunsSummaryResponse,
    RunSummaryModel,
)
from ..models_settings import (
    EvalCandidateSummary,
    EvalComparisonRequest,
    EvalComparisonResponse,
    build_criteria_deltas,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["workflows"])
run_logger = RunLogger()
_MAX_RUNS_LIMIT = 500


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


@router.get("/runs", response_model=list[RunSummaryModel])
async def list_runs(
    request: Request,
    workflow: str | None = None,
    limit: Annotated[int, Query(ge=1, le=_MAX_RUNS_LIMIT)] = 50,
    *,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> list[dict[str, Any]]:
    """List past workflow runs with summary data."""
    tenant_logger = _tenant_run_logger(tenant)
    results = tenant_logger.list_run_summaries(workflow_name=workflow, limit=limit)
    run_ids = [
        item["run_id"] for item in results if isinstance(item.get("run_id"), str)
    ]
    await _audit_data_accessed(
        request,
        tenant,
        "run.list",
        metadata={
            "count": len(results),
            "run_ids": run_ids,
            "limit": limit,
            "workflow": workflow,
        },
    )
    return results


@router.get("/runs/summary", response_model=RunsSummaryResponse)
async def runs_summary(
    workflow: str | None = None,
    *,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> dict[str, Any]:
    """Aggregate stats across runs."""
    return _tenant_run_logger(tenant).summary(workflow_name=workflow)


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
    tenant_logger = _tenant_run_logger(tenant)
    run_data = tenant_logger.load_run(_resolve_run_or_404(filename, tenant))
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

    _infer_missing_models(run_data, filename)

    return run_data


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
    tenant_logger = _tenant_run_logger(tenant)
    run_data = tenant_logger.load_run(_resolve_run_or_404(filename, tenant))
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
    path = _resolve_run_or_404(filename, tenant)
    run_data = tenant_logger.load_run(path)

    try:
        result = run_record_to_workflow_result(run_data)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Run log cannot be replayed for evaluation: {exc}",
        ) from exc

    options = body or RunReEvaluationRequest()
    workflow_def = _load_workflow_definition_optional(run_data.get("workflow_name"))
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

    tenant_logger.annotate_run(path, evaluation=scored)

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
    judge = LLMJudge(model=judge_model) if judge_model else LLMJudge()

    # Judge scoring is synchronous and may call an LLM — keep it off the
    # event loop.
    run_data_a, scored_a, filename_a = await asyncio.to_thread(
        _score_run_candidate, "A", body.run_a, tenant, body, judge
    )
    run_data_b, scored_b, filename_b = await asyncio.to_thread(
        _score_run_candidate, "B", body.run_b, tenant, body, judge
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
    if not await asyncio.to_thread(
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


def _ensure_run_accessible_no_pool(run_id: str, tenant: TenantContext) -> None:
    """Verify *tenant* owns *run_id* without using the shared worker thread pool.

    Approval routes must never block on ``asyncio.to_thread`` because waiting
    LangGraph steps can occupy the default thread pool (ADR-067).
    """
    owner = websocket.manager._run_tenants.get(run_id)
    if owner is not None:
        if owner != tenant.tenant_id:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        return
    # Not an active in-memory run: check persisted run records for this tenant.
    tenant_logger = _tenant_run_logger(tenant)
    if tenant_logger.resolve_run_path(run_id) is None:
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
    _ensure_run_accessible_no_pool(run_id, tenant)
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
    _ensure_run_accessible_no_pool(run_id, tenant)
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
