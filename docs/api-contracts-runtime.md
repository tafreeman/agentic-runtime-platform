# Runtime API contracts

The runtime backend routes used by the dashboard and other clients. In the
standard development setup the base URL is `http://localhost:8010`.

- OpenAPI document: `GET /openapi.json`. It is the source of truth for request
  and response schemas.
- Swagger UI: `GET /docs`
- ReDoc: `GET /redoc`

**Authentication.** When `AGENTIC_API_KEY` is set, protected endpoints need one
of:

- `Authorization: Bearer <key>`
- `X-API-Key: <key>`

The `/api/health` prefix (including `/api/health/ready`), `/docs`,
`/openapi.json`, and `/redoc` skip API-key auth. So does every path outside
`/api/`: the static UI, `/metrics`, and `/ws/*`. WebSocket handlers
authenticate for themselves. For OIDC, see
[Configuration](configuration.md#http-authentication). How auth, throttling,
and sanitization work is in [Server internals](deep-dive-server.md).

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

Provider and tier settings are stored in `.agentic_ui_settings.json` at the
repository root (override with `AGENTIC_UI_SETTINGS_PATH`). Secrets stay in
environment variables, and the settings API never returns secret values.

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
| `POST` | `/api/eval/compare` | Compare evaluation results |
| `GET` | `/api/eval/datasets` | List evaluation datasets (optional `workflow` filter) |
| `GET` | `/api/eval/datasets/{source}/{dataset_id:path}/samples` | List dataset samples (`offset`, `limit`) |
| `GET` | `/api/eval/datasets/{source}/{dataset_id:path}/samples/{sample_index}` | Read one dataset sample |

The query-string routes `/api/eval/datasets/sample-list` and
`/api/eval/datasets/sample-detail` are deprecated and remain for older
clients. New clients should use the path-based routes.

---

## Endpoint notes

### `GET /api/health/ready`

Readiness probe for deployments; use `/api/health` for liveness. It returns
`503` when a required dependency is unavailable.

```json
{
  "status": "ready",
  "dependencies": [{"name": "redis", "status": "skipped", "detail": null}],
  "degraded_selection_count": 0,
  "open_circuit_breakers": []
}
```

`status` is `ready` (HTTP 200) or `not_ready` (HTTP 503). Redis is the only
critical dependency, and only when `REDIS_URL` is set (`ok`, `down`, or
`skipped`). Open circuit breakers are reported but do not cause `503` by
themselves.

### `GET /api/models/probe`

Re-runs the provider availability check and returns the tier-to-model mapping,
so you can pick up a rotated key or a new provider without a restart. It
needs the LangChain extra and returns `503` without it.

### `POST /api/chat`

Streams inference over SSE. Send exactly one of `model` or `tier`:

```json
{"model": "lmstudio:qwen2.5-0.5b-instruct", "messages": [{"role": "user", "content": "Reply with ok"}], "temperature": 0.2}
{"tier": 2, "messages": [{"role": "user", "content": "Reply with ok"}], "temperature": 0.2}
```

Tiers `1` to `5` resolve through the model-router overrides, the probed default,
and the ordered fallback chain. A tier request emits the chosen model first:

```text
data: {"type":"route","requested_tier":2,"model":"lmstudio:qwen2.5-0.5b-instruct"}
data: {"type":"token","delta":"ok"}
data: {"type":"done","model":"lmstudio:qwen2.5-0.5b-instruct"}
```

Provider failures arrive as terminal in-stream `error` events on an HTTP `200`.
Validation failures return `422`; missing LangChain extras return `503`.
Message parts and media events are covered in
[UI API integration](ui/api-integration.md#chat-and-multimodal-wire-format).

### `PUT /api/workflows/{name}` and `POST /api/workflows/validate`

Both accept either `document` (a JSON object) or `yaml_text` (raw YAML).
`validate` also compiles the graph (cycles, missing dependencies) without
saving. `PUT` clears the workflow config cache after saving. Errors: `404` if
the workflow file is missing, `422` when parsing or validation fails (detail
holds the schema errors), `503` when the definitions directory is not writable.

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
| `execution_profile` | object | No | `null` | Runtime controls |

`evaluation` fields: `enabled` (default `false`), `enforce_hard_gates` (default
`true`), `dataset_source` (`none`, `repository`, or `local`), `dataset_id`,
`local_dataset_path`, `sample_index` (0 or more), `rubric_id`, and the
deprecated `rubric`.

`execution_profile` fields:

| Field | Type | Default | Description |
|---|---|---|---|
| `runtime` | `"subprocess"` or `"docker"` | `"subprocess"` | Execution isolation |
| `max_attempts` | integer (1 or more) | `null` | Maximum retry attempts per step |
| `max_duration_minutes` | integer (1 or more) | `null` | Hard timeout for the whole run |
| `container_image` | string | `null` | Docker image when `runtime="docker"` |

The response is `{"run_id": "code_review-a3f12b89", "status": "pending"}`.

| Status | Cause |
|---|---|
| `400` | A workflow input value was blocked by the sanitization policy |
| `409` | `run_id` is already in use |
| `422` | Unknown adapter; invalid `run_id`; a required input missing or empty; `model_override` or `model_pack` with a non-`langchain` adapter; or an invalid model pack |
| `500` | Unexpected server error. An unknown workflow name currently also surfaces as `500`, with the available names in `detail` |
| `501` | LangChain extras not installed (`adapter="langchain"`) |
| `503` | Sanitization layer not initialized |

### `GET /api/runs/{filename}`

Returns the raw run log: `run_id`, `workflow_name`, `status`, `steps[]`,
`final_output`, and `extra.evaluation` when the run was scored. `filename` can
be the JSON filename on disk or the run id. It returns `404` if the run is
missing or a path-traversal attempt is detected.

### `GET /api/runs/{filename}/evaluation`

Returns the rubric breakdown for a scored run: criterion scores, hard-gate
results, and floor violations. Field meanings are in
[Runtime evaluation gates](evaluation/gating.md).

```json
{
  "filename": "code_review-a3f12b89-2026-05-01.json",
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

The example is abridged.

### `GET /api/runs/{run_id}/stream` (SSE)

A `text/event-stream` of execution events for a running or recently finished
run of the caller's tenant. An unknown run, or another tenant's run, returns
`404`.

```text
data: {"type": "workflow_start", "run_id": "...", "workflow_name": "code_review", "timestamp": "..."}
data: {"type": "step_start", "run_id": "...", "step": "load_code", "timestamp": "..."}
data: {"type": "step_end", "run_id": "...", "step": "load_code", "status": "success", "duration_ms": 120.3}
data: {"type": "workflow_end", "run_id": "...", "status": "success", "timestamp": "..."}
```

While idle, the server sends `data: {"type": "keepalive"}` every 30 seconds and
keeps the stream open. The stream ends after an `error` event, an
`evaluation_complete` event, or a `workflow_end` event with no evaluation
pending.

### `WS /ws/execution/{run_id}`

Real-time execution events. Use it instead of SSE when the client wants
events as they happen with reconnect support.

1. The server checks the browser `Origin` header when one is present.
2. It validates the API key from `Authorization: Bearer <key>` or
   `X-API-Key: <key>`. Query-string tokens are rejected.
3. It resolves the caller's tenant and confirms the run exists for it. The
   socket does not start a run, so connect after `POST /api/run`.
4. It accepts the connection (with tracing on, the first message carries the
   W3C trace context) and replays up to 500 buffered events.
5. It then streams live events. Anything the client sends is ignored.
6. On disconnect the connection is removed. The replay buffer stays until
   `clear_buffer()` is called.

Failures close with code `1008`: origin not allowed, a query-string key, an
invalid or missing key, too many failed authentication attempts from the IP, or
a run that is unknown or owned by another tenant. Code `1013` means the OIDC
provider is unavailable.

Event payloads are defined in
[Runtime data contracts](data-models-runtime.md#execution-events).

---

## Error format

Errors use FastAPI's JSON shape:

```json
{"detail": "Human-readable error description"}
```

For `422` body-validation failures, `detail` is a list of per-field errors
(`loc`, `msg`, `type`).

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

Rate limits default to `60/minute` per IP and are in-process only
(`AGENTIC_RATE_LIMIT_DEFAULT`). See [Server internals](deep-dive-server.md) and
[ADR-018](adr/ADR-018-api-rate-limiting-and-auth-throttle.md).

## Wire-format drift

The Pydantic contracts in `agentic_v2/contracts/` and several `server/models`
types are the source for the committed JSON schemas under `tests/schemas/` and
the generated TypeScript in `ui/src/api/`. The `wire-format-drift` CI job fails
a PR when the committed artifacts differ from regenerated output. To
regenerate, see
[Data models](data-models-runtime.md#regenerate-typescript-contracts) and
[ADR-014](adr/ADR-014-pydantic-wire-format.md).

`DAGNodeModel.depends_on` and `WorkflowEditorStep.depends_on` are required
fields with no default. Code that builds these models from dicts must pass
`depends_on` explicitly, even as an empty list, or it raises `ValidationError`.
The generated TypeScript types require the field too.
