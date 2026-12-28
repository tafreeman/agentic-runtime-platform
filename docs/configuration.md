# Configuration reference

The runtime reads its configuration from process environment variables and from
a `.env` file at the repository root. To create your own file, copy the provided
template:

```bash
cp .env.example .env
```

PowerShell:

```powershell
Copy-Item .env.example .env
```

Do not commit `.env`, because it holds your credentials.

## Loading and precedence

Most runtime configuration values are fields on `agentic_v2.settings.Settings`,
which is backed by `pydantic-settings`.

When the same value is defined in several places, the precedence from highest to
lowest is:

1. process environment;
2. values loaded from `.env`; and
3. the field default.

The `Settings` object is cached, so treat its values as startup configuration
unless a section below says otherwise. Some subsystems instead read environment
variables directly, and the following table shows when each of them is read:

| Variables | Read behavior |
|---|---|
| `AGENTIC_API_KEY` | Resolved for each HTTP request through the secret-provider chain |
| `AGENTIC_SANITIZER_FAIL_OPEN` | Checked during request dispatch |
| `AGENTIC_AUTH_LOCKOUT_*` | Read when `AuthThrottle` is created |
| `AGENTIC_RATE_LIMIT_DEFAULT`, `AGENTIC_RATE_LIMIT_DISABLED` | Read once when the rate-limit module is imported |
| `AGENTIC_DISABLE_RATE_LIMITING` | Checked at server startup |
| `AGENTIC_CORS_ORIGINS` | Read when the FastAPI application is created |
| Provider credentials | Resolved when a provider or call needs them |

The environment-backed secret provider loads `.env` only once, so editing the
`.env` file does not automatically refresh a running process. A change to
`os.environ` inside the running process is visible to per-call lookups. Normal
deployments should update the secret source and restart, unless they explicitly
call the refresh path of the secret provider.

Boolean `Settings` fields accept `1`, `true`, `yes`, or `on` for true, and `0`,
`false`, `no`, `off`, or an empty value for false. A few flags that are read
directly accept only the exact value `1`, and the tables below mark them.

## Model providers

Set variables only for the providers you use, and remember that model
availability still depends on the selected adapter, the installed dependency
extras, endpoint access, and the configured model IDs.

| Provider | Variables |
|---|---|
| OpenAI | `OPENAI_API_KEY`; optional `OPENAI_BASE_URL` for a compatible endpoint (LangChain path only; the native engine always calls `https://api.openai.com/v1`) and `OPENAI_ORG_ID` (LangChain path only) |
| Anthropic | `ANTHROPIC_API_KEY`; optional `ANTHROPIC_BASE_URL` (LangChain path only, read by the `langchain-anthropic` package) |
| Gemini | `GEMINI_API_KEY`; the LangChain path also accepts `GOOGLE_API_KEY` and prefers it when both are set |
| GitHub Models (retired upstream 2026-07-30) | `GITHUB_TOKEN` or `GH_TOKEN`; no tier chain routes to `gh:` any more, and an explicit `gh:` model id fails at the network ([ADR-016](adr/ADR-016-github-token-as-default-e2e-llm.md)) |
| NVIDIA NIM | `NVIDIA_API_KEY`; optional `NVIDIA_BASE_URL` for self-hosted NIM; `NVIDIA_DISABLE_THINKING=0` turns off the thinking-suppression request flags. The probe and inventory tools in `tools/llm/` read `NVIDIA_NIM_API_KEY` and `NVIDIA_NIM_HOST` instead |
| OpenRouter | `OPENROUTER_API_KEY`; optional `OPENROUTER_BASE_URL` |
| DigitalOcean Serverless Inference | `DIGITALOCEAN_TOKEN` (LangChain path only; ids are `digitalocean:<catalog id>`) |
| Mistral La Plateforme | `MISTRAL_API_KEY`; optional `MISTRAL_BASE_URL`; optional `MISTRAL_FREE_TIER=1` to declare a free account so the probe labels its models free (LangChain path only; ids are `mistral:<id>` as listed by `GET /v1/models`, Labs ids included) |
| Azure OpenAI | `AZURE_OPENAI_API_KEY` and `AZURE_OPENAI_ENDPOINT`; optional `AZURE_OPENAI_API_VERSION` (default `2024-10-21`). Ids are `azure:<deployment>`. Only the tools under `tools/llm/` read indexed values such as `AZURE_OPENAI_API_KEY_0` |
| Azure AI Foundry | `AZURE_FOUNDRY_API_KEY` and `AZURE_FOUNDRY_ENDPOINT`; optional `AZURE_FOUNDRY_API_VERSION` (default `2024-05-01-preview`). Ids are `azure-foundry:<model>` (indexed `AZURE_FOUNDRY_ENDPOINT_<n>` entries are read by the inventory tools) |
| Ollama runtime | `OLLAMA_BASE_URL`, default `http://localhost:11434`; optional `OLLAMA_API_KEY`; `OLLAMA_DISABLE_THINKING=0` lets reasoning models reason before they answer, which can leave long steps empty or cut off |
| LM Studio discovery | `LMSTUDIO_HOST`; optional `LM_API_TOKEN` |
| Other OpenAI-compatible server (`local-api:<model>` ids, LangChain path only) | The first one set of `OPENAI_BASE_URL`, `OPENAI_API_BASE`, `LOCAL_AI_API_BASE_URL`, and `LOCAL_OPENAI_BASE_URL`; default `http://localhost:1234/v1` |
| Local server discovery | `FOUNDRY_LOCAL_BASE_URL` (default `http://127.0.0.1:60160`), `LEMONADE_BASE_URL` (default `http://localhost:13305`), `DOCKER_MODEL_RUNNER_BASE_URL` (default `http://localhost:12434`) |
| ONNX models | `ONNX_MODEL_DIR` or `AIGALLERY_CACHE` |

The runtime Ollama backend uses `OLLAMA_BASE_URL`, but some repository-level
model inventory and benchmark tools use `OLLAMA_HOST`. Set both variables to the
same URL when you use the runtime and those tools together.

Provider quotas and model catalogs change outside this repository, so check the
provider account or the official documentation instead of relying on a copied
quota table.

### Model overrides

Model overrides let you replace the model that the router would otherwise choose.
`AGENTIC_MODEL_TIER_<N>` forces a model ID for a capability tier, and model IDs
on the LangChain path carry a provider prefix followed by a colon:

```bash
AGENTIC_MODEL_TIER_2=gemini:gemini-helium
```

An override does not install a provider package or supply its credential.
`AGENTIC_JUDGE_MODEL` pins the model that the server uses for evaluation-judge
scoring. When it is unset, the judge uses the `judge_model` of the run's model
pack, then `AGENTIC_MODEL_TIER_2`, and then `AGENTIC_MODEL_TIER_1`.
`AGENTIC_UI_SETTINGS_PATH` relocates the JSON store the dashboard writes
provider endpoints and tier reranks to. `HARDWARE_OVERRIDE_PATH` relocates the
YAML file that holds the model finder's hardware overrides.

Setting `AGENTIC_REGISTRY_STRICT=1` makes quarantined model-registry entries
fatal errors instead of warnings, and `AGENTIC_STRICT_MODEL_VERIFY=1` enables
strict verification of local model hashes. `AGENTIC_TRUSTED_MODEL_HASHES` may
point to an operator override for the trusted model hashes.

`AGENTIC_MAX_COST_LANE=local|free|paid` caps the candidate models that a tier may
route to, based on the curated `cost_lane` of each model (see
`model_registry.yaml`). The ceiling filters the candidate list rather than
reordering it, so a pinned `model_override` is filtered too. The default, `paid`
(unset), filters nothing and matches prior behavior.

If every candidate is filtered out, `ModelRouter` and the LangChain model builder
fail the request with `CostLaneCeilingExceededError`, which names the ceiling,
and they do not silently return nothing or fall back to an unfiltered chain.
`SmartModelRouter` instead excludes over-ceiling models within a tier, degrades
to another tier, and records that on `last_selection`, and it raises only when
every tier is exhausted. See [ADR-059](adr/ADR-059-model-cost-lane-ceiling.md)
and the [integration recipes](getting-started/adapter-recipes.md).

## Execution and model-call settings

| Variable | Default | Meaning |
|---|---|---|
| `AGENTIC_DEFAULT_ADAPTER` | `langchain` | Adapter the server validates at startup (and refuses to start without, with an install hint); it does **not** change the per-request default, which stays `langchain` unless the request sets `adapter` |
| `AGENTIC_NO_LLM` | `0` | Replace model calls with fixed placeholder responses |
| `AGENTIC_TOKEN_BUDGET` | unset | Positive process-wide token cap on the shared native client; zero, negative, blank, or invalid values disable the cap |
| `AGENTIC_MAX_COST_LANE` | `paid` | Filters model candidates to `local`/`free`/`paid` and below by curated `cost_lane`; unrecognised values fall back to `paid` (no filtering) with a logged warning |
| `AGENTIC_EK_PROVIDER` | `1` | Use the ExecutionKit-backed provider path when the optional package is available; set `0` for the legacy path |
| `AGENTIC_EXTERNAL_AGENTS_DIR` | unset | Directory containing additional agent definitions |
| `AGENTIC_TOOL_RECORD_DIR` | unset | Directory for per-run `tool_calls.jsonl` recordings ([ADR-063](adr/ADR-063-opt-in-tool-call-recording.md)); unset disables recording. The files hold unredacted tool arguments and results, so protect the directory |
| `AGENTIC_TOOL_RECORD_MAX_RESULT_BYTES` | `1048576` | Largest recorded tool result in bytes before it is cut; blank, zero, or invalid values use the default |
| `SHELL` | `/bin/bash` | Shell executable used by shell-enabled paths |

`AGENTIC_TOKEN_BUDGET` applies to the whole process, not to a single run or
tenant, and the shared client accumulates usage until the process ends.
Placeholder calls do not consume the budget.

Named YAML workflows default to the LangGraph engine, while `DAG` and `Pipeline`
objects that are generated at runtime use the native engine.

## Tool approval and agent-loop safety

| Variable | Default | Meaning |
|---|---|---|
| `AGENTIC_REQUIRE_TOOL_APPROVAL` | `0` | Require approval for every tool call |
| `AGENTIC_APPROVAL_REQUIRED_TOOLS` | empty | Comma-separated extra tool names that require approval |
| `AGENTIC_APPROVAL_TIMEOUT_SECONDS` | `1800` | Maximum wait for an approval decision; zero or negative disables the timeout |
| `AGENTIC_APPROVAL_QUEUE` | `0` | Hold each gated tool call until a person approves or denies it on the live run page |
| `AGENTIC_APPROVAL_MAX_PENDING` | half of the worker thread pool | Most calls that can wait at once; further calls are denied |
| `AGENTIC_SANITIZE_AGENT_LOOP` | `1` | Sanitize model output and web tool results on both engines, and all model input inside the native agent loop |

High-impact built-in tools can require approval even when the global flag is off,
and a required approval with no registered provider is denied.

`AGENTIC_SANITIZE_AGENT_LOOP` fails safe, so an unrecognized value leaves
sanitization enabled, but sanitization is skipped under `AGENTIC_NO_LLM`. What
it covers differs between the two engines:

- **Native engine:** the shared LLM client sanitizes every prompt and every
  response, including each turn inside the tool loop.
- **LangGraph engine:** `web_search` and `http_get` results that fail the check
  are withheld from the model, file and shell results pass with a logged
  warning, and secrets are masked in each step's final response before its
  outputs are parsed, so step outputs, context, traces and run results never
  carry them. The agent's intermediate turns inside a step are not scanned, and
  prompts are not sanitized on this path.

## HTTP authentication

### Static API key

| Variable | Default | Meaning |
|---|---|---|
| `AGENTIC_API_KEY` | unset | Require this key on protected `/api/*` routes |

When the key is set, clients may authenticate with either of two request
headers. The first is the bearer header:

```http
Authorization: Bearer <key>
```

The second is:

```http
X-API-Key: <key>
```

When the variable is unset, the protected API routes are open to any caller, so
set authentication before you expose the server.

Within `/api/`, only `/api/health` is public. OpenAPI (`/openapi.json`), Swagger
UI (`/docs`), ReDoc (`/redoc`), and `/metrics` are public too, and so is every
other path outside `/api/`, such as the static UI and `/ws/*`. The HTTP key
middleware and the rate limiter both skip these paths. WebSocket connections are
checked by the WebSocket handler itself rather than by this middleware.

### OIDC

OIDC (OpenID Connect) lets the server validate a bearer JWT (JSON Web Token)
from your identity provider, and the static API key remains available as a
fallback.

| Variable | Default | Meaning |
|---|---|---|
| `AGENTIC_OIDC_ENABLED` | `0` | Enable OIDC middleware |
| `AGENTIC_OIDC_ISSUER` | unset | Required issuer |
| `AGENTIC_OIDC_AUDIENCE` | unset | Required audience |
| `AGENTIC_OIDC_JWKS_URL` | unset | Required JWKS endpoint |
| `AGENTIC_OIDC_ALGORITHMS` | `RS256` | Comma-separated signing algorithm allowlist |
| `AGENTIC_OIDC_JWKS_CACHE_SECONDS` | `300` | JWKS cache time |
| `AGENTIC_OIDC_JWKS_TIMEOUT_SECONDS` | `5` | JWKS request timeout |
| `AGENTIC_OIDC_LEEWAY_SECONDS` | `60` | Allowed clock skew for time claims |

The server stops at startup if OIDC is enabled without an issuer, an audience, or
a JWKS URL. The `server` dependency extra supplies the JWT library.

## CORS, rate limiting, and lockout

| Variable | Default | Meaning |
|---|---|---|
| `AGENTIC_CORS_ORIGINS` | local origins | Comma-separated allowed browser origins |
| `AGENTIC_RATE_LIMIT_DEFAULT` | `60/minute` | SlowAPI per-IP limit string |
| `AGENTIC_RATE_LIMIT_DISABLED` | unset | Exact `1` disables the rate limiter (intended for tests) |
| `AGENTIC_DISABLE_RATE_LIMITING` | unset | Exact `1` lets the server start without `slowapi` installed and therefore with no rate limiting; without it, a missing `slowapi` aborts startup |
| `AGENTIC_AUTH_LOCKOUT_WINDOW_SECONDS` | `60` | Window for failed authentication attempts |
| `AGENTIC_AUTH_LOCKOUT_THRESHOLD` | `5` | Failures in the window before lockout |
| `AGENTIC_AUTH_LOCKOUT_DURATION_SECONDS` | `300` | Lockout duration |

CORS (cross-origin resource sharing) controls which browser origins may call the
server. The default list includes `localhost` and `127.0.0.1` on ports `5173`,
`8000`, and `8010`, and the implementation also permits loopback origins for
local development. For a deployment, set an explicit origin at the edge and in
this variable.

Rate-limit and authentication-throttle state is local to each process. Multiple
replicas therefore multiply the effective allowance unless an external gateway
enforces a shared limit. The rate limiter exempts the same public paths as
authentication does (see [HTTP authentication](#http-authentication)).

## File, shell, HTTP, and MCP boundaries

| Variable | Default | Meaning |
|---|---|---|
| `AGENTIC_FILE_BASE_DIR` | unset | Required sandbox root for file and git tools; unset fails closed |
| `AGENTIC_SHELL_ALLOWED_COMMANDS` | empty | Allowed command basenames; empty denies all shell commands |
| `AGENTIC_BLOCK_PRIVATE_IPS` | `1` | Reject private, loopback, link-local, reserved, and shared-address-space (`100.64.0.0/10`) HTTP targets |
| `AGENTIC_BLOCK_TEST_FILE_WRITES` | `0` | Refuse file-tool writes to test files, `conftest.py`, and the paths in `AGENTIC_PROTECTED_PATHS` |
| `AGENTIC_PROTECTED_PATHS` | empty | Comma-separated extra paths to protect when `AGENTIC_BLOCK_TEST_FILE_WRITES` is on |
| `AGENTIC_MEMORY_PATH` | unset | File path used by the built-in memory tool |
| `MAX_MCP_OUTPUT_TOKENS` | unset (25,000) | Token limit used by the MCP client's `ContextBudgetGuard` helper, which your code must call |
| `AGENTIC_SANITIZER_FAIL_OPEN` | unset | Only `1` (surrounding whitespace ignored) permits requests when sanitization is unavailable; every other value fails closed |

Set `AGENTIC_FILE_BASE_DIR` to the smallest directory that your tools need. Paths,
including symlinks, are resolved before the containment check runs.

`AGENTIC_SHELL_ALLOWED_COMMANDS` is an allowlist, not a sandbox. The shell tool
also blocks selected destructive commands and flags, but your deployment should
still enforce operating system, container, and identity boundaries.

Disabling `AGENTIC_BLOCK_PRIVATE_IPS` is appropriate only when workflows need
internal endpoints and another egress control covers the risk of server-side
request forgery (SSRF) and DNS rebinding.

Do not set `AGENTIC_SANITIZER_FAIL_OPEN=1` on an exposed deployment.

## Tracing and metrics

Tracing requires additional dependencies, which you install with the tracing
extra:

```bash
python -m pip install \
  -e "./agentic-workflows-v2[tracing]" \
  -c ci-constraints.txt
```

| Variable | Default | Meaning |
|---|---|---|
| `AGENTIC_TRACING` | `0` | Enable OpenTelemetry traces |
| `AGENTIC_METRICS` | `0` | Mount the Prometheus-compatible `/metrics` application |
| `AGENTIC_TRACE_SENSITIVE` | `0` | Include prompts, outputs, and tool arguments in spans |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://localhost:4317` | OTLP destination |
| `OTEL_EXPORTER_OTLP_PROTOCOL` | `grpc` | `grpc` or `http/protobuf` |
| `OTEL_SERVICE_NAME` | `agentic-workflows-v2` | Service name in traces |

`AGENTIC_TRACE_SENSITIVE=1` can send prompts, responses, tool arguments, and
retrieval queries to the tracing backend. Apply access control and retention
rules before you enable it.

The following command starts the server with tracing enabled:

```bash
AGENTIC_TRACING=1 \
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317 \
OTEL_EXPORTER_OTLP_PROTOCOL=grpc \
agentic serve --port 8010 --no-open
```

## Logging and audit records

| Variable | Default | Meaning |
|---|---|---|
| `LOG_FORMAT` | `text` | `text` or `json` |
| `AUDIT_LOG_ENABLED` | `0` | Enable audit event storage |
| `AUDIT_LOG_BACKEND` | `file` | `file` or `redis` |
| `AUDIT_LOG_FILE_PATH` | `.agentic_audit.jsonl` | File backend path |
| `AUDIT_LOG_REDIS_STREAM` | `agentic:audit` | Redis stream name |
| `AUDIT_LOG_MAX_EVENTS` | `10000` | Bound for stores that enforce a maximum |

The audit format uses chained hashes, which make later modification of a record
detectable. It is not an immutable external ledger, however, so protect the
storage and export the records when your retention policy requires stronger
guarantees.

## Redis and replay storage

| Variable | Default | Meaning |
|---|---|---|
| `REDIS_URL` | unset | Redis connection for shared circuit-breaker state and optional replay/audit backends |
| `REDIS_CIRCUIT_BREAKER_PREFIX` | `agentic:cb:` | Circuit-breaker key prefix |
| `REDIS_CIRCUIT_BREAKER_TTL` | `3600` | Circuit-breaker key lifetime in seconds |
| `REPLAY_STORE_BACKEND` | `auto` | `redis`, `sqlite`, `memory`, or automatic selection |
| `REPLAY_STORE_TTL` | `14400` | Redis replay key lifetime |
| `REPLAY_STORE_MAX_EVENTS` | `500` | Maximum retained events per run |
| `REPLAY_SQLITE_PATH` | repository `.agentic_replay.db` | SQLite replay database path |
| `REPLAY_STORE_RETENTION_SECONDS` | `3600` | Post-terminal retention for memory and SQLite replay data |

With `auto`, the server tries Redis, then SQLite, and then process memory,
depending on the installed dependencies and the configuration. If you select a
backend explicitly, install the matching `redis` or `sqlite` extra.

Redis does not make the built-in API rate limiter or authentication throttle
cluster-wide.

## LangGraph checkpointing

| Variable | Default | Meaning |
|---|---|---|
| `AGENTIC_CHECKPOINTER_URL` | unset | PostgreSQL connection URL for the LangGraph checkpointer |

To keep LangGraph checkpoints in PostgreSQL, install the `postgres` extra and
set the connection URL:

```bash
python -m pip install \
  -e "./agentic-workflows-v2[postgres]" \
  -c ci-constraints.txt
AGENTIC_CHECKPOINTER_URL=postgresql://user:pass@host:5432/database
```

When the variable is unset, LangGraph uses its in-memory checkpoint path.

## UI variables

Vite reads the frontend variables when it builds the application or starts the
development server.

| Variable | Default | Meaning |
|---|---|---|
| `VITE_API_PROXY_TARGET` | `http://127.0.0.1:8010` | Backend used by the Vite development proxy |
| `VITE_OTEL_ENABLED` | `false` | Enable browser tracing |
| `VITE_OTEL_ENDPOINT` | unset | OTLP/HTTP endpoint for browser spans |
| `VITE_AGENTIC_ENABLE_WORKFLOW_BUILDER` / `AGENTIC_ENABLE_WORKFLOW_BUILDER` | on in `vite` dev, off in builds | Compile-time flag for the `/workflows/:name/edit` editor route; a production build needs it set to `1` (dev can opt out with `0`) |

Restart Vite after changing these values.

## Minimal local configurations

### No provider calls

```bash
AGENTIC_NO_LLM=1 agentic serve --port 8010 --no-open
```

Placeholder mode checks only the flow of the application.
[No-LLM mode](NO_LLM_MODE.md) explains what it does not prove.

### Native engine without LangGraph

```bash
AGENTIC_DEFAULT_ADAPTER=native agentic serve --port 8010 --no-open
```

This configuration only lets the server start without the `langchain` extra. A
`POST /api/run` request still defaults to `adapter: "langchain"`, so it fails
unless the client sends `"adapter": "native"`. The `agentic validate` command
also still performs LangGraph compilation, which needs the `langchain` extra.

### Exposed service baseline

Before you expose the service to other users, set at least the following values:

```bash
AGENTIC_API_KEY=<random-secret>
AGENTIC_CORS_ORIGINS=https://app.example.com
AGENTIC_FILE_BASE_DIR=/app/data
AGENTIC_SHELL_ALLOWED_COMMANDS=
AGENTIC_BLOCK_PRIVATE_IPS=1
AGENTIC_SANITIZER_FAIL_OPEN=0
```

Also configure TLS, an edge rate limiter, storage, network egress, and secret
management outside the application process. See
[Security hardening](operations/security-hardening.md).

## See also

- [Environment template](https://github.com/tafreeman/agentic-runtime-platform/blob/main/.env.example)
- [CLI reference](cli-reference.md)
- [Security hardening](operations/security-hardening.md)
- [Deployment guide](deployment-guide.md)
- [Known limitations](KNOWN_LIMITATIONS.md)
