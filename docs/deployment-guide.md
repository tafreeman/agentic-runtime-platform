# Deployment guide

Use this guide to build and run the platform in containers and to configure it
for a production deployment. It also has the network ports, a checklist to work
through before you deploy, the security scanning tools, and the release
workflows.

## Docker builds

### Backend image

```bash
docker build --target production -t arp-backend:latest -f Dockerfile .
```

The `production` target installs the repo-root `agentic-runtime-tools` package plus
`agentic-workflows-v2` with `[server,tracing,langchain]` extras, pinned to
`ci-constraints.txt`, and starts the FastAPI application factory on port 8010.

### Frontend image

```bash
docker build --target frontend -t arp-ui:latest -f Dockerfile.ui .
```

The `frontend` target runs `npm ci && npm run build` and serves the resulting
single-page application (SPA) from a non-root nginx container on port 8080. Your
production ingress must route same-origin `/api` and `/ws` traffic to the
backend.

### Full stack with Docker Compose

```bash
docker compose up
```

The `docker-compose.yml` file defines a development stack, not a production one,
and it starts these four services:

- `backend`: FastAPI server on port 8010 (uvicorn with `--reload`)
- `frontend`: Vite dev server on port 5173, proxying API calls to `backend`
- `otel-collector`: OpenTelemetry Collector (OTLP gRPC on 4317, HTTP on 4318)
- `jaeger`: Jaeger all-in-one for trace viewing (UI on 16686)

## Production settings

Set these variables in your deployment environment, for example through
Kubernetes secrets, a cloud secrets manager, or a `.env` file for Docker Compose.
The [configuration reference](configuration.md) documents every variable, and
the ones you must decide for a production deployment are:

| Variable | Why | Requirement |
|---|---|---|
| Provider keys, such as `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` | Model calls; configure at least one provider you use ([provider table](configuration.md#model-providers)) | Required for model-backed workflows |
| `AGENTIC_API_KEY` | Bearer token for all `/api/` routes, sent as `Authorization: Bearer <key>` or `X-API-Key: <key>` | Mandatory |
| `AGENTIC_CORS_ORIGINS` | Comma-separated allowed browser origins, for example `https://app.example.com` | Mandatory; restrict to the real frontend origins |
| `AGENTIC_FILE_BASE_DIR` | Sandbox root for file tools; paths that escape it are rejected | Strongly recommended |
| `AGENTIC_BLOCK_PRIVATE_IPS` | Blocks HTTP tool requests to private, loopback, link-local, reserved, and shared-address-space (`100.64.0.0/10`) addresses, and re-validates redirect hops. Default on (`1`) | Set to `0` only with compensating controls |
| `AGENTIC_MEMORY_PATH` | File path for the persistent memory store. When unset, memory is in-process only and lost on restart | Set if memory must survive restarts |
| `AGENTIC_TRACING`, `AGENTIC_TRACE_SENSITIVE`, `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_PROTOCOL` | OpenTelemetry export. `AGENTIC_TRACE_SENSITIVE=1` adds prompts, outputs, and tool arguments to spans, so do not enable it where data-retention or PII rules apply | Tracing is off by default |

The server reads one Azure OpenAI pair, `AZURE_OPENAI_API_KEY` and
`AZURE_OPENAI_ENDPOINT`. Only the tools under `tools/llm/` read numbered pairs such
as `AZURE_OPENAI_API_KEY_0`, so those do not give the server failover. The
variables for Windows AI (Phi Silica) are covered in
[Windows AI](tools/windows-ai.md), and
[Security hardening](operations/security-hardening.md) explains how each control
behaves.

## Ports

| Service | Port | Protocol | Configuration |
|---|---|---|---|
| FastAPI backend | 8010 | HTTP / WebSocket | `uvicorn --port 8010` |
| Vite dev server | 5173 | HTTP | `vite.config.ts` |
| Vite hot-module reload | 5183 | WebSocket | Development only; `vite.config.ts` |
| OTLP gRPC | 4317 | gRPC | `OTEL_EXPORTER_OTLP_ENDPOINT` |
| OTLP HTTP | 4318 | HTTP/protobuf | Use with `OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf` |
| Jaeger UI | 16686 | HTTP | Docker Compose `jaeger` service |

## Production configuration checklist

Work through this checklist before you deploy to a production or shared
environment, because the defaults are set for local development.

### Authentication and network

- [ ] `AGENTIC_API_KEY` is set to a strong random value (minimum 32 characters)
- [ ] `AGENTIC_CORS_ORIGINS` is restricted to the actual frontend origin(s)
- [ ] `AGENTIC_BLOCK_PRIVATE_IPS=1` is set if the `http_ops` tool is enabled
- [ ] TLS termination is in place upstream of the FastAPI server (nginx, ALB, etc.)
- [ ] The backend is not publicly accessible on port 8010 without TLS

### File and path safety

- [ ] `AGENTIC_FILE_BASE_DIR` is set to a restricted directory that contains no sensitive system files
- [ ] Workflow definitions have been reviewed for tool allowlists; high-risk tools (`shell_ops`, `git_ops`, `file_delete`) require explicit per-step allowlisting

### LLM provider keys

- [ ] All API keys are stored in a secrets manager or environment injection, never in source code or Docker images
- [ ] Unused provider keys are not configured (reduces attack surface)

### Observability

- [ ] `AGENTIC_TRACING=1` with an OTEL collector configured for production trace ingestion
- [ ] `AGENTIC_TRACE_SENSITIVE` is NOT set (or explicitly reviewed) in environments subject to PII regulations
- [ ] Server logs are routed to a centralized log aggregator
- [ ] The health check endpoint (`GET /api/health`) is monitored by the load balancer or orchestrator

### Persistence

- [ ] `AGENTIC_MEMORY_PATH` is set to a persistent volume mount if cross-restart memory is needed
- [ ] The `runs/` directory is either mounted on persistent storage or backed up; it contains all run result JSON files

## Security scanning

These three tools check the source, the dependencies, and your commits for
security problems:

- **SAST (bandit).** `bandit` scans Python source for common anti-patterns. No
  CI job runs it, so run it manually during security audits. The `-ll` flag
  reports findings of MEDIUM severity and above, but still review LOW findings in
  an audit.

  ```bash
  bandit -r agentic-workflows-v2/agentic_v2/ agentic-v2-eval/src/agentic_v2_eval/ tools/ -ll -q
  ```

- **Dependency audit (pip-audit).** `pip-audit` checks installed packages
  against the OSV database for known CVEs. The `dependency-audit.yml` workflow
  runs it, alongside `npm audit` for the UI, and keeps the results JSON as a
  build artifact.

  ```bash
  pip-audit --progress-spinner off --desc
  ```

- **Secret detection (detect-secrets).** `detect-secrets` runs as a pre-commit
  hook that scans for API keys, tokens, and passwords before every commit, and a
  `.secrets.baseline` file in the repository root records approved false
  positives.

## CI and release workflows

`.github/workflows/ci.yml` is the main pipeline and runs on pushes to `main` and
on pull requests targeting `main`, and
[Contributing](CONTRIBUTING.md#what-ci-checks) describes what it checks. These
are the other workflows in `.github/workflows/`:

| File | Purpose |
|---|---|
| `codeql.yml` | CodeQL static analysis on push, PR and weekly; markdown/image/LICENSE/proofs-only PRs skip the analysis steps but the check still reports |
| `check-weakening.yml` | Flags PRs that lower a coverage floor, add a test skip or edit CI; warns until 2027-01-11, then fails without a `Check change reason:` line |
| `dependabot-auto-merge.yml` | Auto-merges passing Dependabot PRs (patch and minor updates, except pip) |
| `dependabot-relock.yml` | Re-resolves `uv.lock` and `ci-constraints.txt` for Dependabot pip PRs |
| `dependency-audit.yml` | pip-audit (Python packages) and npm audit (UI) CVE scans |
| `dependency-drift-check.yml` | Tests the `ek` and `eval` extras without the version constraints |
| `dependency-review.yml` | Dependency license and vulnerability review on PRs |
| `deploy.yml` | Release pipeline, triggered on version tags (`v*`); also runs as a build check on PRs that touch packaging inputs |
| `devcontainer-validate.yml` | Validates the devcontainer on changes to its inputs |
| `docs.yml` | Builds and deploys the docs site to GitHub Pages (the only Pages publisher; also regenerates and verifies the load report from `load/results/*.json`) |
| `eval-package-ci.yml` | Isolated CI for the `agentic-v2-eval` package |
| `infra-deploy.yml` | Reference infrastructure deployment (manual dispatch only; never run automatically) |
| `lean-proofs.yml` | Builds the Lean scheduler model and replays the executor against it |
| `nightly.yml` | Nightly E2E reliability run and API fuzzing with Schemathesis (fuzz findings warn until 2027-01-11, then fail the job) |
| `sbom.yml` | SBOM generation on release and weekly |
| `upstream-compatibility.yml` | Weekly tests against the latest stable `executionkit` and `agentic-evalkit`; advisory only |
| `weekly-telemetry-snapshot.yml` | Weekly CI-run statistics appended to a rolling ledger issue; never a PR check |
| `windows-workflows-ci.yml` | Windows workflow verification |
| `workflow-lint.yml` | actionlint and zizmor on PRs that change a workflow; warns until 2027-01-11, then fails |
