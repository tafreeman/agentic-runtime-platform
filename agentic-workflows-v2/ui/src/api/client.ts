import { assertShape, validateSchema } from "./responseShape";
import { stepResultSchema } from "./step_result.schema.generated";
import type {
  AgentInfo,
  ApprovalDecisionKind,
  ApprovalDecisionResponse,
  ApprovalListResponse,
  ChatRequest,
  ChatStreamEvent,
  CreateLocalDatasetRequest,
  DAGResponse,
  DAGEdgeModel,
  DAGNodeModel,
  DatasetSampleDetailResponse,
  DatasetSampleListResponse,
  EvalComparisonRequest,
  EvalComparisonResponse,
  EvaluationDatasetsResponse,
  HealthCheckResponse,
  ListEvaluationRubricsResponse,
  ListObserversResponse,
  ListPersonasResponse,
  ListToolsResponse,
  LmStudioLoadResponse,
  LocalDatasetMutationResponse,
  LocalDatasetSamplePayload,
  ModelPack,
  ModelPackCreateRequest,
  ModelPackDependenciesResponse,
  ModelPackExportResponse,
  ModelPackListResponse,
  ModelPackRef,
  ModelPackUpdateRequest,
  ModelPackValidationResponse,
  ProviderEndpointConfig,
  ProviderProbeResponse,
  ProviderSettingsResponse,
  BulkRunActionResponse,
  RunCancelResponse,
  RunDeleteResponse,
  RunCheckpointsResponse,
  RunDetail,
  RunEvaluationDetailResponse,
  RunForkRequest,
  RunForkResponse,
  RunResumePlan,
  RunResumeRequest,
  RunResumeResponse,
  RunSummary,
  RunsSummaryResponse,
  StepModelParams,
  StepReplayRequest,
  StepReplayStreamEvent,
  TierSettingsResponse,
  TierSettingsUpdateRequest,
  ListWorkflowTemplatesResponse,
  WorkflowCreateRequest,
  WorkflowCreateResponse,
  WorkflowDeleteResponse,
  WorkflowDuplicateRequest,
  WorkflowEditorDocument,
  WorkflowEditorMutationRequest,
  WorkflowEditorSaveResponse,
  WorkflowEditorValidateResponse,
  WorkflowExportResult,
  WorkflowRunRequest,
  WorkflowRunResponse,
  ModelProbeResponse,
  ModelRecommendationResponse,
  ModelSortField,
  ModelTaskCategory,
} from "./types";
import type {
  HardwareOverride,
  HardwareOverrideClearResponse,
  HardwareOverrideGetResponse,
  HardwareOverrideUpdateResponse,
} from "./hardware";

const BASE = "/api";

function toDisplayString(value: unknown): string {
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return "";
}

/** Resolve a relative API path against the page origin (browser + jsdom). */
function resolveRequestUrl(url: string): string {
  return globalThis.window !== undefined && url.startsWith("/")
    ? new URL(url, globalThis.window.location.origin).toString()
    : url;
}

/** Structured HTTP error carrying status code and optional parsed JSON detail. */
export class ApiRequestError extends Error {
  readonly status: number;
  readonly detail: unknown;

  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.name = "ApiRequestError";
    this.status = status;
    this.detail = detail;
  }
}

/** Canonical `API {status}: {text}` error for a failed HTTP response. */
async function toApiError(res: Response): Promise<ApiRequestError> {
  const text = await res.text().catch(() => res.statusText);
  let detail: unknown;
  try {
    const parsed = JSON.parse(text) as { detail?: unknown };
    detail = parsed?.detail;
  } catch {
    detail = text;
  }
  return new ApiRequestError(res.status, `API ${res.status}: ${text}`, detail);
}

async function fetchJSON<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(resolveRequestUrl(url), init);
  if (!res.ok) {
    throw await toApiError(res);
  }
  return res.json() as Promise<T>;
}

type WorkflowEditorApiResponse = {
  name: string;
  path: string;
  yaml_text: string;
  document: Record<string, unknown>;
  step_count: number;
};

type WorkflowValidationApiResponse = {
  valid: boolean;
  name: string;
  step_count: number;
  yaml_text: string;
};

function toWorkflowEditorDocument(
  response: WorkflowEditorApiResponse
): WorkflowEditorDocument {
  const document = response.document ?? {};
  const rawSteps = Array.isArray(document.steps)
    ? document.steps.filter(
        (step): step is Record<string, unknown> =>
          typeof step === "object" && step !== null
      )
    : [];

  const nodes: DAGNodeModel[] = rawSteps.map((step) => ({
    id: toDisplayString(step.name),
    agent: typeof step.agent === "string" ? step.agent : null,
    description: typeof step.description === "string" ? step.description : "",
    depends_on: Array.isArray(step.depends_on)
      ? step.depends_on.filter((value): value is string => typeof value === "string")
      : [],
    tier: typeof step.tier === "string" ? step.tier : null,
  }));

  const edges: DAGEdgeModel[] = nodes.flatMap((node) =>
    node.depends_on.map((source) => ({ source, target: node.id }))
  );

  const steps = rawSteps.map((step) => ({
    name: toDisplayString(step.name),
    agent: typeof step.agent === "string" ? step.agent : null,
    description: typeof step.description === "string" ? step.description : null,
    tier: typeof step.tier === "string" ? step.tier : null,
    depends_on: Array.isArray(step.depends_on)
      ? step.depends_on.filter((value): value is string => typeof value === "string")
      : [],
    when: typeof step.when === "string" ? step.when : null,
    loop_until: typeof step.loop_until === "string" ? step.loop_until : null,
    loop_max: typeof step.loop_max === "number" ? step.loop_max : null,
    tools: Array.isArray(step.tools)
      ? step.tools.filter((value): value is string => typeof value === "string")
      : [],
    prompt_file: typeof step.prompt_file === "string" ? step.prompt_file : null,
    model:
      typeof step.model === "string"
        ? step.model
        : typeof step.model_override === "string"
          ? step.model_override
          : null,
    persona: typeof step.persona === "string" ? step.persona : null,
    observers: Array.isArray(step.observers)
      ? step.observers.filter(
          (value): value is string => typeof value === "string"
        )
      : null,
    model_params: toStepModelParams(step.model_params),
    metadata:
      typeof step.metadata === "object" && step.metadata !== null
        ? (step.metadata as Record<string, unknown>)
        : null,
  }));

  return {
    name: response.name,
    description:
      typeof document.description === "string" ? document.description : "",
    source: response.yaml_text,
    nodes,
    edges,
    steps,
    document,
    metadata:
      typeof document.metadata === "object" && document.metadata !== null
        ? (document.metadata as Record<string, unknown>)
        : null,
    read_only: false,
    updated_at: null,
  };
}

function toStepModelParams(value: unknown): StepModelParams | null {
  if (typeof value !== "object" || value === null) return null;
  const raw = value as Record<string, unknown>;
  const params: StepModelParams = {};
  if (typeof raw.temperature === "number") params.temperature = raw.temperature;
  if (typeof raw.top_p === "number") params.top_p = raw.top_p;
  if (typeof raw.max_tokens === "number") params.max_tokens = raw.max_tokens;
  return Object.keys(params).length > 0 ? params : null;
}

/** List available workflow names. */
export function listWorkflows(): Promise<{ workflows: string[] }> {
  return fetchJSON(`${BASE}/workflows`);
}

/** List curated starter workflow templates. */
export function listWorkflowTemplates(): Promise<ListWorkflowTemplatesResponse> {
  return fetchJSON(`${BASE}/workflows/templates`);
}

/** Create a new workflow definition on disk. */
export function createWorkflow(
  request: WorkflowCreateRequest
): Promise<WorkflowCreateResponse> {
  return fetchJSON(`${BASE}/workflows`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
}

/** Download a workflow definition as a raw YAML Blob. */
export async function exportWorkflow(
  name: string
): Promise<WorkflowExportResult> {
  const res = await fetch(
    resolveRequestUrl(`${BASE}/workflows/${encodeURIComponent(name)}/export`)
  );
  if (!res.ok) {
    throw await toApiError(res);
  }
  const blob = await res.blob();
  const filename = parseContentDispositionFilename(
    res.headers?.get("Content-Disposition") ?? null,
    `${name}.yaml`
  );
  return { blob, filename };
}

/** Duplicate an existing workflow definition under a new unique name. */
export function duplicateWorkflow(
  name: string,
  request: WorkflowDuplicateRequest
): Promise<WorkflowCreateResponse> {
  return fetchJSON(`${BASE}/workflows/${encodeURIComponent(name)}/duplicate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
}

/** Delete an existing workflow definition from disk. */
export function deleteWorkflow(name: string): Promise<WorkflowDeleteResponse> {
  return fetchJSON(`${BASE}/workflows/${encodeURIComponent(name)}`, {
    method: "DELETE",
  });
}

/** Get DAG structure for a workflow. */
export function getWorkflowDAG(name: string): Promise<DAGResponse> {
  return fetchJSON(`${BASE}/workflows/${encodeURIComponent(name)}/dag`);
}

/** Load editable workflow state for the builder UI. */
export function getWorkflowEditor(name: string): Promise<WorkflowEditorDocument> {
  return fetchJSON<WorkflowEditorApiResponse>(
    `${BASE}/workflows/${encodeURIComponent(name)}/editor`
  ).then(toWorkflowEditorDocument);
}

/** Save edited workflow source. */
export function saveWorkflowEditor(
  name: string,
  request: WorkflowEditorMutationRequest
): Promise<WorkflowEditorSaveResponse> {
  return fetchJSON<WorkflowEditorApiResponse>(`${BASE}/workflows/${encodeURIComponent(name)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ yaml_text: request.source }),
  }).then((workflow) => ({
    saved: true,
    workflow: {
      ...toWorkflowEditorDocument(workflow),
      updated_at: new Date().toISOString(),
    },
  }));
}

/** Save a structured workflow document (JSON form of the YAML). */
export function saveWorkflowEditorDocument(
  name: string,
  document: Record<string, unknown>
): Promise<WorkflowEditorSaveResponse> {
  return fetchJSON<WorkflowEditorApiResponse>(
    `${BASE}/workflows/${encodeURIComponent(name)}`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ document }),
    }
  ).then((workflow) => ({
    saved: true,
    workflow: {
      ...toWorkflowEditorDocument(workflow),
      updated_at: new Date().toISOString(),
    },
  }));
}

/** Validate edited workflow source without saving. */
export function validateWorkflowEditor(
  name: string,
  request: WorkflowEditorMutationRequest
): Promise<WorkflowEditorValidateResponse> {
  return fetchJSON<WorkflowValidationApiResponse>(`${BASE}/workflows/validate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source: request.source, name }),
  }).then((response) => ({
    valid: response.valid,
    issues: [],
    workflow: {
      name: response.name,
      description: "",
      source: response.yaml_text,
      nodes: [],
      edges: [],
      steps: [],
      metadata: null,
      read_only: false,
      updated_at: null,
    },
  }));
}

/** Validate a structured workflow document without saving. */
export function validateWorkflowEditorDocument(
  name: string,
  document: Record<string, unknown>
): Promise<WorkflowEditorValidateResponse> {
  return fetchJSON<WorkflowValidationApiResponse>(`${BASE}/workflows/validate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ document, name }),
  }).then((response) => ({
    valid: response.valid,
    issues: [],
    workflow: {
      name: response.name,
      description: "",
      source: response.yaml_text,
      nodes: [],
      edges: [],
      steps: [],
      metadata: null,
      read_only: false,
      updated_at: null,
    },
  }));
}

export interface ListRunsParams {
  workflow?: string;
  limit?: number;
  cursor?: string;
  status?: string;
  q?: string;
  since?: string;
  until?: string;
  includeTotal?: boolean;
}

export interface ListRunsPage {
  items: RunSummary[];
  nextCursor: string | null;
  totalMatched: number | null;
}

export type RunExportFormat = "json" | "csv";

export interface ExportDownloadResult {
  blob: Blob;
  filename: string;
  truncated: boolean;
  totalMatched: number | null;
}

function buildRunFilterParams(params: ListRunsParams): URLSearchParams {
  const search = new URLSearchParams();
  if (params.workflow) search.set("workflow", params.workflow);
  if (params.limit !== undefined) search.set("limit", String(params.limit));
  if (params.cursor) search.set("cursor", params.cursor);
  if (params.status && params.status !== "all") search.set("status", params.status);
  if (params.q && params.q.trim()) search.set("q", params.q.trim());
  if (params.since) search.set("since", params.since);
  if (params.until) search.set("until", params.until);
  if (params.includeTotal === false) search.set("include_total", "false");
  return search;
}

function parseContentDispositionFilename(
  header: string | null,
  fallback: string,
): string {
  if (!header) return fallback;
  const quoted = /filename="([^"]+)"/i.exec(header);
  if (quoted?.[1]) return quoted[1];
  const bare = /filename=([^;\s]+)/i.exec(header);
  return bare?.[1] ?? fallback;
}

/** List past runs (backward-compatible array helper). */
export function listRuns(workflow?: string, limit = 50): Promise<RunSummary[]> {
  const params = buildRunFilterParams({ workflow, limit });
  return fetchJSON(`${BASE}/runs?${params}`);
}

/** List past runs with cursor pagination headers and server-side filters. */
export async function listRunsPage(
  params: ListRunsParams = {},
): Promise<ListRunsPage> {
  const search = buildRunFilterParams({ limit: 50, ...params });
  const res = await fetch(resolveRequestUrl(`${BASE}/runs?${search}`));
  if (!res.ok) {
    throw await toApiError(res);
  }
  const items = (await res.json()) as RunSummary[];
  const nextCursor = res.headers?.get("X-Next-Cursor") || null;
  const totalHeader = res.headers?.get("X-Total-Matched");
  const parsedTotal = totalHeader !== null && totalHeader !== undefined
    ? Number.parseInt(totalHeader, 10)
    : Number.NaN;
  const totalMatched = Number.isFinite(parsedTotal)
    ? parsedTotal
    : params.includeTotal === false
      ? null
      : items.length;
  return {
    items,
    nextCursor,
    totalMatched,
  };
}

/** Export filtered run summaries as a downloadable JSON or CSV blob. */
export async function exportRuns(
  format: RunExportFormat,
  params: Omit<ListRunsParams, "limit" | "cursor" | "includeTotal"> = {},
): Promise<ExportDownloadResult> {
  const search = buildRunFilterParams(params);
  search.set("format", format);
  const res = await fetch(resolveRequestUrl(`${BASE}/runs/export?${search}`));
  if (!res.ok) {
    throw await toApiError(res);
  }
  const blob = await res.blob();
  const filename = parseContentDispositionFilename(
    res.headers?.get("Content-Disposition") ?? null,
    `runs-export.${format}`,
  );
  const truncated = res.headers?.get("X-Export-Truncated") === "true";
  const totalHeader = res.headers?.get("X-Total-Matched");
  const parsedTotal = totalHeader !== null && totalHeader !== undefined
    ? Number.parseInt(totalHeader, 10)
    : Number.NaN;
  return {
    blob,
    filename,
    truncated,
    totalMatched: Number.isFinite(parsedTotal) ? parsedTotal : null,
  };
}

/** Export a single run trace as JSON (full record) or CSV (per-step table). */
export async function exportRunTrace(
  filename: string,
  format: RunExportFormat,
): Promise<ExportDownloadResult> {
  const url = `${BASE}/runs/${encodeURIComponent(filename)}/export?format=${encodeURIComponent(format)}`;
  const res = await fetch(resolveRequestUrl(url));
  if (!res.ok) {
    throw await toApiError(res);
  }
  const blob = await res.blob();
  const fallback =
    format === "csv"
      ? `${filename.replace(/\.json$/i, "")}-steps.csv`
      : `${filename.replace(/\.json$/i, "")}.json`;
  const downloadName = parseContentDispositionFilename(
    res.headers?.get("Content-Disposition") ?? null,
    fallback,
  );
  return {
    blob,
    filename: downloadName,
    truncated: false,
    totalMatched: null,
  };
}

/** Trigger a browser file download for an exported Blob. */
export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  link.remove();
  // Defer revocation slightly so the browser starts the download first.
  globalThis.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const RUN_DETAIL_ENDPOINT = "GET /api/runs/{filename}";

/**
 * StepResultRecord, with only the fields every stored step has ever carried
 * marked required. The server returns older on-disk steps raw when they fail
 * read-time validation (see `_revalidate_steps` in server/routes/runs.py),
 * and those can lack `input`/`output`; fields that are present must still
 * have the schema's types.
 */
const RUN_DETAIL_STEP_SCHEMA = {
  ...stepResultSchema,
  required: ["step_name", "status"],
};

/**
 * Get full run detail.
 *
 * The body is checked before the views see it: it must be an object whose
 * `steps` is an array of records matching the committed StepResultRecord
 * schema (see RUN_DETAIL_STEP_SCHEMA for the legacy allowance). A mismatch
 * throws {@link ApiResponseShapeError} naming each path.
 */
export async function getRunDetail(filename: string): Promise<RunDetail> {
  const body = await fetchJSON<unknown>(
    `${BASE}/runs/${encodeURIComponent(filename)}`
  );
  assertShape(
    RUN_DETAIL_ENDPOINT,
    validateSchema(body, {
      type: "object",
      required: ["steps"],
      properties: { steps: { type: "array" } },
    })
  );
  const steps = (body as { steps: unknown[] }).steps;
  assertShape(
    RUN_DETAIL_ENDPOINT,
    steps.flatMap((step, index) =>
      validateSchema(step, RUN_DETAIL_STEP_SCHEMA, `steps[${index}]`)
    )
  );
  return body as RunDetail;
}

export interface GetRunsSummaryOptions {
  workflow?: string;
  q?: string;
  since?: string;
  until?: string;
}

/** Get aggregate run stats, optionally scoped by workflow, search query, and date bounds. */
export function getRunsSummary(
  workflowOrOptions?: string | GetRunsSummaryOptions
): Promise<RunsSummaryResponse> {
  const options: GetRunsSummaryOptions =
    typeof workflowOrOptions === "string"
      ? { workflow: workflowOrOptions }
      : (workflowOrOptions ?? {});
  const params = new URLSearchParams();
  if (options.workflow) params.set("workflow", options.workflow);
  if (options.q?.trim()) params.set("q", options.q.trim());
  if (options.since) params.set("since", options.since);
  if (options.until) params.set("until", options.until);
  const qs = params.toString();
  return fetchJSON(`${BASE}/runs/summary${qs ? `?${qs}` : ""}`);
}

/** Inspect checkpoint availability and build a failed-step resume plan. */
export function getRunResumePlan(runId: string): Promise<RunResumePlan> {
  return fetchJSON(`${BASE}/runs/${encodeURIComponent(runId)}/resume-plan`);
}

/** Resume a failed run from its active checkpoint. */
export function resumeRun(
  runId: string,
  request: RunResumeRequest = {}
): Promise<RunResumeResponse> {
  return fetchJSON(`${BASE}/runs/${encodeURIComponent(runId)}/resume`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
}

export interface GetRunCheckpointsOptions {
  includeSnapshots?: boolean;
  checkFiles?: boolean;
}

/** List every step of a run with live checkpoint and run-log forkability. */
export function getRunCheckpoints(
  runId: string,
  options?: GetRunCheckpointsOptions
): Promise<RunCheckpointsResponse> {
  const params = new URLSearchParams();
  if (options?.includeSnapshots !== undefined) {
    params.set("include_snapshots", String(options.includeSnapshots));
  }
  if (options?.checkFiles !== undefined) {
    params.set("check_files", String(options.checkFiles));
  }
  const qs = params.toString();
  return fetchJSON(
    `${BASE}/runs/${encodeURIComponent(runId)}/checkpoints${qs ? `?${qs}` : ""}`
  );
}

/** Fork a historical run from an arbitrary step without mutating the parent. */
export function forkRun(
  runId: string,
  request: RunForkRequest
): Promise<RunForkResponse> {
  return fetchJSON(`${BASE}/runs/${encodeURIComponent(runId)}/fork`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
}

/** Trigger a workflow run. */
export function runWorkflow(
  request: WorkflowRunRequest
): Promise<WorkflowRunResponse> {
  return fetchJSON(`${BASE}/run`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
}

/** Request cooperative cancellation for an active workflow run. */
export function cancelRun(runId: string): Promise<RunCancelResponse> {
  return fetchJSON(`${BASE}/runs/${encodeURIComponent(runId)}/cancel`, {
    method: "POST",
  });
}

/** Delete a single persisted non-active run file. */
export function deleteRun(filename: string): Promise<RunDeleteResponse> {
  return fetchJSON(`${BASE}/runs/${encodeURIComponent(filename)}`, {
    method: "DELETE",
  });
}

/** The server refuses a bulk request with more ids than this. */
const BULK_RUN_LIMIT = 200;

/**
 * Send a bulk run action in batches the server accepts and add up the results.
 * "Select all" covers every loaded page, so a selection can pass the limit.
 */
async function postBulkRunAction(
  path: string,
  field: "run_ids" | "filenames",
  ids: string[]
): Promise<BulkRunActionResponse> {
  const combined: BulkRunActionResponse = {
    succeeded: [],
    skipped: [],
    failed: [],
    total: 0,
    succeeded_count: 0,
    skipped_count: 0,
    failed_count: 0,
  };
  for (let start = 0; start < ids.length; start += BULK_RUN_LIMIT) {
    const batch = await fetchJSON<BulkRunActionResponse>(`${BASE}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ [field]: ids.slice(start, start + BULK_RUN_LIMIT) }),
    });
    combined.succeeded.push(...batch.succeeded);
    combined.skipped.push(...batch.skipped);
    combined.failed.push(...batch.failed);
    combined.total += batch.total;
    combined.succeeded_count += batch.succeeded_count;
    combined.skipped_count += batch.skipped_count;
    combined.failed_count += batch.failed_count;
  }
  return combined;
}

/** Ask the server to stop each active run. */
export function bulkCancelRuns(runIds: string[]): Promise<BulkRunActionResponse> {
  return postBulkRunAction("/runs/bulk-cancel", "run_ids", runIds);
}

/** Delete the saved file of each finished run. */
export function bulkDeleteRuns(
  filenames: string[]
): Promise<BulkRunActionResponse> {
  return postBulkRunAction("/runs/bulk-delete", "filenames", filenames);
}

/** List repository and local datasets for evaluation mode. */
export function listEvaluationDatasets(): Promise<EvaluationDatasetsResponse> {
  return fetchJSON(`${BASE}/eval/datasets`);
}

/** Create a tenant-scoped local JSON dataset (with an optional initial sample). */
export function createLocalDataset(
  request: CreateLocalDatasetRequest
): Promise<LocalDatasetMutationResponse> {
  return fetchJSON(`${BASE}/eval/datasets/local`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
}

/** Append a curated sample to an existing tenant-scoped local dataset. */
export function appendLocalDatasetSample(
  datasetId: string,
  sample: LocalDatasetSamplePayload
): Promise<LocalDatasetMutationResponse> {
  const encodedDatasetId = datasetId
    .split("/")
    .map((segment) => encodeURIComponent(segment))
    .join("/");
  return fetchJSON(`${BASE}/eval/datasets/local/${encodedDatasetId}/samples`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(sample),
  });
}

/** List registered rubric identifiers from workflow definitions. */
export function listEvaluationRubrics(): Promise<ListEvaluationRubricsResponse> {
  return fetchJSON(`${BASE}/eval/rubrics`);
}

/** List available agents. */
export function listAgents(): Promise<{ agents: AgentInfo[] }> {
  return fetchJSON(`${BASE}/agents`);
}

/** Get full rubric evaluation detail for a scored run. */
export function getRunEvaluationDetail(
  filename: string
): Promise<RunEvaluationDetailResponse> {
  return fetchJSON(`${BASE}/runs/${encodeURIComponent(filename)}/evaluation`);
}

/** Re-score a previously-completed run by replaying its captured log. */
export function evaluateRun(
  filename: string
): Promise<RunEvaluationDetailResponse> {
  return fetchJSON(`${BASE}/runs/${encodeURIComponent(filename)}/evaluate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({}),
  });
}

function encodeDatasetPath(datasetSource: string, datasetId: string): string {
  const encodedDatasetId = datasetId
    .split("/")
    .map((segment) => encodeURIComponent(segment))
    .join("/");

  return `${encodeURIComponent(datasetSource)}/${encodedDatasetId}`;
}

/** List paginated dataset sample summaries. */
export function listDatasetSamples(
  datasetSource: string,
  datasetId: string,
  offset = 0,
  limit = 20,
  workflow?: string
): Promise<DatasetSampleListResponse> {
  const params = new URLSearchParams({
    offset: String(offset),
    limit: String(limit),
  });
  if (workflow) params.set("workflow", workflow);
  const datasetPath = encodeDatasetPath(datasetSource, datasetId);
  return fetchJSON(
    `${BASE}/eval/datasets/${datasetPath}/samples?${params}`
  );
}

/** Get full detail for a single dataset sample. */
export function getDatasetSampleDetail(
  datasetSource: string,
  datasetId: string,
  sampleIndex: number,
  workflow?: string
): Promise<DatasetSampleDetailResponse> {
  const params = new URLSearchParams();
  if (workflow) params.set("workflow", workflow);
  const queryString = params.toString();
  const datasetPath = encodeDatasetPath(datasetSource, datasetId);
  const url = `${BASE}/eval/datasets/${datasetPath}/samples/${sampleIndex}`;
  return fetchJSON(queryString ? `${url}?${queryString}` : url);
}

/** Get local hardware-aware model recommendations. */
export function getModelRecommendations(
  category: ModelTaskCategory | "all" = "all",
  sortBy: ModelSortField = "downloads",
): Promise<ModelRecommendationResponse> {
  const params = new URLSearchParams({ category, sort_by: sortBy });
  return fetchJSON(`${BASE}/model-finder/recommendations?${params}`);
}

/**
 * Re-probe LLM providers and load the full known model catalog with per-model
 * tier and live availability. Drives the model-router "rescan".
 */
export function probeModels(): Promise<ModelProbeResponse> {
  return fetchJSON(`${BASE}/models/probe`);
}

/** Load one downloaded LM Studio model into memory through its native v1 API. */
export function loadLmStudioModel(model: string): Promise<LmStudioLoadResponse> {
  return fetchJSON(`${BASE}/models/lmstudio/load`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model }),
  });
}

// ---------------------------------------------------------------------------
// Shared Server-Sent Events (SSE) stream reader
// ---------------------------------------------------------------------------

/** SSE frame delimiter ("data: <json>\n\n"). */
const SSE_FRAME_SEPARATOR = "\n\n";

/** Line prefix carrying the JSON payload inside one SSE frame ("data:"). */
const SSE_DATA_PREFIX = "data:";

/** Normalize CRLF and CR line endings to LF per the SSE specification. */
function normalizeSseLineEndings(text: string): string {
  return text.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
}

/**
 * Parse one SSE frame and forward its JSON payload to `onEvent`.
 * Malformed JSON payloads are delegated to `onParseError` (or dropped silently
 * when omitted) rather than crashing the stream.
 */
function emitSseFrame<T>(
  frame: string,
  onEvent: (event: T) => void,
  onParseError?: (error: unknown, payload: string) => void,
): void {
  const payload = frame
    .split("\n")
    .filter((line) => line.startsWith(SSE_DATA_PREFIX))
    // Per the SSE spec a single space after "data:" is optional — strip it.
    .map((line) => {
      const value = line.slice(SSE_DATA_PREFIX.length);
      return value.startsWith(" ") ? value.slice(1) : value;
    })
    .join("\n");
  if (payload.trim() === "") return;
  let parsed: T;
  try {
    parsed = JSON.parse(payload) as T;
  } catch (error) {
    onParseError?.(error, payload);
    return;
  }
  onEvent(parsed);
}

/** Drain all complete `\n\n`-delimited SSE frames from a normalized buffer. */
function drainSseFrames<T>(
  buffer: string,
  onEvent: (event: T) => void,
  onParseError?: (error: unknown, payload: string) => void,
): string {
  let remaining = buffer;
  let boundary = remaining.indexOf(SSE_FRAME_SEPARATOR);
  while (boundary !== -1) {
    emitSseFrame(remaining.slice(0, boundary), onEvent, onParseError);
    remaining = remaining.slice(boundary + SSE_FRAME_SEPARATOR.length);
    boundary = remaining.indexOf(SSE_FRAME_SEPARATOR);
  }
  return remaining;
}

/** Parse a complete SSE text payload, including any trailing unterminated frame. */
function emitSseText<T>(
  text: string,
  onEvent: (event: T) => void,
  onParseError?: (error: unknown, payload: string) => void,
): void {
  const remaining = drainSseFrames(
    normalizeSseLineEndings(text),
    onEvent,
    onParseError,
  );
  if (remaining.trim() !== "") {
    emitSseFrame(remaining, onEvent, onParseError);
  }
}

/**
 * Consume an SSE `ReadableStream<Uint8Array>`, emitting parsed JSON events as
 * frames arrive, flushing the UTF-8 decoder at EOF, and releasing the reader
 * lock in `finally`.
 */
async function readSseStream<T>(
  body: ReadableStream<Uint8Array>,
  onEvent: (event: T) => void,
  onParseError?: (error: unknown, payload: string) => void,
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      // Normalize CRLF/CR to LF (the SSE spec allows all three line endings,
      // and a rewriting proxy may re-terminate lines) before frame splitting.
      // A CRLF pair split across chunks still converges: the trailing "\r"
      // becomes "\n" now and the next chunk's leading "\n" completes the
      // separator, leaving only an ignorable blank line.
      buffer += decoder.decode(value, { stream: true });
      buffer = normalizeSseLineEndings(buffer);
      buffer = drainSseFrames(buffer, onEvent, onParseError);
    }

    // Flush the decoder remainder plus any final unterminated frame.
    buffer += decoder.decode();
    emitSseText(buffer, onEvent, onParseError);
  } finally {
    reader.releaseLock?.();
  }
}

// ---------------------------------------------------------------------------
// Chat playground streaming — POST /api/chat (SSE over fetch)
// ---------------------------------------------------------------------------

/**
 * Stream a direct chat completion from POST /api/chat.
 *
 * The endpoint routes straight to the requested model (no tier selection)
 * and always answers HTTP 200 with `text/event-stream` frames; each parsed
 * `ChatStreamEvent` is forwarded to `onEvent`. Provider failures (missing
 * key, 401, 429, connection refused) arrive as in-stream `error` events —
 * the returned promise only rejects on transport-level failures (non-2xx
 * status, missing body, aborted signal).
 */
export async function sendChat(
  request: ChatRequest,
  onEvent: (event: ChatStreamEvent) => void,
  options: { signal?: AbortSignal } = {}
): Promise<void> {
  const res = await fetch(resolveRequestUrl(`${BASE}/chat`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
    signal: options.signal,
  });
  if (!res.ok) {
    throw await toApiError(res);
  }
  if (!res.body) {
    throw new Error("API chat stream: response has no readable body");
  }

  await readSseStream(res.body, onEvent, (error, payload) => {
    // Malformed stream frame — log & drop rather than crash the stream
    // (mirrors the WebSocket channel's malformed-frame convention).
    console.warn(
      "[chat] parse error:",
      error,
      "payload preview:",
      payload.slice(0, 200),
    );
  });
}

/** List pre-canned personas for the node persona picker. */
export function listPersonas(): Promise<ListPersonasResponse> {
  return fetchJSON(`${BASE}/personas`);
}

/** List tools available for per-step allowlisting. */
export function listTools(): Promise<ListToolsResponse> {
  return fetchJSON(`${BASE}/tools`);
}

/** List observer channels a step can enable. */
export function listObservers(): Promise<ListObserversResponse> {
  return fetchJSON(`${BASE}/observers`);
}

/** Get user-configured provider endpoints. */
export function getProviderSettings(): Promise<ProviderSettingsResponse> {
  return fetchJSON(`${BASE}/settings/providers`);
}

/** Replace the provider endpoint list. */
export function putProviderSettings(
  providers: ProviderEndpointConfig[]
): Promise<ProviderSettingsResponse> {
  return fetchJSON(`${BASE}/settings/providers`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ providers }),
  });
}

/** Run a focused, server-side provider connection test. */
export function probeProvider(providerId: string): Promise<ProviderProbeResponse> {
  return fetchJSON(
    `${BASE}/settings/providers/${encodeURIComponent(providerId)}/probe`,
    { method: "POST" }
  );
}

/** Get tier rankings and model capability tags. */
export function getTierSettings(): Promise<TierSettingsResponse> {
  return fetchJSON(`${BASE}/settings/tiers`);
}

/** Update tier rerank overrides and/or capability tags (merge-per-key). */
export function putTierSettings(
  update: TierSettingsUpdateRequest
): Promise<TierSettingsResponse> {
  return fetchJSON(`${BASE}/settings/tiers`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(update),
  });
}

/** List immutable model-pack versions and current bindings. */
export function listModelPacks(): Promise<ModelPackListResponse> {
  return fetchJSON(`${BASE}/settings/model-packs`);
}

/** Create the first version of a named model pack. */
export function createModelPack(
  request: ModelPackCreateRequest
): Promise<ModelPack> {
  return fetchJSON(`${BASE}/settings/model-packs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
}

/** Append an immutable version to an existing model pack. */
export function versionModelPack(
  packId: string,
  request: ModelPackUpdateRequest
): Promise<ModelPack> {
  return fetchJSON(`${BASE}/settings/model-packs/${encodeURIComponent(packId)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
}

/** Duplicate one exact pack version under a new stable id. */
export function duplicateModelPack(
  ref: ModelPackRef,
  request: { new_id: string; name: string; description?: string }
): Promise<ModelPack> {
  return fetchJSON(
    `${BASE}/settings/model-packs/${encodeURIComponent(ref.id)}/duplicate?version=${ref.version}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source: ref, ...request }),
    }
  );
}

/** Validate and dry-run one exact pack version. */
export function validateModelPack(
  ref: ModelPackRef
): Promise<ModelPackValidationResponse> {
  return fetchJSON(
    `${BASE}/settings/model-packs/${encodeURIComponent(ref.id)}/validate?version=${ref.version}`,
    { method: "POST" }
  );
}

/** Activate one exact pack version as the global UI default. */
export function activateModelPack(ref: ModelPackRef): Promise<ModelPackListResponse> {
  return fetchJSON(
    `${BASE}/settings/model-packs/${encodeURIComponent(ref.id)}/activate?version=${ref.version}`,
    { method: "POST" }
  );
}

/** Clear the global model-pack activation and restore default routing. */
export function deactivateModelPack(): Promise<ModelPackListResponse> {
  return fetchJSON(`${BASE}/settings/model-packs/active`, { method: "DELETE" });
}

/** Bind one exact pack version to a workflow. */
export function bindModelPack(
  ref: ModelPackRef,
  workflowName: string
): Promise<ModelPackListResponse> {
  return fetchJSON(
    `${BASE}/settings/model-packs/${encodeURIComponent(ref.id)}/bindings/${encodeURIComponent(workflowName)}?version=${ref.version}`,
    { method: "PUT" }
  );
}

/** Remove a workflow's instance-scoped model-pack binding. */
export function clearModelPackBinding(
  workflowName: string
): Promise<ModelPackListResponse> {
  return fetchJSON(
    `${BASE}/settings/model-packs/bindings/${encodeURIComponent(workflowName)}`,
    { method: "DELETE" }
  );
}

/** List pack dependencies before archival. */
export function getModelPackDependencies(
  ref: ModelPackRef
): Promise<ModelPackDependenciesResponse> {
  return fetchJSON(
    `${BASE}/settings/model-packs/${encodeURIComponent(ref.id)}/dependencies?version=${ref.version}`
  );
}

/** Archive one unbound pack version. */
export function archiveModelPack(ref: ModelPackRef): Promise<ModelPack> {
  return fetchJSON(
    `${BASE}/settings/model-packs/${encodeURIComponent(ref.id)}/archive?version=${ref.version}`,
    { method: "POST" }
  );
}

/** Export one exact pack version through the versioned schema. */
export function exportModelPack(
  ref: ModelPackRef
): Promise<ModelPackExportResponse> {
  return fetchJSON(
    `${BASE}/settings/model-packs/${encodeURIComponent(ref.id)}/export?version=${ref.version}`
  );
}

/** Import a validated versioned pack document. */
export function importModelPack(
  request: { schema_version: 1; pack: ModelPackCreateRequest }
): Promise<ModelPack> {
  return fetchJSON(`${BASE}/settings/model-packs/import`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
}

/** Score two completed runs under one rubric, head-to-head. */
export function compareRuns(
  request: EvalComparisonRequest
): Promise<EvalComparisonResponse> {
  return fetchJSON(`${BASE}/eval/compare`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
}

/** Health check. */
export function healthCheck(): Promise<HealthCheckResponse> {
  return fetchJSON(`${BASE}/health`);
}

// ---------------------------------------------------------------------------
// Hardware profile override — /api/model-finder/profile-override
// ---------------------------------------------------------------------------

/** Get the persisted hardware override, if any. */
export function getHardwareOverride(): Promise<HardwareOverrideGetResponse> {
  return fetchJSON(`${BASE}/model-finder/profile-override`);
}

/** Persist a hardware override and get the re-derived system profile back. */
export function putHardwareOverride(
  override: HardwareOverride,
): Promise<HardwareOverrideUpdateResponse> {
  return fetchJSON(`${BASE}/model-finder/profile-override`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(override),
  });
}

/** Clear the hardware override, reverting to live-detected hardware. */
export function deleteHardwareOverride(): Promise<HardwareOverrideClearResponse> {
  return fetchJSON(`${BASE}/model-finder/profile-override`, {
    method: "DELETE",
  });
}

// ---------------------------------------------------------------------------
// Live run tool approvals — /api/runs/{run_id}/approvals (ADR-067)
// ---------------------------------------------------------------------------

/** List pending tool-call approval requests for a live run. */
export function listRunApprovals(runId: string): Promise<ApprovalListResponse> {
  return fetchJSON(`${BASE}/runs/${encodeURIComponent(runId)}/approvals`);
}

/** Submit an approve or deny decision for a waiting tool call. */
export function submitApprovalDecision(
  runId: string,
  approvalId: string,
  decision: ApprovalDecisionKind,
): Promise<ApprovalDecisionResponse> {
  return fetchJSON(
    `${BASE}/runs/${encodeURIComponent(runId)}/approvals/${encodeURIComponent(approvalId)}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision }),
    },
  );
}

// ---------------------------------------------------------------------------
// Single-step replay — POST /api/workflows/{name}/steps/{step_name}/replay
// ---------------------------------------------------------------------------

/** Start an asynchronous single-step replay from a draft workflow document. */
export function replayWorkflowStep(
  workflowName: string,
  stepName: string,
  request: StepReplayRequest,
): Promise<WorkflowRunResponse> {
  return fetchJSON(
    `${BASE}/workflows/${encodeURIComponent(workflowName)}/steps/${encodeURIComponent(stepName)}/replay`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
    },
  );
}

/** Stream SSE execution events for an active run via GET /api/runs/{run_id}/stream. */
export async function streamRunEvents(
  runId: string,
  onEvent: (event: StepReplayStreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(
    resolveRequestUrl(`${BASE}/runs/${encodeURIComponent(runId)}/stream`),
    {
      headers: { Accept: "text/event-stream" },
      signal,
    },
  );
  if (!res.ok) {
    throw await toApiError(res);
  }
  if (!res.body) {
    emitSseText(await res.text(), onEvent);
    return;
  }

  await readSseStream(res.body, onEvent);
}
