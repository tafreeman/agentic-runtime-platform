"""Evaluation dataset listing, rubric discovery, and preview routes.

Provides:

* ``GET /api/eval/datasets`` -- list repository and local datasets for the
  evaluation picker UI.
* ``GET /api/eval/rubrics`` -- list registered rubric identifiers from
  workflow definitions.
* ``GET /api/workflows/{workflow_name}/preview-dataset-inputs`` -- preview
  dataset-to-input field mapping before execution.
* ``GET /api/eval/datasets/{source}/{dataset_id:path}/samples`` -- paginated
  sample list.
* ``GET /api/eval/datasets/{source}/{dataset_id:path}/samples/{sample_index}`` --
  single sample detail.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Annotated, Any, Final

import yaml
from fastapi import APIRouter, Depends, HTTPException, Request

from ...core.tenant import TenantContext, get_tenant_context, tenant_dataset_dir
from ...install_hints import LANGCHAIN_MISSING_MESSAGE
from ...workflows.loader import WorkflowLoader
from ..audit_log import audit_request_event
from ..evaluation import (
    DatasetAlreadyExistsError,
    DatasetNotFoundError,
    DatasetWriteForbiddenError,
    adapt_sample_to_workflow_inputs,
    append_local_dataset_sample,
    create_local_dataset,
    list_eval_sets,
    list_local_datasets,
    list_repository_datasets,
    load_local_dataset_sample,
    load_local_dataset_samples,
    load_repository_dataset_sample,
    load_repository_dataset_samples,
    match_workflow_dataset,
)
from ..models import (
    AppendLocalDatasetSampleRequest,
    CreateLocalDatasetRequest,
    DatasetSampleDetailResponse,
    DatasetSampleListResponse,
    DatasetSampleSummary,
    EvaluationDatasetOption,
    EvaluationRubricOption,
    ListEvaluationDatasetsResponse,
    ListEvaluationRubricsResponse,
    LocalDatasetMutationResponse,
)
from ..result_normalization import _call_with_supported_kwargs

# LangChain imports — optional.
try:
    from ...langchain import load_workflow_config

    _LANGCHAIN_AVAILABLE = True
except ImportError:
    _LANGCHAIN_AVAILABLE = False

logger = logging.getLogger(__name__)
router = APIRouter(tags=["evaluation"])

_FILTER_MAX_CONCURRENCY: Final[int] = 4
_REPOSITORY_FILTER_TIMEOUT_SECONDS: Final[float] = 5.0


def _extract_sample_summary_text(sample: dict[str, Any], field_names: list[str]) -> str:
    """Return the first non-identifier string field, truncated to 200 chars."""
    for key in field_names:
        val = sample.get(key)
        if (
            isinstance(val, str)
            and val.strip()
            and key not in ("id", "task_id", "sample_id")
        ):
            return val[:200]
    return ""


# Title derivation key groups, in priority order (see _derive_sample_title).
# Real benchmark rows (humaneval, mbpp, swe_bench, code_review_instruct,
# code_instructions, react_code_instructions) carry none of the classic
# title/name keys, so id-like keys and prose previews carry the weight.
_TITLE_EXPLICIT_KEYS: Final[tuple[str, ...]] = ("title", "name")
_TITLE_ID_KEYS: Final[tuple[str, ...]] = (
    "task_id",
    "question_id",
    "problem_id",
    "instance_id",
    "case_id",
    "id",
    "sample_id",
)
_TITLE_TEXT_KEYS: Final[tuple[str, ...]] = (
    "problem",
    "question",
    "prompt",
    "problem_statement",
    "text",
    "instruction",
    "description",
    "body",
)
_TITLE_MAX_CHARS: Final[int] = 120
_TITLE_PREVIEW_MAX_CHARS: Final[int] = 80


def _single_line(text: str) -> str:
    """Collapse all whitespace runs (including newlines) into single spaces."""
    return " ".join(text.split())


def _first_string_value(sample: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    """Return the first non-blank string value among ``keys``, else None."""
    for key in keys:
        raw = sample.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw
    return None


def _chat_message_preview(sample: dict[str, Any]) -> str | None:
    """Return the first chat message's content for ``messages``-shaped rows."""
    messages = sample.get("messages")
    if not (isinstance(messages, list) and messages):
        return None
    first = messages[0]
    if not isinstance(first, dict):
        return None
    content = first.get("content")
    if isinstance(content, str) and content.strip():
        return content
    return None


def _derive_sample_title(sample: dict[str, Any], sample_index: int) -> str:
    """Derive a human-scannable title from a raw dataset sample.

    Priority order: explicit ``title``/``name``, string-valued id-like keys
    (``task_id``, ``instance_id``, ...), an 80-char single-line preview of
    the first prose field, the first chat message for ``messages``-shaped
    rows, then ``Sample {index}``.
    """
    explicit = _first_string_value(sample, _TITLE_EXPLICIT_KEYS)
    if explicit is not None:
        return _single_line(explicit)[:_TITLE_MAX_CHARS]
    id_like = _first_string_value(sample, _TITLE_ID_KEYS)
    if id_like is not None:
        return _single_line(id_like)[:_TITLE_MAX_CHARS]
    prose = _first_string_value(sample, _TITLE_TEXT_KEYS)
    if prose is not None:
        return _single_line(prose)[:_TITLE_PREVIEW_MAX_CHARS]
    chat = _chat_message_preview(sample)
    if chat is not None:
        return _single_line(chat)[:_TITLE_PREVIEW_MAX_CHARS]
    return f"Sample {sample_index}"


def _make_sample_summary(
    sample: dict[str, Any], sample_index: int, _meta: dict[str, Any]
) -> DatasetSampleSummary:
    """Build a compact summary from a raw dataset sample."""
    field_names = list(sample.keys())

    sample_id = (
        str(sample.get("id", sample.get("sample_id", sample.get("task_id", ""))))
        or None
    )
    task_id = str(sample.get("task_id", "")) or None

    title = _derive_sample_title(sample, sample_index)

    summary = _extract_sample_summary_text(sample, field_names)

    return DatasetSampleSummary(
        sample_index=sample_index,
        sample_id=sample_id,
        task_id=task_id,
        title=title,
        summary=summary,
        field_names=field_names,
    )


def _require_langchain() -> None:
    """Raise 501 if langchain extras are missing."""
    if not _LANGCHAIN_AVAILABLE:
        raise HTTPException(
            status_code=501,
            detail=LANGCHAIN_MISSING_MESSAGE,
        )


def _filter_datasets_for_workflow(
    datasets: list[dict[str, Any]],
    workflow_def: Any,
    load_first_sample: Any,
) -> list[dict[str, Any]]:
    """Keep only datasets whose first sample is compatible with the workflow.

    ``load_first_sample`` is a callable taking the dataset id and returning a
    ``(sample, meta)`` tuple. Datasets that fail to load are skipped.
    """
    filtered: list[dict[str, Any]] = []
    for dataset in datasets:
        try:
            sample, _ = load_first_sample(dataset["id"])
        except (OSError, ValueError) as exc:
            logger.debug(
                "Skipping dataset %r (load failed): %s", dataset.get("id"), exc
            )
            continue
        except Exception:
            logger.exception("Skipping dataset %r (load failed)", dataset.get("id"))
            continue
        compatible, _ = match_workflow_dataset(workflow_def, sample)
        if compatible:
            filtered.append(dataset)
    return filtered


async def _filter_datasets_for_workflow_async(
    datasets: list[dict[str, Any]],
    workflow_def: Any,
    load_first_sample: Any,
    *,
    max_concurrency: int = _FILTER_MAX_CONCURRENCY,
    per_dataset_timeout: float | None = None,
) -> list[dict[str, Any]]:
    """Filter datasets concurrently in worker threads with bounded parallelism.

    ``load_first_sample`` is a synchronous callable taking the dataset id and
    returning a ``(sample, meta)`` tuple. Datasets that fail to load or exceed
    ``per_dataset_timeout`` are skipped while preserving input order.
    """
    if not datasets:
        return []

    semaphore = asyncio.Semaphore(max(1, max_concurrency))

    async def _check_dataset(dataset: dict[str, Any]) -> dict[str, Any] | None:
        async with semaphore:
            try:
                load_coro = asyncio.to_thread(load_first_sample, dataset["id"])
                if per_dataset_timeout is not None:
                    sample, _ = await asyncio.wait_for(
                        load_coro, timeout=per_dataset_timeout
                    )
                else:
                    sample, _ = await load_coro
            except TimeoutError:
                logger.warning(
                    "Skipping dataset %r (timed out after %.2fs)",
                    dataset.get("id"),
                    per_dataset_timeout,
                )
                return None
            except (OSError, ValueError) as exc:
                logger.debug(
                    "Skipping dataset %r (load failed): %s", dataset.get("id"), exc
                )
                return None
            except Exception:
                logger.exception("Skipping dataset %r (load failed)", dataset.get("id"))
                return None

            compatible, _ = match_workflow_dataset(workflow_def, sample)
            return dataset if compatible else None

    results = await asyncio.gather(*(_check_dataset(dataset) for dataset in datasets))
    return [dataset for dataset in results if dataset is not None]


@router.get(
    "/eval/datasets",
    response_model=ListEvaluationDatasetsResponse,
    responses={
        404: {"description": "Workflow not found"},
        501: {"description": "Not Implemented — LangChain extras not installed"},
    },
)
async def list_evaluation_datasets(
    workflow: str | None = None,
    *,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> ListEvaluationDatasetsResponse:
    """List repository and local dataset options for workflow evaluation."""
    if workflow:
        _require_langchain()
    repository = await asyncio.to_thread(list_repository_datasets)
    local = await asyncio.to_thread(
        _call_with_supported_kwargs,
        list_local_datasets,
        tenant_id=tenant.tenant_id,
    )
    eval_sets = await asyncio.to_thread(list_eval_sets)

    if workflow:
        try:
            workflow_def: Any = await asyncio.to_thread(load_workflow_config, workflow)
        except Exception as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        local, repository = await asyncio.gather(
            _filter_datasets_for_workflow_async(
                local,
                workflow_def,
                lambda dataset_id: _call_with_supported_kwargs(
                    load_local_dataset_sample,
                    dataset_id,
                    sample_index=0,
                    tenant_id=tenant.tenant_id,
                ),
            ),
            _filter_datasets_for_workflow_async(
                repository,
                workflow_def,
                lambda dataset_id: load_repository_dataset_sample(
                    dataset_id, sample_index=0
                ),
                per_dataset_timeout=_REPOSITORY_FILTER_TIMEOUT_SECONDS,
            ),
        )

    return ListEvaluationDatasetsResponse(
        repository=repository,
        local=local,
        eval_sets=eval_sets,
    )


def _list_registered_rubrics(
    definitions_dir: Path | None = None,
) -> list[EvaluationRubricOption]:
    """Discover registered rubric IDs declared in workflow YAML definitions."""
    loader = WorkflowLoader(definitions_dir=definitions_dir)
    if not loader.definitions_dir.exists():
        return []

    seen: dict[str, EvaluationRubricOption] = {}
    for path in sorted(loader.definitions_dir.iterdir()):
        if path.suffix not in (".yaml", ".yml") or not path.is_file():
            continue
        try:
            with path.open(encoding="utf-8") as handle:
                data = yaml.safe_load(handle)
        except (OSError, yaml.YAMLError) as exc:
            logger.debug("Skipping unreadable workflow %s: %s", path.name, exc)
            continue
        if not isinstance(data, dict):
            continue
        evaluation = data.get("evaluation")
        if not isinstance(evaluation, dict):
            continue
        raw_rubric_id = evaluation.get("rubric_id")
        if not isinstance(raw_rubric_id, str) or not raw_rubric_id.strip():
            continue
        rubric_id = raw_rubric_id.strip()
        if rubric_id in seen:
            continue
        raw_workflow = data.get("name")
        workflow_name = (
            raw_workflow.strip()
            if isinstance(raw_workflow, str) and raw_workflow.strip()
            else path.stem
        )
        seen[rubric_id] = EvaluationRubricOption(
            id=rubric_id,
            workflow=workflow_name,
            label=f"{rubric_id} ({workflow_name})",
        )

    return sorted(seen.values(), key=lambda item: item.id)


@router.get(
    "/eval/rubrics",
    response_model=ListEvaluationRubricsResponse,
)
async def list_evaluation_rubrics() -> ListEvaluationRubricsResponse:
    """List registered rubric identifiers from workflow definitions."""
    rubrics = await asyncio.to_thread(_list_registered_rubrics)
    return ListEvaluationRubricsResponse(rubrics=rubrics)


@router.get(
    "/workflows/{workflow_name}/preview-dataset-inputs",
    response_model=None,
    responses={
        404: {"description": "Workflow not found"},
        422: {
            "description": "Unprocessable Entity — invalid dataset_source or sample value"
        },
        501: {"description": "Not Implemented — LangChain extras not installed"},
    },
)
async def preview_dataset_inputs(
    request: Request,
    workflow_name: str,
    dataset_source: str,
    dataset_id: str,
    sample_index: int = 0,
    *,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> dict[str, Any]:
    """Preview how dataset sample fields will map to workflow inputs."""
    _require_langchain()
    try:
        workflow_def: Any = await asyncio.to_thread(load_workflow_config, workflow_name)
    except Exception as exc:
        raise HTTPException(
            status_code=404, detail=f"Workflow not found: {exc}"
        ) from exc

    try:
        if dataset_source == "repository":
            dataset_sample, dataset_meta = await asyncio.to_thread(
                load_repository_dataset_sample,
                dataset_id,
                sample_index=sample_index,
            )
        elif dataset_source == "local":
            dataset_sample, dataset_meta = await asyncio.to_thread(
                _call_with_supported_kwargs,
                load_local_dataset_sample,
                dataset_id,
                sample_index=sample_index,
                tenant_id=tenant.tenant_id,
            )
        else:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid dataset_source: {dataset_source}",
            )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    compatible, reasons = match_workflow_dataset(workflow_def, dataset_sample)
    if not compatible:
        return {
            "compatible": False,
            "reasons": reasons,
            "adapted_inputs": {},
            "dataset_meta": dataset_meta,
        }

    def _adapt_preview_inputs() -> dict[str, Any]:
        return adapt_sample_to_workflow_inputs(
            workflow_def.inputs,
            dataset_sample,
            run_id="preview",
            artifacts_dir=tenant_dataset_dir(tenant.tenant_id) / "_inputs",
        )

    adapted_inputs = await asyncio.to_thread(_adapt_preview_inputs)

    await audit_request_event(
        request,
        "evaluation.dataset_previewed",
        outcome="success",
        target={"workflow": workflow_name, "dataset_source": dataset_source},
        tenant_id=tenant.tenant_id,
        metadata={
            "dataset_id": dataset_id,
            "sample_index": sample_index,
            "adapted_input_fields": sorted(adapted_inputs.keys()),
            "tenant_source": tenant.source,
        },
    )

    return {
        "compatible": True,
        "reasons": [],
        "adapted_inputs": adapted_inputs,
        "dataset_meta": dataset_meta,
    }


# ---------------------------------------------------------------------------
# Dataset sample endpoints
# ---------------------------------------------------------------------------


def _validate_sample_list_params(source: str, offset: int, limit: int) -> None:
    """Validate pagination/source params for the sample list endpoint."""
    _validate_sample_detail_source(source)
    if limit < 1 or limit > 100:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 100")
    if offset < 0:
        raise HTTPException(status_code=422, detail="offset must be >= 0")


def _load_sample_batch(
    source: str,
    dataset_id: str,
    offset: int,
    limit: int,
    tenant_id: str,
) -> list[Any]:
    """Load a batch of dataset samples, mapping load errors to HTTP codes."""
    try:
        if source == "repository":
            return load_repository_dataset_samples(
                dataset_id, offset=offset, limit=limit
            )
        batch: list[Any] = _call_with_supported_kwargs(
            load_local_dataset_samples,
            dataset_id,
            offset=offset,
            limit=limit,
            tenant_id=tenant_id,
        )
        return batch
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"Failed to load dataset: {exc}"
        ) from exc


def _resolve_sample_count(batch: list[Any]) -> int:
    """Derive the total sample count from a loaded batch and its metadata."""
    if not batch:
        return 0
    meta_count = batch[0][1].get("sample_count")
    if isinstance(meta_count, int) and meta_count > 0:
        return meta_count
    return len(batch)


def _validate_sample_detail_source(source: str) -> None:
    """Validate the dataset source for the sample detail endpoint."""
    if source not in ("repository", "local"):
        raise HTTPException(status_code=422, detail=f"Invalid source: {source!r}")


def _load_single_sample(
    source: str,
    dataset_id: str,
    sample_index: int,
    tenant_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Load one dataset sample, mapping load errors to HTTP codes."""
    try:
        if source == "repository":
            return load_repository_dataset_sample(dataset_id, sample_index=sample_index)
        loaded: tuple[dict[str, Any], dict[str, Any]] = _call_with_supported_kwargs(
            load_local_dataset_sample,
            dataset_id,
            sample_index=sample_index,
            tenant_id=tenant_id,
        )
        return loaded
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"Failed to load sample: {exc}"
        ) from exc


def _build_workflow_preview(
    workflow: str | None,
    sample: dict[str, Any],
    tenant_id: str,
) -> dict[str, Any] | None:
    """Build an optional workflow-input preview for a sample.

    Returns ``None`` when no workflow is requested, LangChain is unavailable, or
    the preview computation fails (the failure is logged at debug level).
    """
    if not (workflow and _LANGCHAIN_AVAILABLE):
        return None
    try:
        workflow_def: Any = load_workflow_config(workflow)
        compatible, _ = match_workflow_dataset(workflow_def, sample)
        if not compatible:
            return {"compatible": False}
        adapted = adapt_sample_to_workflow_inputs(
            workflow_def.inputs,
            sample,
            run_id="preview",
            artifacts_dir=tenant_dataset_dir(tenant_id) / "_inputs",
        )
        return {"compatible": True, "adapted_inputs": adapted}
    except (OSError, ValueError, yaml.YAMLError) as exc:
        logger.debug("Workflow preview failed for %s: %s", workflow, exc)
        return None
    except Exception:
        logger.exception("Unexpected workflow preview error for %s", workflow)
        return None


@router.get(
    "/eval/datasets/{source}/{dataset_id:path}/samples",
    response_model=DatasetSampleListResponse,
    responses={
        422: {"description": "Unprocessable Entity — invalid source, limit, or offset"},
        500: {"description": "Internal Server Error — failed to load dataset"},
    },
)
async def list_dataset_samples_path_based(
    request: Request,
    source: str,
    dataset_id: str,
    offset: int = 0,
    limit: int = 20,
    workflow: str | None = None,
    *,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> DatasetSampleListResponse:
    """List paginated dataset sample summaries (path-based URL)."""
    _validate_sample_list_params(source, offset, limit)

    batch = await asyncio.to_thread(
        _load_sample_batch, source, dataset_id, offset, limit, tenant.tenant_id
    )

    sample_count = _resolve_sample_count(batch)

    summaries: list[DatasetSampleSummary] = [
        _make_sample_summary(sample, s_meta["sample_index"], s_meta)
        for sample, s_meta in batch
    ]

    await audit_request_event(
        request,
        "data.accessed",
        outcome="success",
        target={"type": "dataset.samples", "dataset_source": source},
        tenant_id=tenant.tenant_id,
        metadata={
            "dataset_id": dataset_id,
            "offset": offset,
            "limit": limit,
            "tenant_source": tenant.source,
        },
    )

    return DatasetSampleListResponse(
        dataset_source=source,
        dataset_id=dataset_id,
        sample_count=sample_count,
        offset=offset,
        limit=limit,
        samples=summaries,
    )


@router.get(
    "/eval/datasets/{source}/{dataset_id:path}/samples/{sample_index}",
    response_model=DatasetSampleDetailResponse,
    responses={
        422: {"description": "Unprocessable Entity — invalid source or sample value"},
        500: {"description": "Internal Server Error — failed to load sample"},
    },
)
async def get_dataset_sample_detail_path_based(
    request: Request,
    source: str,
    dataset_id: str,
    sample_index: int,
    workflow: str | None = None,
    *,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> DatasetSampleDetailResponse:
    """Get full detail for a single dataset sample (path-based URL)."""
    _validate_sample_detail_source(source)

    sample, meta = await asyncio.to_thread(
        _load_single_sample, source, dataset_id, sample_index, tenant.tenant_id
    )

    field_names = list(sample.keys())
    sample_id = str(sample.get("id", sample.get("sample_id", ""))) or None
    task_id = str(sample.get("task_id", "")) or None

    summary = _extract_sample_summary_text(sample, field_names)

    workflow_preview = await asyncio.to_thread(
        _build_workflow_preview, workflow, sample, tenant.tenant_id
    )

    await audit_request_event(
        request,
        "data.accessed",
        outcome="success",
        target={"type": "dataset.sample", "dataset_source": source},
        tenant_id=tenant.tenant_id,
        metadata={
            "dataset_id": dataset_id,
            "sample_index": sample_index,
            "tenant_source": tenant.source,
        },
    )

    return DatasetSampleDetailResponse(
        dataset_source=source,
        dataset_id=dataset_id,
        sample_index=sample_index,
        sample_id=sample_id,
        task_id=task_id,
        field_names=field_names,
        summary=summary,
        sample=sample,
        dataset_meta=meta,
        workflow_preview=workflow_preview,
    )


# ---------------------------------------------------------------------------
# Tenant-scoped local dataset mutation endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/eval/datasets/local",
    response_model=LocalDatasetMutationResponse,
    status_code=201,
    responses={
        400: {"description": "Bad Request — invalid dataset name or payload"},
        403: {"description": "Forbidden — write outside tenant dataset root"},
        409: {"description": "Conflict — local dataset already exists"},
    },
)
async def create_local_evaluation_dataset(
    request: Request,
    body: CreateLocalDatasetRequest,
    *,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> LocalDatasetMutationResponse:
    """Create a tenant-scoped local JSON dataset under ``tenant_dataset_dir``."""
    initial_sample = body.sample.model_dump() if body.sample is not None else None
    try:
        dataset_dict, sample_index, stored_sample = await asyncio.to_thread(
            create_local_dataset,
            name=body.name,
            description=body.description,
            tenant_id=tenant.tenant_id,
            initial_sample=initial_sample,
        )
    except DatasetWriteForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DatasetAlreadyExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await audit_request_event(
        request,
        "evaluation.dataset_created",
        outcome="success",
        target={"type": "dataset.local", "dataset_id": dataset_dict["id"]},
        tenant_id=tenant.tenant_id,
        metadata={
            "dataset_name": dataset_dict["name"],
            "sample_count": dataset_dict["sample_count"],
            "has_initial_sample": stored_sample is not None,
            "source_run_id": body.sample.source_run_id if body.sample else None,
            "workflow_name": body.sample.workflow_name if body.sample else None,
            "tenant_source": tenant.source,
        },
    )

    return LocalDatasetMutationResponse(
        dataset=EvaluationDatasetOption(**dataset_dict),
        sample_index=sample_index,
        sample=stored_sample,
    )


@router.post(
    "/eval/datasets/local/{dataset_id:path}/samples",
    response_model=LocalDatasetMutationResponse,
    status_code=201,
    responses={
        400: {"description": "Bad Request — invalid dataset or sample payload"},
        403: {"description": "Forbidden — write outside tenant dataset root"},
        404: {"description": "Not Found — local dataset does not exist"},
    },
)
async def append_local_evaluation_dataset_sample(
    request: Request,
    dataset_id: str,
    body: AppendLocalDatasetSampleRequest,
    *,
    tenant: Annotated[TenantContext, Depends(get_tenant_context)],
) -> LocalDatasetMutationResponse:
    """Validate and atomically append a curated sample to a local dataset."""
    try:
        dataset_dict, sample_index, stored_sample = await asyncio.to_thread(
            append_local_dataset_sample,
            dataset_id,
            inputs=body.inputs,
            expected_output=body.expected_output,
            source_run_id=body.source_run_id,
            workflow_name=body.workflow_name,
            metadata=body.metadata,
            tenant_id=tenant.tenant_id,
        )
    except DatasetWriteForbiddenError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except DatasetNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await audit_request_event(
        request,
        "evaluation.dataset_sample_appended",
        outcome="success",
        target={"type": "dataset.local", "dataset_id": dataset_dict["id"]},
        tenant_id=tenant.tenant_id,
        metadata={
            "sample_index": sample_index,
            "sample_count": dataset_dict["sample_count"],
            "source_run_id": body.source_run_id,
            "workflow_name": body.workflow_name,
            "tenant_source": tenant.source,
        },
    )

    return LocalDatasetMutationResponse(
        dataset=EvaluationDatasetOption(**dataset_dict),
        sample_index=sample_index,
        sample=stored_sample,
    )
