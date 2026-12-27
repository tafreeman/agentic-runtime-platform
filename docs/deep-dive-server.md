# Server internals

Read this page before you extend the server, review its security, or deploy it.
It covers the middleware stack, startup, authentication, sanitization, and the
WebSocket and SSE (server-sent events) hub in
`agentic-workflows-v2/agentic_v2/server/`. The complete route list is in
[Runtime API contracts](api-contracts-runtime.md).

The server package is the HTTP, WebSocket, and SSE boundary of the runtime. It
wraps the execution engines, the agent registry, and the evaluation pipeline in a
FastAPI application that serves both the REST API and the built React
dashboard.

Key source files: `server/app.py`, `auth.py`, `websocket.py`,
`middleware/__init__.py`, `routes/`, `execution.py`, `_step_events.py`,
`_stream_merge.py`.

---

## 1. Application factory

Source: `server/app.py`

`create_app()` returns a configured `FastAPI` instance, and the module-level
`app = create_app()` is the object `uvicorn` serves.

**Middleware order** (outermost first, which is request processing order):

1. `CORSMiddleware`: answers preflight `OPTIONS` before any other layer; origins
   come from `get_allowed_origins()` (`AGENTIC_CORS_ORIGINS`).
2. `SlowAPIMiddleware`: global per-IP rate limit (`middleware/rate_limit.py`).
3. `MetricsMiddleware`: request duration and count.
4. `TraceparentMiddleware`: W3C `traceparent` response headers.
5. `SanitizationASGIMiddleware`: prompt-injection and secret scrubbing of JSON
   request bodies.
6. `APIKeyMiddleware`: bearer-token gate on `/api/` routes plus the per-IP
   `401` throttle. `OIDCAuthMiddleware` replaces it when
   `AGENTIC_OIDC_ENABLED` is set.

The route groups (`health`, `agents`, `catalog`, `settings_routes`, `models`,
`chat`, `workflows`, `evaluation_routes`, `model_finder`, `runs`) are mounted
under `/api`, while the WebSocket router is mounted at the root. If `ui/dist/`
exists, a static fallback serves `index.html` for the single-page application
(SPA). Its path guard resolves the requested path and serves it only when
`ui/dist` is one of its parents, which blocks `../` traversal.

---

## 2. Lifespan

Source: `server/lifespan.py`

**Startup:**

1. Warn if neither `AGENTIC_API_KEY` nor OIDC is configured (all routes are then
   public).
2. Validate the adapter named by `AGENTIC_DEFAULT_ADAPTER`; abort with an
   install hint if its extras are missing.
3. Refuse to start without `slowapi` unless `AGENTIC_DISABLE_RATE_LIMITING=1`
   (or the test override `AGENTIC_RATE_LIMIT_DISABLED=1`) is set.
4. Probe LLM providers and update tier-to-model mappings for both engines. This
   is non-fatal, so a missing provider leaves the server running but degraded.
5. Initialize `SanitizationMiddleware(dry_run=False)` on
   `app.state.sanitization`. A failure aborts startup with `RuntimeError`
   (fail closed), and only `AGENTIC_SANITIZER_FAIL_OPEN=1` lets the server start
   without sanitization.
6. Log OTEL tracing and metrics status.
7. Install the `SmartModelRouter` (Redis-backed circuit state when `REDIS_URL`
   connects, otherwise in-process).
8. Initialize the WebSocket replay store (Redis, SQLite, or in-memory).
9. Build the audit logger. If that fails, audit logging is disabled but the
   server stays up.

**Shutdown:** close the audit logger, drain the router's pending Redis save
tasks, then call `shutdown_tracing()` and `shutdown_metrics()` to flush OTEL.

---

## 3. Authentication

Source: `server/auth.py`

### `APIKeyMiddleware`

When `AGENTIC_API_KEY` is set, the middleware requires a valid key on every
`/api/` route that is not public, and it applies the following checks in order:

```text
AGENTIC_API_KEY not set  ->  pass through
path is public           ->  pass through
token matches api_key    ->  pass through
otherwise                ->  HTTP 401 {"detail": "Invalid or missing API key"}
```

The public paths are `/api/health*`, `/docs`, `/openapi.json`, `/redoc`, and the
exact path `/metrics`. Everything outside `/api/`, such as static UI files and
WebSocket upgrade requests, also bypasses this authentication middleware,
although the WebSocket handler authenticates for itself.

The authentication middleware reads the token from the
`Authorization: Bearer <key>` header first and then from the `X-API-Key: <key>`
header. It compares the supplied value with `secrets.compare_digest()`, which
avoids leaking information through response timing.

**Throttle (`AuthThrottle`).** After `AGENTIC_AUTH_LOCKOUT_THRESHOLD` (default
5) failures within `AGENTIC_AUTH_LOCKOUT_WINDOW_SECONDS` (default 60), the
middleware returns `429` with a `Retry-After` header for
`AGENTIC_AUTH_LOCKOUT_DURATION_SECONDS` (default 300). This state is tracked per
IP address and in-process, and a successful login resets it.

**Key rotation.** `_get_api_key()` reads `AGENTIC_API_KEY` through the configured
secret provider on every request. Whether a changed value takes effect without a
restart depends on that provider and on your platform, so test the real rotation
procedure before you rely on it.

### CORS

`get_allowed_origins()` reads `AGENTIC_CORS_ORIGINS` (comma-separated), which
sets the browser origins allowed to call the server and defaults to
`http://localhost` and `http://127.0.0.1` on ports 5173, 8000, and 8010. The
allowed methods are `GET, POST, PUT, DELETE, OPTIONS`, and the allowed headers
are `Authorization, X-API-Key, Content-Type, Accept`.

### WebSocket origin validation

`is_websocket_origin_allowed()` allows a connection when any one of the following
conditions is true:

1. there is no `Origin` header (non-browser clients);
2. the origin matches the request `Host` header;
3. the origin is any localhost or loopback address (covers Vite's changing
   dev ports); or
4. the origin is in `AGENTIC_CORS_ORIGINS`.

Otherwise, the server closes the connection with code 1008, and it also rejects
query-string tokens (`?token=...`) for WebSockets, so clients must send the key
in headers.

---

## 4. Sanitization middleware

Source: `server/middleware/__init__.py`

`SanitizationASGIMiddleware` uses the sanitization service stored in
`app.state.sanitization`, and it inspects only `application/json` request bodies, so
other content types pass through unchanged. The classification of each body
determines what happens to the request:

| Classification | Action |
|---|---|
| `clean` | Pass through |
| `requires_approval` | Pass through (flagged for review) |
| `redacted` | Rebuild the request with the sanitized body |
| `blocked` | `422` `{"detail": "Request blocked by sanitization policy"}` |

- **Fail closed.** An unhandled detector exception returns `500`
  `{"detail": "Internal sanitization error"}`. `AGENTIC_SANITIZER_FAIL_OPEN=1`
  restores legacy pass-through; do not use it in production.
- **Not initialized.** If `app.state.sanitization` is missing, the middleware
  returns `503` `{"detail": "Service unavailable: sanitization layer not
  initialized"}` (or passes through when fail-open is set).
- **Bad bodies.** A `UnicodeDecodeError` or `json.JSONDecodeError` returns `400`
  `{"detail": "Malformed request body"}`.
- **Extra check on `/api/run`.** The handler's `_sanitize_inputs()` re-runs
  sanitization on `input_data` and returns `400` with the classification name
  when it is not safe. This is defense in depth on top of the body-level
  middleware.

---

## 5. WebSocket and SSE hub

Source: `server/websocket.py`

The module-level `ConnectionManager` instance (`manager`) is a publish/subscribe
hub that keeps three structures for each run: `connections`, `event_buffers` (a
`deque` with `maxlen=500`), and `_sse_listeners` (`asyncio.Queue`s).

**`broadcast(run_id, event)`:**

1. Validate the event against the `ExecutionEvent` union, so a malformed event
   raises `ValueError` and is never sent.
2. Append it to the circular replay buffer and to the configured replay store. A
   store failure is logged and does not stop the broadcast.
3. Send to every WebSocket client for the run, on a snapshot of the connection
   list, and remove any dead sockets after the loop.
4. Push to every SSE queue. If a listener registered a bounded queue and it is
   full, the event is dropped with a warning.
5. After a `workflow_end` or `error` event, schedule the in-process buffer and the
   stored events to be cleared once `REPLAY_STORE_RETENTION_SECONDS` (default 3600)
   has passed.

**Late join.** When a WebSocket client connects mid-run, `replay()` sends the
stored events first, or the in-process buffer when the store has none, so the
client can rebuild current state without polling. SSE listeners get no replay.

**SSE.** `GET /api/runs/{run_id}/stream` registers an unbounded queue with
`register_sse_listener` and yields `data: <json>\n\n` frames. After 30 seconds of
silence it yields a `keepalive` and stays open. The stream ends, and the queue is
unregistered, after an `error` event, an `evaluation_complete` event, or a
`workflow_end` event with no evaluation pending.

**`WS /ws/execution/{run_id}`.** A WebSocket connection goes through these steps:

1. Check the origin.
2. Reject query-string API keys.
3. Validate the API key from headers.
4. Check the tenant: an unknown run, or another tenant's run, closes with
   1008 `Run not found`.
5. Accept, then replay the buffer.
6. Loop on `receive_text()`; any text is ignored.

---

## 6. Background execution

Source: `server/execution.py`

`POST /api/run` schedules `_run_and_evaluate()` as a FastAPI background task
with `BackgroundTasks.add_task`, so the request returns before the run finishes.
The task:

1. gets the engine from `AdapterRegistry.get_adapter(adapter_name)`;
2. calls `engine.execute(workflow, ctx, on_update=broadcast_fn)`, where the
   callback wraps `manager.broadcast(run_id, event)`;
3. runs the scoring pipeline afterward if evaluation is enabled; and
4. saves the result through `RunLogger`.

The task runs on the server's event loop rather than in a separate thread or
process. The request model accepts an `execution_profile` with a `runtime` of
`subprocess` or `docker`, but the server does not apply it yet, so do not rely on
it to isolate a run.

Every `run_id` value must match `^[a-zA-Z0-9_-]{1,128}$`, which excludes `/`,
`.`, `%`, `\`, and null bytes, so a `run_id` cannot be used for path traversal.

[Runtime architecture](architecture-runtime.md#server-layer) shows the run flow
end to end. For security controls beyond the server, see
[Security controls](architecture-runtime.md#security-controls) and
[Security hardening](operations/security-hardening.md).

---

## 7. Module reference

| Module | Purpose |
|---|---|
| `app.py` | App factory: wires middleware, routers, `/metrics`, and the SPA |
| `auth.py` | `APIKeyMiddleware`, `AuthThrottle`, token and WebSocket-origin helpers, CORS config |
| `auth_oidc.py` | Opt-in OAuth2/OIDC JWT middleware; replaces `APIKeyMiddleware` and keeps `AGENTIC_API_KEY` as a fallback |
| `audit_log.py` | Tamper-evident audit log: JSON events linked by a SHA-256 hash chain, recording auth successes, failures, and throttle events |
| `datasets.py` | Dataset discovery and loading: repository datasets, local JSON files (top-level list, or an object with `tasks`, `samples`, or `items`), and predefined eval sets; guarded by `is_within_base()` |
| `evaluation.py` | Thin facade over scoring (`score_workflow_result()`, `compute_hard_gates()`, `JudgeRequiredError`); the logic lives in [`agentic_v2.scoring`](architecture-runtime.md#scoring-package) |
| `execution.py` | Background execution: LangGraph runner singleton, streaming (`_stream_and_run`), native adapter runs (`_run_via_native_adapter`), `_run_and_evaluate` |
| `_step_events.py` | Builds `step_start` and `step_end` payloads and per-step broadcasts for LangGraph streaming |
| `_stream_merge.py` | Pure helpers that merge LangGraph node updates (`context`, `outputs`, `steps`, `errors`) into the run state |
| `lifespan.py` | Startup and shutdown (section 2) |
| `models.py`, `models_settings.py` | Pydantic v2 request and response schemas; `models_settings.py` holds the catalog, settings, and eval-comparison models split out of `models.py` |
| `pack_validation.py` | Model-pack checks shared by the settings routes and run submission |
| `normalization.py`, `result_normalization.py` | Convert runner-specific results (LangChain, native) to the contract `WorkflowResult` |
| `replay_store.py` | Durable replay backends so late clients can catch up across restarts |
| `spa.py` | Serves `ui/dist/` with an `index.html` fallback and the traversal guard |
| `websocket.py` | The pub/sub hub (section 5) |
| `middleware/` | `__init__.py` (sanitization wrapper), `rate_limit.py`, `metrics.py`, `tracing.py` |
| `routes/` | One module per route group: `health`, `agents`, `catalog`, `chat`, `evaluation_routes`, `model_finder`, `models`, `runs`, `settings_routes`, `workflows` |

`server/` imports from `agentic_v2.scoring`, never the reverse.

---

## 8. Known risks

1. `execution.py` holds a global `_lc_runner` singleton that is not thread-safe
   and assumes a single event loop.
2. The event buffer is in memory and bounded, so a restart loses history unless
   the replay store uses Redis or SQLite, and a full deque silently drops its
   oldest events.
3. LangChain is an optional extra, and many routes return `501` without it.
4. Dataset field matching (`scoring/dataset_matching.py`) is heuristic, so check
   the mapping preview in the UI before a run.
5. A single failed hard gate forces grade F
   (`scoring/evaluation_scoring.py`).
6. The judge's pairwise consistency check doubles LLM calls and does not fully
   remove positional bias.
7. `routes/runs.py` relies on `is_within_base()` for path safety, so resolve
   symlinks before the check.
8. Sanitization may redact legitimate code or pseudocode in prompts.
9. `PUT /api/workflows/{name}` (`routes/workflows.py`) writes YAML to disk and
   requires auth, because without auth there is a YAML injection risk.
10. Contract models in `models.py` are additive-only: never drop fields.

## 9. Run it locally

From `agentic-workflows-v2/`:

```bash
python -m uvicorn agentic_v2.server.app:app --host 127.0.0.1 --port 8010
AGENTIC_NO_LLM=1 python -m uvicorn agentic_v2.server.app:app --port 8010   # no-LLM smoke test
```

The backend listens on 8010 and the Vite development server on 5173
(`npm run dev` in `ui/`). The [Development guide](development-guide.md) covers
the full setup.
