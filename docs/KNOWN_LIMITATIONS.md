# Known Limitations

> **Audience:** Operators, auditors, and contributors reading failing CI or trying to understand why something "works but not quite."
> **Last verified:** 2026-12-26 (sections 1.2 and 2.1 to 2.4); 2026-10-18 for the rest

This page records the limitations confirmed in the current checkout, so you can
tell an accepted design boundary from work that is not complete yet. Each item
lists its **Surface**, **Risk**, **Workaround**, **Status**, and where a fix is
expected. If your branch has moved past the date above, check the linked source
and tests, because the entry may be out of date.

---

## 1. Typed gates that are not fully enforced

### 1.1 Python ↔ TypeScript wire format is manually mirrored (partial)

Python models remain the source for frontend wire contracts, but only selected
shapes are generated and checked automatically. The drift gate covers
`ExecutionEvent`, `StepResultRecord`, `DAGResponse`,
`WorkflowInputSchemaResponse`, `WorkflowEditorStep`, `RunsSummaryResponse`,
`ChatRequest`, and `ChatStreamEvent`, with JSON schema snapshots under
`tests/schemas/` and the generated TypeScript files under `ui/src/api/`. Other
endpoint payloads remain manually maintained.

- **Surface:** Any new event field in the uncovered endpoints requires an edit in both files.
- **Risk:** Silent shape mismatches between backend emit and frontend decode for endpoints not yet covered by the drift gate.
- **Workaround:** When editing `contracts/events.py` or `server/models.py`, grep `ui/src/api/types.ts` for the type name and update in the same PR.
- **Status:** Partially resolved. The remaining manual boundary is recorded in [ADR-014](adr/ADR-014-pydantic-wire-format.md).
- **Upstream fix:** Extend gate coverage to the remaining endpoint payloads (not yet scheduled).

### 1.2 The 84% coverage gate scopes out optional provider/plugin surfaces

The 84% gate (`fail_under = 84` in `[tool.coverage.report]`, enforced by a `coverage report --fail-under=84` step) measures the whole runtime package except the modules that need an extra the coverage job does not install: about 700 of 28,700 statements. `[tool.coverage.run] omit` in `agentic-workflows-v2/pyproject.toml` lists them. They are the three ExecutionKit bridge modules, `agentic_v2/models/backends_claude.py`, and the Claude agent implementations in `agentic_v2/agents/implementations/`.

- **Why:** Without its extra, an omitted module cannot be imported, so it would count as uncovered whatever its tests do.
- **Surface:** The coverage badge does not include the omitted files. The `EK step-delegation (approval-gate) tests` job installs both extras and runs their tests, without measuring coverage.
- **Status:** Intentional. CI publishes a separate ungated `whole-repo-coverage` artifact across the runtime, eval package, and shared tools for visibility.
- **Upstream fix:** Measure the omitted modules in the job that runs their tests (not yet scheduled).

---

## 2. API quirks

### 2.1 LangChain adapter requires a separate extras install

Running `agentic run <workflow> --adapter langchain` requires the package to be installed with the `[langchain]` extra:

```bash
python -m pip install \
  -e "./agentic-workflows-v2[dev,server,langchain]" \
  -c ci-constraints.txt
```

A runtime install without the `langchain` extra succeeds, but `--adapter langchain` cannot resolve the adapter.

- **Surface:** `agentic_v2/langchain/` imports are guarded with `try/except ImportError`.
- **Risk:** Confusing first-run failure if a contributor installed minimal extras.
- **Workaround:** Install with the `langchain` extra (included in `just setup`), or pass `--adapter native` explicitly (`--adapters native` for `agentic compare`).
- **Status:** The extra stays optional by design; only the error timing improved. The server and CLI now fail early. `AdapterRegistry.validate_selected()` runs at FastAPI lifespan startup and raises `ConfigurationError` with an install hint before any request is processed. The CLI path calls it too (in `agentic_v2/adapters/workflows.py`, used by `agentic run` and `agentic compare`), so `agentic run --adapter langchain` fails before any step runs. See [ADR-020](adr/ADR-020-langchain-adapter-eager-validation.md).
- **Upstream fix:** One rough edge remains, and fixing it is a code change: `agentic compare` shows only a `failed` row for the missing adapter, with no install hint. If you see that row, the command to run from the repository root is `python -m pip install -e "./agentic-workflows-v2[langchain]" -c ci-constraints.txt`.

### 2.2 A saved run with placeholder output keeps the status `success`

When no model answers a step on the native engine, or the sanitizer blocks its prompt, the engine puts placeholder text in the step's outputs and still records the step as a success. A step with an output contract then fails, because placeholder text cannot meet the contract. Every model step in the shipped workflows declares contracts, so a shipped workflow with no provider ends `FAILED`. A step without a contract keeps the placeholder, and the run is reported as degraded:

- `agentic run` prints `Status: DEGRADED`, lists the steps, and exits 1. `agentic compare` counts the run as failed.
- The server's live `workflow_end` event carries `status: "degraded"` and `degraded_steps`.
- The saved run and `GET /api/runs/{filename}` keep `status: "success"`, and list the steps under `extra.degraded_steps`.

With `AGENTIC_NO_LLM=1` the placeholders are expected, so nothing is reported.

- **Surface:** `agentic_v2/engine/llm_placeholder.py`, `agentic_v2/server/execution.py`, `agentic_v2/workflows/run_logger.py`. The dashboard has no degraded state and shows such a live run as an error.
- **Risk:** Callers that read only the saved status can treat placeholder output as a real result.
- **Workaround:** Declare an [output contract](WORKFLOW_AUTHORING.md#typed-artifact-contracts) on every model step, and check `extra.degraded_steps` before you use a saved run.
- **Status:** Resolved for the CLI (PR #493) and the live event (PR #521). Open for the saved status and the dashboard.

### 2.4 Some providers work on only one engine

The two engines build model clients in different places, so their provider lists differ.

- **LangGraph engine only:** Mistral (`mistral:`) and DigitalOcean (`digitalocean:`). The native backend lists them in `LANGCHAIN_ONLY_PREFIXES` (`agentic_v2/models/backends.py`) and raises an error that says so.
- **Settings that differ:** The native engine reads `GEMINI_API_KEY` but not `GOOGLE_API_KEY`, and it ignores `OPENAI_BASE_URL`, so a custom OpenAI-compatible endpoint works on LangGraph only.
- **Risk:** A provider that works in one engine can fail in the other, or be called at its default address.
- **Workaround:** Use the default LangGraph engine for these providers and settings.
- **Status:** Open. Azure OpenAI and Azure AI Foundry, once native only, now work on both engines.
- **Upstream fix:** Not yet scheduled.

---

## 3. CI and environment dependencies

### 3.1 The blocking CI path does not prove live provider behavior

The regular CI path uses deterministic tests and `AGENTIC_NO_LLM=1` for its
no-credential smoke coverage. The evaluation workflow also has a live gate. Its
scheduled and manual runs fail without provider secrets, but a labelled pull
request gets no secrets, so its live job only skips.

- **Surface:** `.github/workflows/ci.yml` and
  `.github/workflows/eval-package-ci.yml`.
- **Risk:** A green pull request does not prove that every provider accepts the
  current request shape, streams correctly, honors tool choice, or handles
  current quota behavior.
- **Workaround:** Run targeted integration tests with each provider used by the
  deployment. Record the provider, model, endpoint, and date with the result.
- **Status:** Intentional. The default pull-request path remains deterministic
  and does not spend provider quota.
- **Upstream fix:** Keep opt-in live lanes and add provider-specific coverage
  only where credentials and cost controls are available.

### 3.2 Windows is a supported target but has specific gotchas

Windows needs some care in four places:

- Use PowerShell for the shipped `.ps1` lifecycle scripts.
- Use `npm --prefix agentic-workflows-v2/ui ...` from the repository root so
  the working directory is explicit.
- Use Windows paths or resolved `Path` objects when invoking Python file tools.
- Avoid passing PowerShell expressions containing `$` through another shell,
  which can expand them before PowerShell receives the command.

**Surface:** Developer workflow scripts. **Status:** Documented here and in [Troubleshooting](operations/troubleshooting.md#windows-notes). There is no single fix, so you need to know about each one.

---

## 4. Operational gaps

### 4.1 Rate limiting is in-process only

The `slowapi` global rate limiter and the `AuthThrottle` per-IP auth throttle store all counters in the server process's memory. In a multi-replica deployment (load balancer distributing across N instances), each replica maintains an independent counter, so the effective per-IP limits are multiplied by N.

- **Surface:** `agentic_v2/server/app.py` (slowapi setup), `agentic_v2/server/auth.py` (AuthThrottle).
- **Risk:** A determined caller can exceed the intended rate cap by distributing requests across replicas.
- **Workaround:** Run a single server replica, or enforce rate limits at the reverse proxy / API-gateway tier.
- **Status:** Accepted. The Redis backend shipped for the circuit breaker only; `slowapi` and `AuthThrottle` counters remain in-process.
- **Upstream fix:** Add a Redis backend for `slowapi` and `AuthThrottle` (not yet scheduled). See [ADR-018](adr/ADR-018-api-rate-limiting-and-auth-throttle.md).

### 4.2 Per-IP auth throttle shares the same multi-replica caveat

`AuthThrottle`'s per-IP 401-failure window is in-process for the same reason as §4.1. A distributed attacker who splits authentication-probe requests across replicas can stay under each replica's threshold while collectively exceeding the intended lockout threshold.

- **Surface:** `agentic_v2/server/auth.py` (`AuthThrottle` class).
- **Risk:** Brute-force auth attempts from a distributed source can evade per-replica lockout.
- **Workaround:** Same as §4.1: single replica or ingress-level throttling.
- **Status:** Accepted. `AuthThrottle` remains in-process.
- **Upstream fix:** Shared Redis store for `AuthThrottle` (not yet scheduled). See [ADR-018](adr/ADR-018-api-rate-limiting-and-auth-throttle.md).

### 4.3 Dashboard approval queue is opt-in, in-process, and shares run-level authorization

An injectable `ApprovalProvider` (`agentic_v2/governance/approval.py`) is consulted at **both** dispatch points before any high-impact tool runs, and the gate **fails closed**: a gated tool with no provider registered is denied, never executed. High-impact builtins (`shell`/`shell_exec`/`execute_python`, `file_write`/`file_delete`/`file_move`/`file_copy`/`directory_create`, `http`/`http_post`, `build_app`) and all MCP tools are gated by default.

An opt-in in-memory dashboard approval queue (`AGENTIC_APPROVAL_QUEUE=1`) now provides interactive pause-and-resume from `/live/{run_id}` across both native and LangGraph execution paths, with secret masking, truncation warnings, expiration deadlines, and audit logging. It remains disabled by default so headless or unattended deployments preserve fail-closed behavior unless explicitly opted in.

- **Surface:** `agentic_v2/governance/approval.py` (gate + `ApprovalContext`), `agentic_v2/server/approval_queue.py` (`ApprovalQueue`), `agentic_v2/server/routes/runs.py` (`GET/POST /api/runs/{run_id}/approvals`), `agentic_v2/contracts/events.py` (`approval_required` / `approval_decision` events), `ui/src/components/el/ApprovalGate.tsx` and `ui/src/pages/LivePage.tsx`.
- **Remaining limitations:**
  - **Single-process in-memory queue:** Pending approvals live in process memory and are denied on server shutdown/restart; multi-replica deployments cannot route an approval POST to a different worker than the one holding the blocked execution.
  - **No separate approver RBAC:** Any caller authorized to access a run under existing API key / OIDC / tenant rules can approve or deny its pending tool calls.
  - **Unauthenticated local mode:** When `AGENTIC_APPROVAL_QUEUE=1` is enabled without `AGENTIC_API_KEY` or `AGENTIC_OIDC_ENABLED`, the server logs a startup warning because approval endpoints are reachable by anyone with network access to the server.
- **Workaround:** Run a single server replica when using `AGENTIC_APPROVAL_QUEUE=1`, enable `AGENTIC_API_KEY` or `AGENTIC_OIDC_ENABLED` in shared environments, or register a programmatic `ApprovalProvider` (`PolicyApprovalProvider` / `CallbackApprovalProvider`) for unattended deployments. See [Approval gates in security-hardening.md](operations/security-hardening.md#approval-gates) and [ADR-067](adr/ADR-067-approval-queue-and-live-gate.md).
- **Status:** Opt-in live dashboard approval queue shipped and tested (`tests/server/test_approval_queue.py`, `tests/server/test_approval_routes.py`, `ui/e2e/approval-gate.spec.ts`). Durable multi-replica storage and separate approver roles remain future work.

### 4.4 SSRF guard cannot fully close DNS rebinding without network-layer egress control

The SSRF guard (`agentic_v2/security/url_guard.py`) validates a URL's resolved addresses before each request and re-validates every redirect hop. To resist DNS rebinding it also **pins the connection** to a validated address: the aiohttp path wraps the connector in a `GuardedResolver` that re-checks each address at connect time. The httpx (LangChain) path rewrites the request URL to the validated IP while carrying the real hostname in the `Host` header / `sni_hostname` extension.

- **Surface:** `agentic_v2/security/url_guard.py` (`validate_url_pinned`, `check_resolved_address`), `agentic_v2/tools/builtin/http_ops.py` (`GuardedResolver`), `agentic_v2/langchain/tools.py` (`_pin_request_target`).
- **Residual risk:** Pinning relies on the resolver returning the same answer the guard validated, and OS-level resolver caching is outside the application's control. A hostile authoritative DNS server with a near-zero TTL is a real threat model that application-layer checks alone cannot fully defeat. The guard is **defense-in-depth**, not a complete boundary.
- **Risk:** Where the server can reach internal services, an attacker controlling DNS for a hostname a workflow fetches could, in principle, steer a connection to a private or metadata address on any code path not covered by pinning.
- **Workaround:** For hostile-DNS threat models, add a **network-layer egress control** (an egress firewall, service-mesh authorization policy, or Kubernetes `NetworkPolicy`) restricting which addresses the server process may reach. Keep `AGENTIC_BLOCK_PRIVATE_IPS` on (the default).
- **Status:** Accepted. Application-layer guard and connection pinning are shipped and tested (`tests/test_ssrf_guard.py`); network-layer egress control is an operator responsibility, described under [HTTP tool and SSRF controls in security-hardening.md](operations/security-hardening.md#http-tool-and-ssrf-controls).
- **Upstream fix:** None planned at the application layer; this is inherent to resolving names in userspace.

### 4.5 `X-Tenant-ID` is client-supplied and spoofable in the default configuration

Tenant scoping ([ADR-022](adr/ADR-022-tenant-isolation.md)) resolves a tenant from OIDC claims first, then falls back to the `X-Tenant-ID` request header when OIDC is inactive, then to the `default` tenant. In the shipped default configuration, OIDC is disabled (`agentic_oidc_enabled` defaults to `False`) and no `AGENTIC_API_KEY` is set (`server/auth.py`: "all requests pass through unchanged"; `server/lifespan.py` warns "all API routes are publicly accessible"). Nothing authenticates the caller. As a result, `X-Tenant-ID` is entirely client-supplied, and any caller can select any tenant's scope by setting the header. Per ADR-022 the header is a *compatibility* mechanism, not a hard trust boundary.

- **Surface:** `agentic_v2/core/tenant.py` (`get_tenant_context`), `agentic_v2/server/auth.py` (`APIKeyMiddleware`, reads `AGENTIC_API_KEY`), `agentic_v2/settings.py` (`agentic_oidc_enabled`).
- **Risk:** With OIDC off and no API key, a caller can read or write another tenant's runs and datasets by choosing its `X-Tenant-ID`. Path-traversal checks still confine access to the *selected* tenant's directory, but nothing binds the request to the caller's *own* tenant.
- **Workaround:** Enable OIDC (`AGENTIC_OIDC_ENABLED=1`) so tenant/org claims, not the header, drive scoping, and/or set `AGENTIC_API_KEY`; or place the server behind an authenticating gateway that strips or validates `X-Tenant-ID`.
- **Status:** Accepted. `X-Tenant-ID` is a documented compatibility path for local/dev and API-key deployments (ADR-022), not a per-tenant security boundary in the unauthenticated default.
- **Upstream fix:** None at the header layer. Tenant enforcement needs an authenticated identity ([ADR-021](adr/ADR-021-jwt-oidc-authentication.md)) or a gateway.

### 4.12 `execute_python` is a best-effort denylist, not a sandbox

`CodeExecutionTool` (`execute_python`) runs model-supplied Python in a child process. Before running, it rejects code matching a denylist of risky imports, attributes and patterns. The `denylist=True` default enables that pre-flight check (the old `sandbox=` keyword is a deprecated alias for it), but the check does not isolate the process.

- **Surface:** `agentic_v2/tools/builtin/code_execution.py` (`_check_code_safety`, `_child_preexec`); tests in `tests/test_code_execution.py`.
- **Risk:** The denylist is in-child and bypassable; the child inherits the server's file system, network access, and environment. Memory and process rlimits are applied only on POSIX (`os.name != "nt"`), so on Windows only the timeout bounds the child. There is no Docker or container backend.
- **Workaround:** Keep `requires_approval` on (it is `True`, pinned by a test) and register an `ApprovalProvider`; with none registered the call is denied. For untrusted code, run the server itself inside a container or VM with network-layer egress control.
- **Status:** Accepted. Documented as approval-gated and best-effort only.
- **Upstream fix:** None planned; a container backend is out of scope.

### 4.6–4.11 Retired with the retrieval package

The six retrieval limitations previously recorded here are no longer current
ARP behavior because the package and command surface were removed. The removal,
migration boundary, and historical defects remain recorded in
[ADR-057](adr/ADR-057-remove-rag-package.md) and the changelog.

---

## 5. Documentation and process

### 5.1 Implementation plans for Epics 3, 5, and 6 are retrospective

Epics 1 and 2 had pre-implementation plans, but those planning artifacts are not carried in this repository. Epics 3, 5, and 6 shipped without prospective plan docs, so decision history for all of them is reconstructed from the changelog and ADRs.

- **Risk:** Decision rationale may be under-documented compared to prospective plans.
- **Mitigation:** Load-bearing decisions are captured in ADRs (`docs/adr/`).
- **Status:** Accepted; new epics are expected to ship with prospective plans.

### 5.2 Historical documents describe the version that created them

ADRs, design plans, audit reports, prompts, and changelog entries are retained
as records, so they may describe files, commands, or behavior that no longer
exist.

- **Status:** Intentional. Current engineer guidance lives outside the
  historical directories and is checked against the active code.
- **Upstream fix:** None. Add a new ADR, migration entry, or changelog entry
  instead of rewriting an older decision record.

---

## 6. How this list is maintained

- When you find a limitation in real use, add it here with a Status and a workaround. Do not hide limitations in issue trackers.
- When a limitation is fixed, remove the entry and link the fix from `CHANGELOG.md` under the release it shipped in.
- Refresh the "Last verified" date at the top whenever an entry is added, resolved, or materially changed.
