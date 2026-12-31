# Runtime API contracts

This page lists the runtime backend routes that the dashboard and other clients
use, with notes on the ones whose behavior isn't obvious from the schema. In the
standard development setup the base URL is `http://localhost:8010`, and a running
server describes itself at these addresses:

- OpenAPI document: `GET /openapi.json`, the source of truth for request and
  response schemas
- Swagger UI: `GET /docs`
- ReDoc: `GET /redoc`

**Authentication.** When `AGENTIC_API_KEY` is set, protected endpoints require
the key in one of the following request headers:

- `Authorization: Bearer <key>`
- `X-API-Key: <key>`

The `/api/health` prefix (including `/api/health/ready`), `/docs`,
`/openapi.json`, and `/redoc` skip API-key authentication. Every path outside
`/api/` also skips it, which includes the static UI, `/metrics`, and `/ws/*`,
although the WebSocket handlers authenticate for themselves.
[Configuration](configuration.md#http-authentication) covers OIDC (OpenID
Connect), and [Server internals](deep-dive-server.md) explains how
authentication, throttling, and sanitization work.

## Route map

### Health and catalogs

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/health` | Liveness: is the process running |
| `GET` | `/api/health/ready` | Readiness: are required dependencies ready |
| `GET` | `/api/agents` | List configured agents |
| `GET` | `/api/personas` | List available personas |
| `GET` | `/api/tools` | List tools that workflow steps may allow |
| `GET` | `/api/observers` | List available observers |

### Models, chat, and settings

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/models/probe` | Probe configured model providers |
| `POST` | `/api/models/lmstudio/load` | Ask LM Studio to load a local model |
| `POST` | `/api/chat` | Stream a model or tier-based chat response |
| `GET`, `PUT` | `/api/settings/providers` | Read or replace saved provider settings |
| `POST` | `/api/settings/providers/{provider_id}/probe` | Test one saved provider |
| `GET`, `PUT` | `/api/settings/tiers` | Read or replace tier routing settings |
| `GET`, `POST` | `/api/settings/model-packs` | List or create model packs |
| `PUT` | `/api/settings/model-packs/{pack_id}` | Create a new version of a model pack |
| `POST` | `/api/settings/model-packs/{pack_id}/duplicate` | Copy a model pack |
| `POST` | `/api/settings/model-packs/{pack_id}/validate` | Validate a model pack |
| `POST` | `/api/settings/model-packs/{pack_id}/activate` | Make a model pack active |
| `DELETE` | `/api/settings/model-packs/active` | Clear the active model pack |
| `PUT` | `/api/settings/model-packs/{pack_id}/bindings/{workflow_name}` | Bind a model pack to one workflow |
| `DELETE` | `/api/settings/model-packs/bindings/{workflow_name}` | Clear a workflow-specific binding |
| `GET` | `/api/settings/model-packs/{pack_id}/dependencies` | Find runs and bindings that use a model pack |
| `POST` | `/api/settings/model-packs/{pack_id}/archive` | Archive an unused model pack |
| `GET` | `/api/settings/model-packs/{pack_id}/export` | Export a model pack |
| `POST` | `/api/settings/model-packs/import` | Import a model pack |

The server persists provider and tier configuration in
`.agentic_ui_settings.json` at the repository root, and you can override that
location with `AGENTIC_UI_SETTINGS_PATH`. Secrets stay in environment variables,
and the settings API never returns secret values.

### Model finder

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/model-finder/profile` | Inspect the detected hardware profile |
| `GET`, `PUT`, `DELETE` | `/api/model-finder/profile-override` | Read, set, or remove a hardware override |
| `GET` | `/api/model-finder/recommendations` | Rank local models for the current profile and filters |

### Workflows and execution

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/workflows` | List discovered workflows |
| `GET` | `/api/adapters` | List execution adapters |
| `GET` | `/api/workflows/{name}/dag` | Return the workflow graph, plus the input schema for the run form |
| `GET` | `/api/workflows/{name}/capabilities` | Return declared input and output capabilities (used for dataset matching, not engine support) |
| `GET` | `/api/workflows/{name}/editor` | Return an editable workflow document |
| `PUT` | `/api/workflows/{name}` | Validate and save a workflow document |
| `DELETE` | `/api/workflows/{name}` | Delete a workflow definition for good (saved runs stay) |
| `GET` | `/api/workflows/{name}/export` | Download the workflow as YAML |
| `POST` | `/api/workflows/{name}/duplicate` | Copy a workflow under a new name (`409` when the name is taken) |
| `POST` | `/api/workflows/validate` | Validate an unsaved workflow document |
| `POST` | `/api/run` | Start a workflow run |
| `GET` | `/api/workflows/{workflow_name}/preview-dataset-inputs` | Preview how a dataset sample maps to workflow inputs |
| `WS` | `/ws/execution/{run_id}` | Observe a run started with `POST /api/run` (replays buffered events, then streams live ones) |

### Runs and evaluation

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/runs` | List saved runs (newest first; query `workflow`, `limit` default 50) |
| `GET` | `/api/runs/summary` | Return aggregate run counts (optional `workflow` filter) |
| `GET` | `/api/runs/{filename}` | Read one saved run, by filename or run id |
| `POST` | `/api/runs/{filename}/evaluate` | Evaluate one saved run |
| `GET` | `/api/runs/{filename}/evaluation` | Read a saved evaluation |
| `GET` | `/api/runs/{run_id}/stream` | Stream run events over SSE |
| `GET` | `/api/runs/{run_id}/resume-plan` | Say whether a failed run can resume, and which steps would run again |
| `POST` | `/api/runs/{run_id}/resume` | Resume a failed run from the step that failed, as a new run |
| `POST` | `/api/runs/{run_id}/cancel` | Stop an active run (`202`; `409` when it has already finished) |
| `DELETE` | `/api/runs/{filename}` | Delete one saved run for good (`409` while it is active) |
| `POST` | `/api/runs/bulk-cancel` | Stop up to 200 active runs, with a result for each |
| `POST` | `/api/runs/bulk-delete` | Delete up to 200 saved runs for good, skipping active ones, with a result for each |
| `GET` | `/api/runs/{run_id}/approvals` | List the run's tool calls that wait for approval, with secrets masked |
| `POST` | `/api/runs/{run_id}/approvals/{approval_id}` | Approve or deny one waiting call (`409` when it is already decided or timed out) |
| `POST` | `/api/eval/compare` | Compare evaluation results |
| `GET` | `/api/eval/datasets` | List evaluation datasets (optional `workflow` filter) |
| `POST` | `/api/eval/datasets/local` | Create a dataset in your tenant folder, with an optional first sample (`409` when the name is taken) |
| `POST` | `/api/eval/datasets/local/{dataset_id:path}/samples` | Add a sample to a dataset made this way (`403` for any other file) |
| `GET` | `/api/eval/datasets/{source}/{dataset_id:path}/samples` | List dataset samples (`offset`, `limit`) |
| `GET` | `/api/eval/datasets/{source}/{dataset_id:path}/samples/{sample_index}` | Read one dataset sample |

---

## Endpoint notes

### `GET /api/health/ready`

This is the readiness probe for deployments, while `/api/health` is the separate
endpoint for liveness checks. The readiness endpoint returns `503` when a
required dependency is unavailable.

```json
{
  "status": "ready",
  "dependencies": [{"name": "redis", "status": "skipped", "detail": null}],
  "degraded_selection_count": 0,
  "open_circuit_breakers": []
}
```

The `status` field is either `ready` (HTTP 200) or `not_ready` (HTTP 503). Redis
is the only critical dependency, and it is checked only when `REDIS_URL` is
configured (`ok`, `down`, or `skipped`). The response reports open circuit
breakers, but they do not cause a `503` by themselves.

### `GET /api/models/probe`

Repeats the provider availability check and returns the resulting
tier-to-model mapping, so you can pick up a rotated API key or a new provider
without restarting the server. It requires the optional LangChain dependency
extra and returns `503` without it.

### `POST /api/chat`

Streams model inference incrementally over SSE (server-sent events), so a client
can show tokens as they arrive. Your request body must specify exactly one of
`model` or `tier`:

```json
{"model": "lmstudio:qwen2.5-0.5b-instruct", "messages": [{"role": "user", "content": "Reply with ok"}], "temperature": 0.2}
{"tier": 2, "messages": [{"role": "user", "content": "Reply with ok"}], "temperature": 0.2}
```

Requests for tiers `1` to `5` resolve through the model-router overrides, the
probed default, and the ordered fallback chain. The response to a tier request
first emits an event that identifies the selected model:

```text
data: {"type":"route","requested_tier":2,"model":"lmstudio:qwen2.5-0.5b-instruct"}
data: {"type":"token","delta":"ok"}
data: {"type":"done","model":"lmstudio:qwen2.5-0.5b-instruct"}
```

Provider failures arrive as terminal `error` events inside a stream that has an
HTTP `200` status, so check the events as well as the status code. Validation
failures return `422`, and missing LangChain extras return `503`.
[UI API integration](ui/api-integration.md#chat-and-multimodal-wire-format)
describes the message parts and media events.

### `PUT /api/workflows/{name}` and `POST /api/workflows/validate`

Both endpoints accept either `document` (a JSON object) or `yaml_text` (raw
YAML) as the workflow definition. The `validate` endpoint also compiles
the dependency graph, which detects cycles and missing dependencies, without
saving anything. The `PUT` endpoint clears the workflow configuration cache after
saving, and it creates the file if the name is new. Errors are `422` when the
name is invalid or parsing or validation fails (the detail holds the schema
errors), and `503` when the definitions directory is not writable.

### `POST /api/run`

Starts a workflow in a background task and returns immediately.

```json
{
  "workflow": "code_review",
  "input_data": {"file_path": "src/main.py", "language": "python"},
  "run_id": "my-run-001",
  "adapter": "langchain",
  "model_override": "ollama:qwen3-coder:30b",
  "model_pack": {"id": "my-pack", "version": 1},
  "evaluation": {
    "enabled": true,
    "dataset_source": "repository",
    "dataset_id": "humaneval",
    "sample_index": 0,
    "rubric_id": "code"
  },
  "execution_profile": {"runtime": "subprocess", "max_attempts": 3, "max_duration_minutes": 30}
}
```

| Field | Type | Required | Default | Description |
|---|---|---|---|---|
| `workflow` | string | Yes | none | Workflow name or YAML path |
| `input_data` | object | No | `{}` | Workflow inputs |
| `run_id` | string | No | generated | 1-128 characters of `[a-zA-Z0-9_-]` |
| `adapter` | string | No | `"langchain"` | `"langchain"` or `"native"` |
| `model_override` | string | No | `null` | Full prefixed model id applied to every step (max 200 characters; `langchain` adapter only, else `422`) |
| `model_pack` | `{id, version}` | No | `null` | Immutable model-pack reference (`langchain` adapter only; validated at submit time) |
| `evaluation` | object | No | `null` | Evaluation settings |
| `execution_profile` | object | No | `null` | Runtime controls; validated but not applied yet (see below) |

The `evaluation` object accepts `enabled` (default `false`), `enforce_hard_gates` (default
`true`), `dataset_source` (`none`, `repository`, or `local`), `dataset_id`,
`local_dataset_path`, `sample_index` (0 or more), `rubric_id`, and the
deprecated `rubric`.

The `execution_profile` object accepts the fields below. The server checks their
types but does not pass them to either engine, so setting `runtime` to `docker`
does not isolate a run, and `max_duration_minutes` does not stop one:

| Field | Type | Default | Description |
|---|---|---|---|
| `runtime` | `"subprocess"` or `"docker"` | `"subprocess"` | Execution isolation |
| `max_attempts` | integer (1 or more) | `null` | Maximum retry attempts per step |
| `max_duration_minutes` | integer (1 or more) | `null` | Hard timeout for the whole run |
| `container_image` | string | `null` | Docker image when `runtime="docker"` |

A successful submission returns the response
`{"run_id": "code_review-a3f12b89", "status": "pending"}`.

| Status | Cause |
|---|---|
| `400` | A workflow input value was blocked by the sanitization policy |
| `404` | No workflow has that name |
| `409` | `run_id` is already in use |
| `422` | Unknown adapter; invalid workflow name or `run_id`; a required input missing or empty; an input that names a file outside `AGENTIC_FILE_BASE_DIR`; `model_override` or `model_pack` with a non-`langchain` adapter; or an invalid model pack |
| `500` | Unexpected server error, including a workflow file that cannot be parsed |
| `501` | LangChain extras not installed (`adapter="langchain"`) |
| `503` | Sanitization layer not initialized |

### `GET /api/runs/{filename}`

Returns the raw run log: `run_id`, `workflow_name`, `status`, `steps[]`,
`final_output`, and `extra.evaluation` when the run was scored. The `filename`
parameter can be either the JSON filename on disk or the
run identifier. The server returns `404` if the run is missing or if it detects a
path-traversal attempt.

### `GET /api/runs/{filename}/evaluation`

Returns the detailed rubric breakdown for a scored run, including
the criterion scores, hard-gate results, and floor violations.
[Runtime evaluation gates](evaluation/gating.md) explains what each field means.

```json
{
  "filename": "20260501T093000123456Z_code_review_code_review-a3f12b89_success.json",
  "run_id": "code_review-a3f12b89",
  "workflow_name": "code_review",
  "status": "success",
  "evaluation_requested": true,
  "dataset": null,
  "evaluation": {
    "rubric_id": "code",
    "weighted_score": 87.5,
    "grade": "B",
    "passed": true,
    "pass_threshold": 70.0,
    "criteria": [{"criterion": "correctness", "weight": 0.4, "raw_score": 90}],
    "hard_gates": {"required_outputs_present": true, "overall_status_success": true, "no_critical_step_failures": true},
    "floor_violations": []
  }
}
```

The example response above is abridged.

### `GET /api/runs/{run_id}/stream` (SSE)

Provides a `text/event-stream` of the events that a run emits after you connect.
It does not replay earlier events, so a stream opened after the run has finished
only sends keepalives. Use the WebSocket when you need the events you missed, or
`GET /api/runs/{filename}` for a finished run. A request for an unknown run, or
for another tenant's run, returns `404`.

```text
data: {"type": "workflow_start", "run_id": "...", "workflow_name": "code_review", "timestamp": "..."}
data: {"type": "step_start", "run_id": "...", "step": "load_code", "timestamp": "..."}
data: {"type": "step_end", "run_id": "...", "step": "load_code", "status": "success", "duration_ms": 120.3}
data: {"type": "workflow_end", "run_id": "...", "status": "success", "timestamp": "..."}
```

While no events are available, the server sends `data: {"type": "keepalive"}`
every 30 seconds and keeps the stream open. The stream ends after an `error`
event, an `evaluation_complete` event, or a `workflow_end` event with no
evaluation pending.

### `POST /api/runs/{run_id}/resume`

Starts a new run from the checkpoint taken just before the failed step, so the
steps before it keep their output and aren't paid for twice. The failed step,
every step after it, and any step that ran beside it run again. The new run
keeps the model pack and model override of the original run, unless the optional
`model_override` in the body names another model. The original record doesn't
change, and the new one stores `parent_run_id`.

The route returns `409` when no checkpoint exists or the run is already being
resumed. Checkpoints are held in the server's memory for LangChain runs only, so
a run can't resume after a server restart.

### `WS /ws/execution/{run_id}`

Delivers workflow execution events in real time, so use it instead of SSE when your
client wants events as they happen and also needs reconnection support. The
server handles each connection in the following order:

1. The server checks the browser `Origin` header when one is present.
2. It validates the API key from `Authorization: Bearer <key>` or
   `X-API-Key: <key>`, and it rejects query-string tokens.
3. It resolves the caller's tenant and confirms the run exists for it. The
   socket does not start a run, so connect after `POST /api/run`.
4. It accepts the connection (with tracing on, the first message carries the
   W3C trace context) and replays up to 500 buffered events.
5. It then streams live events, and it ignores anything the client sends.
6. On disconnect the connection is removed. The replay buffer is cleared
   `REPLAY_STORE_RETENTION_SECONDS` (default 3600) after the run's `workflow_end`
   or `error` event.

The server closes a rejected connection with code `1008` when the origin is not
allowed, the key is in the query string, or the key is invalid or missing. It
uses the same code for too many failed authentication attempts from the IP, and
for a run that is unknown or owned by another tenant. Code `1013` means that the
OIDC provider is unavailable.

The event payload structures are defined in
[Runtime data contracts](data-models-runtime.md#execution-events).

---

## Error format

Error responses follow FastAPI's standard JSON structure, which places the
explanation in a `detail` field:

```json
{"detail": "Human-readable error description"}
```

For `422` request-body validation failures, `detail` is instead a list of
per-field errors, each of which has `loc`, `msg`, and `type` properties.

| HTTP status | Meaning |
|---|---|
| 400 | Workflow input blocked by the sanitization policy, or a malformed JSON body |
| 401 | Missing or invalid API key |
| 404 | Workflow, run, or dataset not found |
| 409 | Run id already in use |
| 422 | Validation error (invalid schema, DAG cycle, missing required input) or a request body blocked by the sanitization middleware |
| 429 | Global rate limit exceeded, or per-IP auth throttle active; check `Retry-After` |
| 500 | Unhandled internal error |
| 501 | LangChain extras not installed |
| 503 | External dependency unavailable (provider probe failed, directory not writable), or the sanitization layer is not initialized |

Rate limits default to `60/minute` per IP address, and you can configure them
with `AGENTIC_RATE_LIMIT_DEFAULT`. They are tracked in-process only, so replicas
do not share a count. [Server internals](deep-dive-server.md) and
[ADR-018](adr/ADR-018-api-rate-limiting-and-auth-throttle.md) have the details.

## Wire-format drift

The Pydantic contracts in `agentic_v2/contracts/` and several `server/models`
types are the source for the committed JSON schemas under `tests/schemas/` and
for the generated TypeScript in `ui/src/api/`. The `wire-format-drift` CI job
fails a pull request when the committed artifacts differ from regenerated output.
For the regeneration procedure, see
[Data models](data-models-runtime.md#regenerate-typescript-contracts) and
[ADR-014](adr/ADR-014-pydantic-wire-format.md).

`DAGNodeModel.depends_on` and `WorkflowEditorStep.depends_on` are required fields
with no default value. Code that builds these models from dictionaries must pass
`depends_on` explicitly, even as an empty list, or construction raises
`ValidationError`. The generated TypeScript types require the field as well.
