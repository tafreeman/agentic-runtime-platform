# Migrations

This document tracks breaking changes since v0.3.0, newest first. Each entry names what broke and the replacement path. Additive, safe changes belong in `CHANGELOG.md`, not here.

---

## 1. Step inputs that read an unknown step are rejected at load time (2026-12-08)

### What changed

A step input written as `${steps.X.outputs.K}` must now name a step `X` that exists in the workflow. Both the native engine and the LangGraph adapter check this when the workflow loads, and `agentic validate` reports it as an error. Before, such an input resolved to `null` at run time without any error. Experimental workflows are not checked.

When `X` exists and declares `outputs` but not `K`, the workflow still loads, because the agent may return keys it doesn't map (the built-in parser returns both `parsed_ast` and `code_metrics`). The loaders log a warning and `agentic validate` prints one. `raw_response` is never reported, since the runtime sets it on model steps.

### What breaks

A workflow whose reference names a misspelled or removed step now fails to load with `has step inputs that can never resolve`, naming the consuming step, the input and the missing step.

### Replacement

Correct the step name in the reference. To keep an optional value, wrap the reference in `coalesce(...)`, which is not checked.

---

## 2. Dead GitHub Models rungs and the `include_gh_backup` parameter removed (2026-10-12)

### What changed

GitHub retired GitHub Models on 2026-07-30 ([ADR-016](adr/ADR-016-github-token-as-default-e2e-llm.md)) and its legacy endpoint no longer resolves. No tier chain in `model_registry.yaml` routes to `gh:` any more, `get_model_candidates_for_tier` dropped its `include_gh_backup` parameter, and `langchain.model_utils.GH_BACKUP_MODELS` no longer exists. A `GITHUB_TOKEN` no longer appends backup models after a tier's local tail. An explicit `gh:` model id still builds, but fails at the network rather than at build time.

### What breaks

- Code that passes `include_gh_backup=` to `get_model_candidates_for_tier`, or imports `GH_BACKUP_MODELS`, raises `TypeError` / `ImportError`.
- Runs that relied on `GITHUB_TOKEN` as a last-resort fallback now fail with the real failure from the tier's local tail instead of a `gh:` connection error.

### Replacement

Drop the keyword and the import; the tier's local tail is always the last candidate. Pin a different provider's model through `model_override` or a tier chain if you need a cloud fallback. See the root `CHANGELOG.md` entry "GitHub Models out of the tier chains".

---

## 3. Step scoring reports `unavailable` instead of an automatic 0.7 (2026-09-10)

### What changed

The automatic 0.7 score for any non-empty step output is gone. Quality that was not measured now reports `status: "unavailable"` with a `reason`, and null `weighted_score`, `passed` and `avg_score`; output presence remains a diagnostic. Averages exclude unavailable observations. Runtime step scoring uses the optional EvalKit bridge ([ADR-042](adr/ADR-042-agentic-evalkit-adoption.md)); without EvalKit installed the observations are explicit `unavailable` records rather than a missing listener.

### What breaks

Consumers of `metadata.step_scores` that assume numeric `weighted_score`, `passed` or `avg_score` fail on `null`, and dashboards that averaged the old constant now show gaps.

### Replacement

Treat those fields as nullable and branch on `status` / `reason`. Install the `eval` extra to get measured scores.

---

## 4. `agentic_v2.rag`, the `agentic rag` CLI and the `[rag]` extra removed (2026-08-10)

### What changed

[ADR-057](adr/ADR-057-remove-rag-package.md) removed the `agentic_v2.rag` package (17 modules), the `agentic rag` CLI command group, the `[rag]` extra and `docs/rag/`. There is no deprecation shim. The standalone [groundkit](https://github.com/tafreeman/groundkit) repository is the successor.

### What breaks

- `import agentic_v2.rag` and `agentic rag ...` fail.
- `pip install "agentic-workflows-v2[rag]"` no longer selects any extra; pip warns that the extra does not exist and installs the base package only.

### Replacement

Use groundkit for retrieval and call it from a tool or workflow step. Remove `[rag]` from install commands and constraints files.

---

## 5. `AGENTIC_SANITIZER_FAIL_OPEN` truthiness narrowed to exactly `"1"` (2026-05-09)

### What changed

The sanitization middleware's fail-open switch no longer accepts the broad boolean synonyms. Prior to 2026-05-09, `AGENTIC_SANITIZER_FAIL_OPEN` accepted `"true"` and `"yes"` as truthy in addition to `"1"`. The current implementation (`server/middleware/__init__.py:_fail_open_enabled()`) uses a strict equality check: **only the exact string `"1"` enables fail-open**. Any other value — including `"true"` and `"yes"` — is treated as fail-closed.

### What breaks

Deployments that set `AGENTIC_SANITIZER_FAIL_OPEN=true` or `AGENTIC_SANITIZER_FAIL_OPEN=yes` silently switch to fail-closed behavior: requests are rejected with HTTP 503 when the sanitizer is unavailable and HTTP 500 on sanitizer errors, instead of passing through unsanitized.

### Replacement

Update deployment scripts to `AGENTIC_SANITIZER_FAIL_OPEN=1` only when
deliberately debugging fail-open behavior. Do not use it on an exposed
deployment. See
[Configuration](configuration.md#file-shell-http-and-mcp-boundaries).

---

## 6. `presentation/` system extracted to standalone repo (2026-04-22)

### What changed

The presentation, deck, and slide builder subsystem (its TypeScript sources, layout registry, theme tooling, and docs) was extracted from this monorepo into a separate, private repository. The extraction is deliberate and permanent. This repository's public history was squashed, so the pre-extraction tree is not in the log.

### What breaks

1. **Imports referencing `presentation/…`** from any tool, script, or doc in this repo fail. The core packages (`agentic-workflows-v2`, `agentic-v2-eval`, `tools`) never imported from `presentation/`, so they are unaffected.
2. **Docs that reference `presentation/`, `raw-themes/`, or the removed deck system** are stale.
3. **Tokens and components previously under `presentation/src/tokens/`** are no longer importable from here.

### How to detect the break

```powershell
# Returns active paths if a stale reference remains.
rg -n "presentation/" . `
  -g "*.md" -g "*.py" -g "*.ts" -g "*.tsx" `
  --glob "!docs/MIGRATIONS.md" `
  --glob "!CHANGELOG.md" `
  --glob "!docs/adr/**" `
  --glob "!**/node_modules/**" `
  --glob "!**/dist/**"
```

A clean result is zero active matches. Historical changelog or ADR references
may remain because they record the migration.

### Replacement

- **Building a deck:** use the presentation system's new home, a private standalone repository.
- **Theme data:** do not reference it from here. If a workflow needs theme data, copy it into the workflow's input payload instead of re-introducing a cross-repo dependency.
- **Layout family names in a persona or prompt:** remove the reference. No agent in this repo authors presentation content.

The extraction is not reversible without significant rework. Do not try to re-import the folder.

---

## 7. `AgentProtocol.run` signature tightened from `Any` to `object` (2026-04-21)

### What changed

The `run` method on `AgentProtocol` (in `agentic-workflows-v2/agentic_v2/core/protocols.py`) no longer accepts or returns `Any`. Signature is now:

```python
async def run(self, input_data: object, ctx: Optional[ExecutionContext] = None) -> object:
    ...
```

- **Motivation:** Type checkers were treating agent I/O as opaque; tightening to `object` preserves permissiveness at call sites while forcing downstream consumers to narrow intentionally.

### What breaks

Code that implemented `AgentProtocol` with `-> Any` or `input_data: Any` will now emit a mypy error in strict mode. Runtime behavior is unchanged — `object` accepts every value.

### Replacement

Change the signature in your implementation:

```python
# Before
async def run(self, input_data: Any, ctx: Optional[ExecutionContext] = None) -> Any:
    ...

# After
async def run(self, input_data: object, ctx: Optional[ExecutionContext] = None) -> object:
    ...
```

If you need to type-narrow `input_data` inside your implementation, use `isinstance` or `TypedDict` casts — do not revert to `Any`.

### Out of scope

`ExecutionEngine.execute` still carries `workflow: Any`; tightening it was deferred.

---

## 8. Event wire format — `contracts/events.py` discriminated union (2026-04-21)

### What changed

Execution events previously were emitted as loosely structured dictionaries.
They are now a Pydantic v2 discriminated union in
`agentic-workflows-v2/agentic_v2/contracts/events.py`. The current union
contains workflow, step, token, error, evaluation, and approval events. Read
the union instead of copying this list into a consumer.

Both WebSocket broadcasts (`/ws/execution/{run_id}`) and SSE streams validate emitted events against this union before sending.

- **Ratifying ADR:** [ADR-014](adr/ADR-014-pydantic-wire-format.md).

### What breaks

External consumers of the WebSocket or SSE stream that previously accepted loose dicts may encounter:

1. A stricter set of required fields per event type.
2. A `type` field that is now a literal discriminator, not an arbitrary string.

### Replacement

- **Python clients:** import the union and use `model_validate` / `model_dump` on messages.
- **TypeScript / JS clients:** use the generated interfaces in
  `ui/src/api/events.generated.ts` and the other `*.generated.ts` files.
  Regenerate them from `agentic-workflows-v2`:

  ```powershell
  python -m scripts.generate_ts_types
  npm --prefix ui run generate:types
  ```

  Use `python scripts/generate_schemas.py` for the broader committed JSON
  Schema snapshots checked by `tests/test_schema_drift.py`.
- **Evaluation-related fields:** `EvaluationCompleteEvent` now includes `passed`, `pass_threshold`, and a full `criteria` list (Epic 6 additive extension). Existing code that ignored unknown fields is fine; code that matched on a fixed shape may need updating.

---

## How this document is maintained

- Every breaking change gets an entry here in the PR that lands the break.
- Entries are newest-first; do not reorder or coalesce.
- A replacement path must be real. If it is not written yet, delay the migration.
