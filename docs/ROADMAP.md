# Roadmap

This is the backlog kept in the repository. Day-to-day tracking lives in issues,
while this file records the load-bearing multi-week arcs, so read it to see what
is planned, half done, or deliberately left out. To propose an initiative, add a
stub under **Proposed** and open a pull request for review, because a roadmap
entry without a pull request is only an aspiration.

> **Last verified against the repository:** 2026-12-26

## Next release

The next planned release is the `0.4.0-rc.1` platform bundle
(`release-manifest.toml`; see `CHANGELOG.md` under "0.4.0-rc.1").

## Partially implemented

[ADR-042](adr/ADR-042-agentic-evalkit-adoption.md) records the sliced migration
to `agentic-evalkit`. The package (`agentic-evalkit>=0.5.0,<0.6.0`) is available
through the runtime's optional `eval` extra, and the additive `evalkit_bridge`
module has landed. CI installs the extra in the `EK step-delegation
(approval-gate) tests` job, so the bridge is exercised rather than skipped.
Slices A-C are done: `step_scoring.py` scores through the bridge against
runtime-owned rubrics, and `scripts/eval_gate.py` no longer needs the legacy
package. Removing the in-tree `agentic_v2_eval` package (slices D and E)
is still future work.

## Proposed

### Epic 9: Multi-run comparison (candidate)

A frequent evaluation task is to compare two or three runs side by side (same
workflow, different prompts or adapters) to spot regressions. Some building blocks
exist: `agentic compare` runs one input through both engines, and the Evaluations
page compares two scored runs. That comparison is not saved, and the full
experience has not been built.

**Status:** Partially proposed in [ADR-012](adr/ADR-012-ui-evaluation-hub.md), to
be consolidated into an epic if prioritized.

## Out of scope

These items are listed here so that nobody quietly adds them to a sprint:

- **Presentation / deck system.** It was extracted to a separate repository on
  2026-04-22 (see [Migrations](MIGRATIONS.md)) and is not returning to this repo.
- **Cross-language agent workers.** This runtime is Python, and polyglot agents
  are intentionally deferred.
- **Multi-tenant billing and quotas.** Tenant isolation shipped in Epic 8, while
  billing and quota enforcement are deferred.

## Shipped

Full change lists are in [`CHANGELOG.md`](CHANGELOG.md) and the
[ADR index](adr/ADR-INDEX.md), which is the source of truth for decision status.

### April 2026 (v0.3.0)

Epics 1, 2, 3, 5, and 6:

- typed protocols, consolidated settings, and a schema-drift CI gate;
- a typed event wire format with a live DAG view;
- Windows development tooling (`setup-dev.ps1`, `port-guard`, `workflow-linter`);
- Console UI polish; and
- additive evaluation contracts and the Datasets browser.

### May 2026

- **Epic 8, production readiness.** Opt-in OIDC JWT authentication
  ([ADR-021](adr/ADR-021-jwt-oidc-authentication.md); `AGENTIC_API_KEY` stays the
  default path). Tenant-scoped runs and datasets
  ([ADR-022](adr/ADR-022-tenant-isolation.md)); `X-Tenant-ID` is a compatibility
  header, not a hard boundary (see
  [Known limitations](KNOWN_LIMITATIONS.md#45-x-tenant-id-is-client-supplied-and-spoofable-in-the-default-configuration)).
  Tamper-evident audit logging. Hash verification for local model weights
  ([Supply-chain security](SUPPLY_CHAIN.md) has the current enforcement boundary).
- **Epic 7, first-run experience.** A zero-credential `test_deterministic` run
  in the docs, a `GettingStartedCard` in the dashboard, `NoProviderConfiguredError`
  guidance, and a devcontainer PR check.
- **Two stabilization sprints.** Per-IP rate limiting and auth throttling, a DAG
  executor timeout watchdog, eager LangChain adapter validation, a Redis-backed
  circuit breaker, OTEL metrics and `/metrics`, W3C `traceparent` propagation,
  replay buffer persistence, JSON logs, and doc-drift CI checks.

### June 2026

- A safe AST expression interpreter replaced `eval()`
  ([ADR-024](adr/ADR-024-expression-evaluator-ast-sandbox.md)).
- Scoring and judge code moved into `agentic_v2.scoring`
  ([ADR-032](adr/ADR-032-extract-scoring-package.md),
  [ADR-033](adr/ADR-033-eval-config-project-root-resolution.md)).
- Retrieval modules shipped, then were removed; the standalone groundkit
  repository is the successor
  ([ADR-035](adr/ADR-035-rag-pipeline-architecture.md),
  [ADR-057](adr/ADR-057-remove-rag-package.md)).
- Model discovery overhaul and a curated model registry
  ([ADR-036](adr/ADR-036-ollama-sdk-backend.md) to
  [ADR-040](adr/ADR-040-curated-model-registry.md)).
- A bounded approval-gate timeout that fails closed
  ([ADR-041](adr/ADR-041-approval-gate-timeout.md)).

### July to December 2026

- Configurable workflow UI and evaluation scoring visibility
  ([ADR-043](adr/ADR-043-configurable-workflow-ui.md),
  [ADR-044](adr/ADR-044-evaluation-scoring-visibility.md)).
- Approval-gate hardening
  ([ADR-045](adr/ADR-045-build-app-approval-gate.md) to
  [ADR-047](adr/ADR-047-structural-tool-approval-gate.md)).
- SSE chat playground and OpenRouter provider
  ([ADR-050](adr/ADR-050-chat-playground-sse-and-openrouter-provider.md)).
- Typed step artifact contracts and the Evidence Ledger UI
  ([ADR-052](adr/ADR-052-typed-step-artifact-contracts.md),
  [ADR-054](adr/ADR-054-evidence-ledger-ui-and-model-packs.md)).
- Claude subscription backend and a cost-lane ceiling
  ([ADR-058](adr/ADR-058-claude-subscription-backend.md),
  [ADR-059](adr/ADR-059-model-cost-lane-ceiling.md)).
- One scheduling rule set for `DAGExecutor` and the orchestrator, modelled and
  proved in Lean 4 ([ADR-060](adr/ADR-060-scheduler-guarantees-lean.md)).
- JSON-safe secret masks and run-once LangGraph steps
  ([ADR-061](adr/ADR-061-json-safe-secret-masks.md),
  [ADR-062](adr/ADR-062-langgraph-join-once-semantics.md)).
- Opt-in tool-call recording for trajectory audits
  ([ADR-063](adr/ADR-063-opt-in-tool-call-recording.md)).
- A contract on every step handoff in the shipped workflows, on both engines
  ([ADR-052](adr/ADR-052-typed-step-artifact-contracts.md)).
- An MCP client library that completes the handshake with standard servers over
  stdio and WebSocket, though it is not wired into the CLI or server.

There is no Epic 4, because the number was allocated during planning but never
used, so do not reclaim it.

## How to propose new work

1. Open a PR that adds a subsection under **Proposed**. Include a problem
   statement, definition of done, rough sizing (story-weeks), and open
   questions.
2. If the work crosses an architectural boundary (new engine, new contract, new
   security surface), write an ADR at the same time (see
   [Contributing](CONTRIBUTING.md#write-an-adr)).
3. Once an epic is accepted for a sprint, add a short implementation note to its
   entry before execution begins.
4. When the epic ships, add a row under **Shipped** and link the final
   changelog entry.

An accepted roadmap entry is a promise to a reviewer, not to a user. Because
shipping dates slip and scope narrows, update the entry when reality changes.
