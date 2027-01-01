"""Workflow execution, DAG visualization, and evaluation routes.

This is the primary route module, providing:

* ``GET /api/workflows`` -- list available workflow definitions.
* ``GET /api/workflows/{name}/dag`` -- return DAG nodes, edges, and input
  schema for React Flow visualization.
* ``GET /api/workflows/{name}/capabilities`` -- return workflow I/O declarations.
* ``POST /api/run`` -- execute a workflow asynchronously with optional
  dataset-backed evaluation scoring.

Run-history routes (``GET /api/runs``, ``GET /api/runs/summary``,
``GET /api/runs/{filename}``, ``GET /api/runs/{run_id}/stream``) are provided
by :mod:`~agentic_v2.server.routes.runs`.

Evaluation routes (``GET /api/eval/datasets``,
``GET /api/workflows/{name}/preview-dataset-inputs``) are provided by
:mod:`~agentic_v2.server.routes.evaluation_routes`.

Execution orchestration is provided by :mod:`~agentic_v2.server.execution`.
Pure result helpers live in :mod:`~agentic_v2.server.result_normalization`.
"""

from __future__ import annotations

import logging
import re
import threading
import uuid
from typing import TYPE_CHECKING, Annotated, Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    Response,
)

from ...contracts import StepStatus
from ...core.errors import NoProviderConfiguredError
from ...core.tenant import TenantContext, get_tenant_context, tenant_dataset_dir
from ...langchain.config import (
    WorkflowConfig,
    delete_workflow_document,
    get_workflow_path,
    load_workflow_config,
    load_workflow_document,
    render_workflow_document,
    save_workflow_document,
    validate_workflow_document,
)
from ...langchain.config import list_workflows as lc_list_workflows
from ...langchain.dependencies import (
    is_missing_langchain_dependency_error,
    to_missing_langchain_dependency_error,
)
from ...settings import get_settings
from ...ui_settings import load_ui_settings, resolve_model_pack
from ...workflows.run_logger import RunLogger
from ...workflows.workflow_io import validate_workflow_inputs
from .. import websocket
from ..audit_log import audit_request_event
from ..execution import (
    _run_and_evaluate,
    _run_single_step_replay,
    invalidate_compiled_workflow,
)
from ..file_validation import reject_files_outside_base
from ..io_pool import run_blocking_io
from ..models import (
    ListWorkflowsResponse,
    ListWorkflowTemplatesResponse,
    StepReplayRequest,
    WorkflowCreateRequest,
    WorkflowDeleteResponse,
    WorkflowDuplicateRequest,
    WorkflowEditorRequest,
    WorkflowEditorResponse,
    WorkflowRunRequest,
    WorkflowRunResponse,
    WorkflowTemplateModel,
    WorkflowValidationResponse,
)
from ..pack_validation import pack_error_issues
from ..result_normalization import _resolve_evaluation_inputs
from ..run_registry import run_registry
from ..workflow_templates import list_workflow_templates
from .runs import _resolve_run_or_404

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)
router = APIRouter(tags=["workflows"])
run_logger = RunLogger()


def _resolved_tenant_context(
    tenant: TenantContext | Any,
    http_request: Request,
) -> TenantContext:
    """Return a concrete tenant context for direct calls and FastAPI requests."""
    if isinstance(tenant, TenantContext):
        return tenant
    return get_tenant_context(http_request)


async def _sanitize_payload(
    payload: Any,
    app_state: Any,
    *,
    source: str = "api_run_workflow",
) -> None:
    """Sanitize arbitrary request payloads if middleware is available.

    Raises HTTPException 400 if inputs are blocked. Raises HTTPException
    503 if sanitization failed to initialize (fail-closed).
    """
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

    import json

    input_text = json.dumps(payload, default=str)
    result = await sanitization.process(input_text, {"source": source})

    if not result.is_safe:
        logger.warning(
            "Workflow input blocked: classification=%s, findings=%d",
            result.classification.value,
            len(result.findings),
        )
        raise HTTPException(
            status_code=400,
            detail=f"Input blocked by security policy: {result.classification.value}",
        )


async def _sanitize_inputs(
    request_obj: WorkflowRunRequest,
    app_state: Any,
) -> None:
    """Sanitize workflow inputs if middleware is available."""
    await _sanitize_payload(
        request_obj.input_data,
        app_state,
        source="api_run_workflow",
    )


def _require_langchain_runtime() -> None:
    """Raise 501 if LangChain runtime extras are missing."""
    try:
        from ...langchain import WorkflowRunner
    except ImportError as exc:
        if is_missing_langchain_dependency_error(exc):
            raise HTTPException(
                status_code=501,
                detail=str(to_missing_langchain_dependency_error(exc)),
            ) from exc
        raise
    _ = WorkflowRunner


def _compile_workflow_for_validation(config: WorkflowConfig) -> None:
    """Validate workflow graph topology without executing it."""
    try:
        from ...langchain.graph import compile_workflow
    except ImportError as exc:
        if is_missing_langchain_dependency_error(exc):
            raise HTTPException(
                status_code=501,
                detail=str(to_missing_langchain_dependency_error(exc)),
            ) from exc
        raise

    compile_workflow(config, validate_only=True)


def _workflow_editor_response(
    name: str,
    path: str,
    document: dict[str, Any],
    yaml_text: str,
) -> WorkflowEditorResponse:
    config = validate_workflow_document(document, expected_name=name)
    return WorkflowEditorResponse(
        name=config.name,
        path=path,
        yaml_text=yaml_text,
        document=document,
        step_count=len(config.steps),
    )


@router.get("/workflows", response_model=ListWorkflowsResponse)
async def list_workflows() -> ListWorkflowsResponse:
    """List available workflows."""
    workflows = await run_blocking_io(lc_list_workflows)
    return ListWorkflowsResponse(workflows=workflows)


@router.get("/workflows/templates", response_model=ListWorkflowTemplatesResponse)
async def get_workflow_templates() -> ListWorkflowTemplatesResponse:
    """Return curated starter workflow templates for guided creation."""
    templates = [WorkflowTemplateModel(**item) for item in list_workflow_templates()]
    return ListWorkflowTemplatesResponse(templates=templates)


# Routes read and write definition files on pool threads, so a read can overlap a
# save. Without this lock a reader could see a half-written file, or put the old
# config back in the cache after the save cleared it.
_definitions_lock = threading.Lock()


def _read_workflow_config(name: str) -> WorkflowConfig:
    with _definitions_lock:
        return load_workflow_config(name)


def _read_workflow_document(name: str) -> tuple[Path, dict[str, Any], str]:
    with _definitions_lock:
        return load_workflow_document(name)


def _write_workflow_document(
    name: str, document: dict[str, Any]
) -> tuple[Path, dict[str, Any], WorkflowConfig, str]:
    with _definitions_lock:
        return save_workflow_document(name, document)


def _write_new_workflow_document(
    name: str, document: dict[str, Any]
) -> tuple[Path, dict[str, Any], WorkflowConfig, str]:
    """Persist a workflow under an unused name (either .yaml or .yml).

    The duplicate check and the write share the lock, so when two creates for
    one name overlap only the first one writes. Raises ``FileExistsError`` when
    the name is already taken.
    """
    with _definitions_lock:
        try:
            get_workflow_path(name, must_exist=True)
        except FileNotFoundError:
            return save_workflow_document(name, document)
    raise FileExistsError(name)


def _delete_workflow_document(name: str) -> Path:
    with _definitions_lock:
        return delete_workflow_document(name)


@router.post(
    "/workflows",
    response_model=WorkflowEditorResponse,
    status_code=201,
    responses={
        409: {"description": "Conflict"},
        422: {"description": "Unprocessable Entity"},
        503: {"description": "Service Unavailable"},
    },
)
async def create_workflow(request: WorkflowCreateRequest) -> WorkflowEditorResponse:
    """Validate and create a new workflow definition on disk."""
    if not isinstance(request.document, dict):
        raise HTTPException(
            status_code=422, detail="Workflow document must be a mapping."
        )

    document = dict(request.document)
    raw_name = request.name if request.name is not None else document.get("name", "")
    name = raw_name.strip() if isinstance(raw_name, str) else ""
    if not name:
        raise HTTPException(status_code=422, detail="Workflow name is required.")

    document["name"] = name
    if request.description is not None:
        trimmed_desc = request.description.strip()
        if trimmed_desc:
            document["description"] = trimmed_desc
        else:
            document.pop("description", None)

    try:
        # Validate path-safety and identifier rules first.
        await run_blocking_io(get_workflow_path, name, must_exist=False)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        path, persisted_document, _config, yaml_text = await run_blocking_io(
            _write_new_workflow_document, name, document
        )
        load_workflow_config.cache_clear()
        invalidate_compiled_workflow(name)
        return _workflow_editor_response(
            name,
            str(path),
            persisted_document,
            yaml_text,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FileExistsError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"Workflow {name!r} already exists.",
        ) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Workflow definitions directory is not writable: {exc}",
        ) from exc


@router.get("/adapters", response_model=None)
async def list_adapters() -> dict[str, Any]:
    """List available execution engine adapters.

    Returns:
        JSON object with ``adapters`` key containing a list of registered
        adapter names (e.g. ``["native", "langchain"]``).
    """
    from ...adapters import get_registry

    registry = get_registry()
    names = registry.list_adapters()
    return {"adapters": names}


def _dag_edge(dep: str, step: Any) -> dict[str, Any]:
    """Build one enriched dependency edge for the DAG payload.

    The edge carries what actually flows across it: every target-step input
    expression that references the source step, plus the target's ``when``
    condition, so the UI can label and inspect edges instead of rendering
    anonymous arrows.
    """
    marker = f"steps.{dep}."
    step_inputs = getattr(step, "inputs", {}) or {}
    mapped = [
        (key, value)
        for key, value in step_inputs.items()
        if isinstance(value, str) and marker in value
    ]
    mappings = [f"{key} = {value}" for key, value in mapped]
    mapped_keys = [key for key, _ in mapped]
    return {
        "source": dep,
        "target": step.name,
        "id": f"{dep}->{step.name}",
        "label": ", ".join(mapped_keys) if mapped_keys else None,
        "mappings": mappings,
        "when": getattr(step, "when", None),
    }


@router.get(
    "/workflows/{name}/dag",
    response_model=None,
    responses={
        404: {"description": "Not Found"},
    },
)
async def get_workflow_dag(name: str) -> dict[str, Any]:
    """Return the DAG structure for visualization."""
    try:
        wf = await run_blocking_io(_read_workflow_config, name)
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e)) from e

    nodes = []
    edges = []
    for step in wf.steps:
        nodes.append(
            {
                "id": step.name,
                "agent": step.agent,
                "description": step.description,
                "depends_on": list(step.depends_on),
                "tier": None,  # tier is embedded in agent name (e.g. tier2_reviewer)
                "persona": getattr(step, "persona", None),
                "model": getattr(step, "model_override", None),
            }
        )
        for dep in step.depends_on:
            edges.append(_dag_edge(dep, step))

    # Include input schema so the UI can render a proper form
    input_schema = []
    for inp_name, inp in wf.inputs.items():
        input_schema.append(
            {
                "name": inp_name,
                "type": inp.type,
                "description": inp.description,
                "default": inp.default,
                "required": inp.required,
                "enum": inp.enum,
            }
        )

    return {
        "name": wf.name,
        "description": wf.description,
        "nodes": nodes,
        "edges": edges,
        "inputs": input_schema,
    }


@router.get(
    "/workflows/{name}/capabilities",
    response_model=None,
    responses={
        404: {"description": "Not Found"},
    },
)
async def get_workflow_capabilities(name: str) -> dict[str, Any]:
    """Return workflow capability declarations (inputs/outputs)."""
    try:
        wf = await run_blocking_io(_read_workflow_config, name)
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e)) from e

    return {
        "workflow": wf.name,
        "capabilities": wf.capabilities,
    }


@router.get(
    "/workflows/{name}/editor",
    response_model=WorkflowEditorResponse,
    responses={
        404: {"description": "Not Found"},
        422: {"description": "Unprocessable Entity"},
    },
)
async def get_workflow_editor(name: str) -> WorkflowEditorResponse:
    """Return the raw YAML workflow document for editor clients."""
    try:
        path, document, yaml_text = await run_blocking_io(_read_workflow_document, name)
        return _workflow_editor_response(name, str(path), document, yaml_text)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get(
    "/workflows/{name}/export",
    responses={
        200: {
            "content": {"application/x-yaml": {}},
            "description": "Raw workflow YAML definition",
        },
        404: {"description": "Not Found"},
        422: {"description": "Unprocessable Entity"},
    },
)
async def export_workflow(name: str) -> Response:
    """Download the raw YAML definition for a workflow."""
    try:
        path, _document, yaml_text = await run_blocking_io(
            _read_workflow_document, name
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return Response(
        content=yaml_text,
        media_type="application/x-yaml",
        headers={
            "Content-Disposition": f'attachment; filename="{path.stem}.yaml"',
        },
    )


@router.post(
    "/workflows/{name}/duplicate",
    response_model=WorkflowEditorResponse,
    status_code=201,
    responses={
        404: {"description": "Not Found"},
        409: {"description": "Conflict"},
        422: {"description": "Unprocessable Entity"},
        503: {"description": "Service Unavailable"},
    },
)
async def duplicate_workflow(
    name: str, request: WorkflowDuplicateRequest
) -> WorkflowEditorResponse:
    """Duplicate an existing workflow definition under a new unique name."""
    target_name = request.name.strip()
    if not target_name:
        raise HTTPException(status_code=422, detail="Workflow name is required.")

    try:
        await run_blocking_io(get_workflow_path, target_name, must_exist=False)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        _src_path, source_document, _src_yaml = await run_blocking_io(
            _read_workflow_document, name
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    cloned_document = dict(source_document)
    cloned_document["name"] = target_name
    if request.description is not None:
        trimmed_desc = request.description.strip()
        if trimmed_desc:
            cloned_document["description"] = trimmed_desc

    try:
        path, persisted_document, _config, yaml_text = await run_blocking_io(
            _write_new_workflow_document, target_name, cloned_document
        )
        load_workflow_config.cache_clear()
        invalidate_compiled_workflow(target_name)
        return _workflow_editor_response(
            target_name,
            str(path),
            persisted_document,
            yaml_text,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except FileExistsError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"Workflow {target_name!r} already exists.",
        ) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Workflow definitions directory is not writable: {exc}",
        ) from exc


@router.delete(
    "/workflows/{name}",
    response_model=WorkflowDeleteResponse,
    responses={
        404: {"description": "Not Found"},
        422: {"description": "Unprocessable Entity"},
        503: {"description": "Service Unavailable"},
    },
)
async def delete_workflow(
    name: str,
    http_request: Request,
    tenant: Annotated[TenantContext | None, Depends(get_tenant_context)] = None,
) -> WorkflowDeleteResponse:
    """Delete a workflow definition file from disk while preserving run logs."""
    tenant_ctx = _resolved_tenant_context(tenant, http_request)
    try:
        path = await run_blocking_io(_delete_workflow_document, name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Workflow definitions directory is not writable: {exc}",
        ) from exc

    load_workflow_config.cache_clear()
    invalidate_compiled_workflow(name)
    await audit_request_event(
        http_request,
        "workflow.deleted",
        outcome="success",
        target={"workflow": name},
        tenant_id=tenant_ctx.tenant_id,
        metadata={"filename": path.name},
    )
    return WorkflowDeleteResponse(name=name, deleted=True)


@router.put(
    "/workflows/{name}",
    response_model=WorkflowEditorResponse,
    responses={
        422: {"description": "Unprocessable Entity"},
        503: {"description": "Service Unavailable"},
    },
)
async def save_workflow_editor(
    name: str, request: WorkflowEditorRequest
) -> WorkflowEditorResponse:
    """Validate and persist a workflow document.

    Clears both the YAML config cache and the LangChain runner's
    compiled-graph cache for this workflow, so the saved definition
    takes effect on the next run without a process restart (compiled
    graphs freeze their model candidates and topology at compile time).
    """
    try:
        if request.document is None:
            raise ValueError("Workflow document must be a mapping.")
        path, persisted_document, _config, yaml_text = await run_blocking_io(
            _write_workflow_document, name, request.document
        )
        load_workflow_config.cache_clear()
        invalidate_compiled_workflow(name)
        return _workflow_editor_response(
            name,
            str(path),
            persisted_document,
            yaml_text,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Workflow definitions directory is not writable: {exc}",
        ) from exc


@router.post(
    "/workflows/validate",
    response_model=WorkflowValidationResponse,
    responses={
        422: {"description": "Unprocessable Entity"},
        501: {"description": "Not Implemented"},
    },
)
async def validate_workflow_editor(
    request: WorkflowEditorRequest,
) -> WorkflowValidationResponse:
    """Validate a workflow document without persisting it."""
    document = request.document
    try:
        if not isinstance(document, dict):
            raise ValueError("Workflow document must be a mapping.")
        expected_name = document.get("name")
        config = validate_workflow_document(document, expected_name=expected_name)
        _compile_workflow_for_validation(config)
        return WorkflowValidationResponse(
            valid=True,
            name=config.name,
            step_count=len(config.steps),
            yaml_text=render_workflow_document(document),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _check_run_adapter(request: WorkflowRunRequest) -> str:
    """Return the requested adapter name, or raise 422 if it cannot run here."""
    adapter_name = request.adapter
    from ...adapters import get_registry as _get_adapter_registry

    try:
        _get_adapter_registry().get_adapter(adapter_name)
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown adapter: {adapter_name!r}. "
            f"Available: {_get_adapter_registry().list_adapters()}",
        ) from exc

    if request.model_override is not None and adapter_name != "langchain":
        raise HTTPException(
            status_code=422,
            detail="model_override requires the langchain adapter",
        )

    if adapter_name == "langchain":
        _require_langchain_runtime()
    return adapter_name


def _load_run_workflow(name: str) -> WorkflowConfig:
    """Load the workflow definition for a run, mapping loader errors to HTTP."""
    try:
        # Name check only (must_exist=False): its ValueError message holds
        # no path. Other loader ValueErrors (a broken definition file) are
        # server faults and stay 500.
        get_workflow_path(name, must_exist=False)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        return _read_workflow_config(name)
    except FileNotFoundError as exc:
        # The loader's message names the server's definitions directory;
        # keep that path out of the response.
        raise HTTPException(
            status_code=404, detail=f"Workflow not found: {name!r}"
        ) from exc


def _resolve_run_model_pack(
    request: WorkflowRunRequest,
    workflow_name: str,
    adapter_name: str,
    run_id: str,
) -> tuple[Any, str]:
    """Resolve the model pack and its source for a run.

    An explicit (``run``) pack that cannot be used is a 422. An ambient
    pack that cannot be used is dropped, and the source falls back to
    ``default``.
    """
    try:
        ui_settings = load_ui_settings()
        model_pack, model_pack_source = resolve_model_pack(
            workflow_name=workflow_name,
            requested=request.model_pack,
            settings=ui_settings,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if model_pack is not None and adapter_name != "langchain":
        if model_pack_source == "run":
            raise HTTPException(
                status_code=422,
                detail="model_pack requires the langchain adapter",
            )
        # Ambient workflow/global packs only route the langchain engine;
        # a native-adapter run ignores them rather than failing on
        # machine-local settings state.
        return None, "default"
    if model_pack is not None:
        pack_errors = pack_error_issues(model_pack, ui_settings)
        if pack_errors:
            detail = (
                f"model_pack {model_pack.id!r} version {model_pack.version} "
                "failed validation: "
                + "; ".join(issue.message for issue in pack_errors)
            )
            if model_pack_source == "run":
                raise HTTPException(status_code=422, detail=detail)
            # Ambient packs that predate submit-time validation (or
            # drifted invalid via capability overrides) are dropped for
            # this run rather than failing on machine-local settings
            # state — same rule as the adapter guard above. The run
            # record then truthfully shows default routing instead of
            # claiming an unenforced pack governed the run.
            logger.warning(
                "Ignoring invalid ambient model pack for run %s: %s",
                run_id,
                detail,
            )
            return None, "default"
    return model_pack, model_pack_source


def _reject_files_outside_base(
    workflow_def: Any,
    inputs: dict[str, Any],
    *,
    seeded_steps: dict[str, dict[str, Any]] | None = None,
    extra_allowed_dirs: tuple[Any, ...] = (),
    check_defaults: bool = True,
) -> None:
    """Refuse an input that names a file the file tools could not read.

    Delegates to :func:`agentic_v2.server.file_validation.reject_files_outside_base`
    using the current route-level ``get_settings()`` configuration.
    """
    reject_files_outside_base(
        workflow_def,
        inputs,
        base_dir=get_settings().agentic_file_base_dir,
        seeded_steps=seeded_steps,
        extra_allowed_dirs=extra_allowed_dirs,
        check_defaults=check_defaults,
    )


def _prepare_run_inputs(
    request: WorkflowRunRequest,
    workflow_def: Any,
    run_id: str,
    tenant_ctx: TenantContext,
) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
    """Resolve dataset inputs and validate them at submit time.

    Returns the inputs for the background task plus the dataset sample and
    its metadata (both ``None`` unless evaluation is enabled).
    """
    evaluation = request.evaluation
    eval_enabled = bool(evaluation and evaluation.enabled)
    pre_eval_inputs = dict(request.input_data)
    workflow_inputs = dict(pre_eval_inputs)
    # Check caller-supplied inputs and literal step paths immediately before
    # touching any dataset files; defer default checks until after defaults
    # and evaluation inputs are merged.
    _reject_files_outside_base(workflow_def, workflow_inputs, check_defaults=False)
    dataset_sample: dict[str, Any] | None = None
    dataset_meta: dict[str, Any] | None = None
    tenant_artifacts_dir = tenant_dataset_dir(tenant_ctx.tenant_id) / "_inputs"
    eval_added_keys: set[str] = set()

    if eval_enabled:
        workflow_inputs, dataset_sample, dataset_meta = _resolve_evaluation_inputs(
            workflow_def,
            evaluation,
            run_id,
            workflow_inputs,
            artifacts_dir=tenant_artifacts_dir,
            tenant_id=tenant_ctx.tenant_id,
        )
        eval_added_keys = {
            k
            for k, v in workflow_inputs.items()
            if k not in pre_eval_inputs or pre_eval_inputs[k] != v
        }

    # Reject invalid inputs at submit time so the client gets a 422 with
    # the violation list instead of a run that errors asynchronously.
    # Merge (not replace) the validated result: it applies declared
    # defaults, but undeclared keys — e.g. extras carried by a resolved
    # dataset sample — must keep flowing to the background task.
    try:
        workflow_inputs = {
            **workflow_inputs,
            **validate_workflow_inputs(workflow_def, workflow_inputs),
        }
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # Re-validate after declared defaults are merged. Server-materialized
    # evaluation dataset artifacts under tenant_artifacts_dir are allowed
    # only for keys produced by _resolve_evaluation_inputs.
    if eval_enabled and eval_added_keys:
        non_eval_inputs = {
            k: v for k, v in workflow_inputs.items() if k not in eval_added_keys
        }
        eval_only_inputs = {
            k: v for k, v in workflow_inputs.items() if k in eval_added_keys
        }
        _reject_files_outside_base(workflow_def, non_eval_inputs, check_defaults=False)
        _reject_files_outside_base(
            workflow_def,
            eval_only_inputs,
            extra_allowed_dirs=(tenant_artifacts_dir,),
            check_defaults=False,
        )
    else:
        _reject_files_outside_base(workflow_def, workflow_inputs)
    return workflow_inputs, dataset_sample, dataset_meta


@router.post(
    "/run",
    response_model=WorkflowRunResponse,
    responses={
        400: {"description": "Bad Request"},
        422: {"description": "Unprocessable Entity"},
        500: {"description": "Internal Server Error"},
        501: {"description": "Not Implemented"},
        503: {"description": "Service Unavailable"},
    },
)
async def run_workflow(
    request: WorkflowRunRequest,
    background_tasks: BackgroundTasks,
    http_request: Request,
    tenant: Annotated[TenantContext | None, Depends(get_tenant_context)] = None,
) -> WorkflowRunResponse:
    """Execute a workflow asynchronously."""
    # Sanitize inputs
    await _sanitize_inputs(request, http_request.app.state)

    tenant_ctx = _resolved_tenant_context(tenant, http_request)
    adapter_name = _check_run_adapter(request)
    try:
        workflow_def = await run_blocking_io(_load_run_workflow, request.workflow)
        run_id = request.run_id or f"{workflow_def.name}-{uuid.uuid4().hex[:8]}"
        model_pack, model_pack_source = await run_blocking_io(
            _resolve_run_model_pack,
            request,
            workflow_def.name,
            adapter_name,
            run_id,
        )
        evaluation = request.evaluation
        workflow_inputs, dataset_sample, dataset_meta = await run_blocking_io(
            _prepare_run_inputs, request, workflow_def, run_id, tenant_ctx
        )

        # Bind before the task starts so a stream opened right after submit
        # is already tenant-scoped.
        if not websocket.manager.bind_run_tenant(run_id, tenant_ctx.tenant_id):
            raise HTTPException(
                status_code=409, detail=f"Run id already in use: {run_id}"
            )
        if run_registry.get(run_id) is not None:
            raise HTTPException(
                status_code=409, detail=f"Run id already active: {run_id}"
            )
        run_registry.submit(
            run_id,
            tenant_ctx.tenant_id,
            _run_and_evaluate(
                request.workflow,
                run_id,
                workflow_inputs,
                workflow_def,
                evaluation,
                dataset_sample,
                dataset_meta,
                adapter_name,
                tenant_ctx.tenant_id,
                model_override=request.model_override,
                model_pack=model_pack,
                model_pack_source=model_pack_source,
            ),
        )
        await audit_request_event(
            http_request,
            "workflow.run_requested",
            outcome="success",
            target={"workflow": workflow_def.name},
            run_id=run_id,
            tenant_id=tenant_ctx.tenant_id,
            metadata={
                "adapter": adapter_name,
                "evaluation_enabled": bool(evaluation and evaluation.enabled),
                "tenant_source": tenant_ctx.source,
                "dataset_source": (
                    evaluation.dataset_source
                    if evaluation and evaluation.enabled
                    else None
                ),
                "model_pack": (
                    {"id": model_pack.id, "version": model_pack.version}
                    if model_pack is not None
                    else None
                ),
                "model_pack_source": model_pack_source,
            },
        )
        return WorkflowRunResponse(run_id=run_id, status=StepStatus.PENDING)
    except HTTPException:
        raise
    except NoProviderConfiguredError:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


def _hydrate_step_replay_seed(
    workflow_def: WorkflowConfig,
    request: StepReplayRequest,
    tenant_ctx: TenantContext,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Build merged ``(workflow_inputs, seeded_steps)`` for a step replay.

    Precedence (lowest to highest):
    1. Historical run record (when ``source_run_id`` is provided), verified
       against tenant ownership via ``_resolve_run_or_404`` and matching
       ``workflow_name``.
    2. Session-pinned upstream step outputs (``pinned_steps``).
    3. Explicit per-step overrides (``step_output_overrides``) and
       ``workflow_inputs`` from the request body.
    """
    hydrated_inputs: dict[str, Any] = {}
    seeded_steps: dict[str, dict[str, Any]] = {}

    if request.source_run_id:
        run_path = _resolve_run_or_404(request.source_run_id, tenant_ctx)
        tenant_logger = run_logger.for_tenant(tenant_ctx.tenant_id)
        run_record = tenant_logger.load_run(run_path)
        recorded_workflow = run_record.get("workflow_name")
        if recorded_workflow and recorded_workflow != workflow_def.name:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"source_run_id {request.source_run_id!r} belongs to workflow "
                    f"{recorded_workflow!r}, expected {workflow_def.name!r}"
                ),
            )
        raw_wf_inputs = run_record.get("workflow_inputs")
        if not isinstance(raw_wf_inputs, dict):
            raw_wf_inputs = run_record.get("inputs")
        if isinstance(raw_wf_inputs, dict):
            hydrated_inputs.update(raw_wf_inputs)

        for raw_step in run_record.get("steps") or []:
            if not isinstance(raw_step, dict):
                continue
            s_name = raw_step.get("step_name")
            if not isinstance(s_name, str) or not s_name:
                continue
            raw_out = raw_step.get("output")
            if not isinstance(raw_out, dict):
                raw_out = raw_step.get("outputs")
            outputs_dict = dict(raw_out) if isinstance(raw_out, dict) else {}
            seeded_steps[s_name] = {
                "status": str(raw_step.get("status", "success")),
                "outputs": outputs_dict,
            }

    # Merge workflow_inputs on top of historical run inputs
    hydrated_inputs.update(request.workflow_inputs)

    # Apply session-pinned outputs on top of historical run step outputs
    for pinned_step_name, pinned_outputs in request.pinned_steps.items():
        if isinstance(pinned_outputs, dict):
            seeded_steps[pinned_step_name] = {
                "status": "success",
                "outputs": dict(pinned_outputs),
            }

    # Apply explicit step_output_overrides on top of historical + pinned outputs
    for override_step_name, override_outputs in request.step_output_overrides.items():
        if isinstance(override_outputs, dict):
            existing = seeded_steps.get(override_step_name, {}).get("outputs", {})
            merged_outputs = (
                {**existing, **override_outputs}
                if isinstance(existing, dict)
                else dict(override_outputs)
            )
            seeded_steps[override_step_name] = {
                "status": "success",
                "outputs": merged_outputs,
            }

    return hydrated_inputs, seeded_steps


def _safe_replay_run_id(workflow_name: str, step_name: str) -> str:
    """Return a valid, unique ephemeral run_id for a single-step replay."""
    safe_wf = re.sub(r"[^a-zA-Z0-9_-]+", "_", workflow_name)[:40] or "wf"
    safe_step = re.sub(r"[^a-zA-Z0-9_-]+", "_", step_name)[:40] or "step"
    return f"steptest-{safe_wf}-{safe_step}-{uuid.uuid4().hex[:8]}"


@router.post(
    "/workflows/{name}/steps/{step_name}/replay",
    response_model=WorkflowRunResponse,
    responses={
        400: {"description": "Bad Request"},
        404: {"description": "Not Found"},
        409: {"description": "Conflict"},
        422: {"description": "Unprocessable Entity"},
        501: {"description": "Not Implemented"},
        503: {"description": "Service Unavailable"},
    },
)
async def replay_workflow_step(
    name: str,
    step_name: str,
    request: StepReplayRequest,
    http_request: Request,
    tenant: Annotated[TenantContext | None, Depends(get_tenant_context)] = None,
) -> WorkflowRunResponse:
    """Execute a single draft workflow step asynchronously with seeded inputs."""
    _require_langchain_runtime()
    tenant_ctx = _resolved_tenant_context(tenant, http_request)

    try:
        if request.document is not None:
            workflow_def = validate_workflow_document(
                request.document, expected_name=name
            )
        else:
            workflow_def = await run_blocking_io(_load_run_workflow, name)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    target_step = next((s for s in workflow_def.steps if s.name == step_name), None)
    if target_step is None:
        raise HTTPException(
            status_code=404,
            detail=f"Step not found in workflow {workflow_def.name!r}: {step_name!r}",
        )

    hydrated_inputs, seeded_steps = await run_blocking_io(
        _hydrate_step_replay_seed, workflow_def, request, tenant_ctx
    )

    # Sanitize all hydrated, pinned, and overridden inputs before launching task.
    await _sanitize_payload(
        {
            "workflow_inputs": hydrated_inputs,
            "seeded_steps": seeded_steps,
        },
        http_request.app.state,
        source="api_replay_step",
    )

    # Enforce file-base path safety on hydrated workflow inputs, workflow
    # defaults, literal step inputs, and seeded step outputs / overrides.
    await run_blocking_io(
        _reject_files_outside_base,
        workflow_def,
        hydrated_inputs,
        seeded_steps=seeded_steps,
    )

    run_id = request.run_id or _safe_replay_run_id(workflow_def.name, step_name)

    # Resolve ambient model pack if configured (drop invalid ambient packs gracefully).
    model_pack, _ = await run_blocking_io(
        _resolve_run_model_pack,
        WorkflowRunRequest(
            workflow=workflow_def.name,
            model_override=request.model_override,
        ),
        workflow_def.name,
        "langchain",
        run_id,
    )

    # Nothing may be awaited between this check and submit(), or two requests with
    # the same run id could both pass it.
    if not websocket.manager.bind_run_tenant(run_id, tenant_ctx.tenant_id):
        raise HTTPException(status_code=409, detail=f"Run id already in use: {run_id}")
    if run_registry.get(run_id) is not None:
        raise HTTPException(status_code=409, detail=f"Run id already active: {run_id}")

    run_registry.submit(
        run_id,
        tenant_ctx.tenant_id,
        _run_single_step_replay(
            workflow_def,
            step_name,
            run_id,
            hydrated_inputs,
            seeded_steps,
            evaluate_when=request.evaluate_when,
            source_run_id=request.source_run_id,
            tenant_id=tenant_ctx.tenant_id,
            model_override=request.model_override,
            model_pack=model_pack,
        ),
    )

    await audit_request_event(
        http_request,
        "workflow.step_replay_requested",
        outcome="success",
        target={"workflow": workflow_def.name, "step": step_name},
        run_id=run_id,
        tenant_id=tenant_ctx.tenant_id,
        metadata={
            "source_run_id": request.source_run_id,
            "evaluate_when": request.evaluate_when,
            "pinned_step_count": len(request.pinned_steps),
            "override_step_count": len(request.step_output_overrides),
            "ephemeral": True,
            "tenant_source": tenant_ctx.source,
        },
    )
    return WorkflowRunResponse(run_id=run_id, status=StepStatus.PENDING)
