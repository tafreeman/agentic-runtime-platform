# Migrations

Check this page before you upgrade, because it lists the breaking changes since v0.3.0, newest first, with what broke and the replacement path for each one. Additive, safe changes belong in `CHANGELOG.md` instead.

---

## 1. Query-string dataset sample routes removed (2026-12-29)

### What changed

`GET /api/eval/datasets/sample-list` and `GET /api/eval/datasets/sample-detail` were removed. They had been deprecated since the path-based routes replaced them, and they only answered with a 302 redirect to those routes. The UI already calls the path-based routes.

### What breaks

A client that still calls either route gets `404 Not Found`, where it used to get the redirect.

### Replacement

| Removed route | Use instead |
| --- | --- |
| `/api/eval/datasets/sample-list?dataset_source=X&dataset_id=Y` | `/api/eval/datasets/X/Y/samples` |
| `/api/eval/datasets/sample-detail?dataset_source=X&dataset_id=Y&sample_index=N` | `/api/eval/datasets/X/Y/samples/N` |

`offset`, `limit` and `workflow` stay in the query string, and a slash inside the dataset ID stays as it is.

---

## 2. Unused modules removed (2026-12-28)

### What changed

Modules that nothing in the platform imports were removed, along with the `media` extra of `agentic-runtime-tools`, which existed only for one of them:

- `tools.core.local_media`, `tools.core.cache`, `tools.core.response_cache` and `tools.core.prompt_db`
- `tools.llm.langchain_adapter` and `tools.llm.list_gemini`
- `agentic_v2.scoring.multidimensional_scoring` and `agentic_v2.integrations.langchain`

These unused names went with them:

- `AgentAdapter`, `ToolAdapter` and `WorkflowAdapter` in `agentic_v2.integrations.base`
- `LangSmithTraceAdapter` in `agentic_v2.integrations.tracing`
- `get_server_signatures` in `agentic_v2.integrations.mcp.config`
- `set_circuit_breaker_state` in `agentic_v2.integrations.metrics`

### What breaks

Code that imports one of these modules raises `ModuleNotFoundError`, and code that imports one of the names raises `ImportError`. Installing with `[media]` prints a warning and no longer adds `numpy`. `PROMPTS_CACHE_ENABLED` has no effect, although in a normal install the response cache never loaded, so replies were not cached before either.

### Replacement

Call `LLMClient.generate_text()` in place of `LangChainAdapter`, and `LLMClient.list_gemini_models()` in place of `list_gemini`. For traces, use the OpenTelemetry adapter from `create_trace_adapter()` in place of `LangSmithTraceAdapter`. The others have no replacement, so copy the module from v0.3.0 if you depend on it.

---

## 3. Pre-1.0 compatibility shims and deprecated aliases removed (2026-12-28)

### What changed

Four pre-1.0 compatibility shim modules and two deprecated aliases were removed now that all internal callers import from the canonical modules directly:

| Removed path / alias | Canonical replacement |
| --- | --- |
| `agentic_v2.server.normalization` | `agentic_v2.evaluation.normalization` |
| `agentic_v2.engine.protocol` | `agentic_v2.core.protocols` (package-level re-exports in `agentic_v2.engine` remain) |
| `agentic_v2.engine.llm_output_parsing` | `agentic_v2.llm_output_parsing` |
| `agentic_v2.langchain.model_utils` | `agentic_v2.models.model_utils` |
| `agentic_v2.core.MemoryStore` / `agentic_v2.core.protocols.MemoryStore` | `agentic_v2.core.MemoryStoreProtocol` / `agentic_v2.core.memory.MemoryStoreProtocol` |
| `tools.evaluation_agent` | `tools.agents.evaluation_agent` |

### What breaks

Code importing any of the removed shim modules or aliases raises `ModuleNotFoundError` or `ImportError`.

### Replacement

Update imports to the canonical module or symbol listed in the table above.

---

## 4. The shell tools take a bare command name (2026-12-28)

### What changed

The `shell` and `shell_exec` tools, and `shell_run` on the LangGraph engine, compare a command's name with `AGENTIC_SHELL_ALLOWED_COMMANDS`. A command with a folder in front, such as `./python`, used to pass when its last part was on the list, so a file in the working folder could stand in for an allowed command. Now the command must be a bare name, and the tool finds it on `PATH`.

### What breaks

- A command with a path, such as `/usr/bin/git` or `.venv/bin/pytest`, is refused.
- A bare name is also refused when the program it finds is inside the working folder. This includes a virtual environment that a repository keeps in its own folder.

### Replacement

Use the bare name, such as `git`, and keep the program in a folder that is on `PATH` and outside the working folder.

---

## 5. The eval package's judges have no default model (2026-12-27)

### What changed

`PatternEvaluator.score_pattern()`, `StandardEvaluator.score_prompt()` and `LLMEvaluatorDefinition` defaulted to `gh:gpt-4o`, a GitHub Models identifier, and GitHub retired that service on 2026-07-30. They now have no default. The judge is the model you pass, then the definition's `model_id`, then the client's `default_model`.

### What breaks

A call that names no judge raises `ValueError` before it sends anything. It used to fail inside the provider call, which `score_pattern()` and `score_prompt()` reported as a failed evaluation with a score of 0.

### Replacement

Pass `model=` (or `model_override=` for `QualityEvaluator`), or set the judge once with `create_llm_client(model="ollama:llama3.2")`.

---

## 6. The root package is `agentic-runtime-tools`, and its clients are extras (2026-12-26)

### What changed

- The distribution that the repository root installs was called `agentic-tools`. It is now `agentic-runtime-tools`, because another project owns the old name on PyPI. The import package is still `tools`, so no import changes. Neither this package nor the two that depend on it are published on PyPI.
- Since 2026-12-21, `anthropic` and `openai` (the `llm` extra) and `langchain-core` (`langchain`) are no longer installed with the base package.

### What breaks

- A requirements file, constraints file or `pip install` command that names `agentic-tools` now gets the unrelated PyPI project.
- With only the base install, `LLMClient` calls to `openai:`, `azure-openai:`, `azure-foundry:` and `claude:` models raise `LLMClientError`, because the SDK is missing.

### Replacement

Install by path from the repository root, and name the extras you use. The `dev` extra of `agentic-workflows-v2` already asks for both:

```powershell
python -m pip uninstall agentic-tools
python -m pip install -e ".[llm,langchain]"
```

---

## 7. Workflow steps must meet a contract, and file access is held to the base folder (2026-12-21)

### What changed

- Every shipped workflow declares a contract for each step output and for each input that comes from another step ([ADR-052](adr/ADR-052-typed-step-artifact-contracts.md)). A step whose answer breaks one is asked again and then fails, on both engines, although with `AGENTIC_NO_LLM=1` only `code_artifact` contracts apply.
- `POST /api/run` refuses a file outside `AGENTIC_FILE_BASE_DIR`, or any file when it is unset, for the workflows that read a source file: `code_review`, `bug_resolution` and `consensus_review`.
- The native `search` and `grep` tools are held to `AGENTIC_FILE_BASE_DIR` and refuse to run when it is unset, like the other file tools.
- Ollama models are asked not to reason before they answer.
- The `tier0_parser` step returns `source`, `parsed_ast` and `code_metrics` as maps on both engines.
- `agentic run` saves a log of every step under `runs/`.

### What breaks

- A run that used to report success with an empty or missing step result now fails, and names the output. A source file that does not exist fails the run instead of being reviewed as text.
- An API or dashboard run that names a file returns 422 unless that file is inside the base folder.
- A native step that searched files without a base folder gets a refusal from the tool.
- A custom LangChain workflow that read `parsed_ast` or `code_metrics` as JSON text, or a native one that read `parsed_ast.raw_source`, no longer finds them.

### Replacement

Set `AGENTIC_FILE_BASE_DIR` to the smallest folder that holds the files you review or search, or send the code itself as the input. Read `source` instead of `parsed_ast.raw_source`. Set `OLLAMA_DISABLE_THINKING=0` to let Ollama models reason again, and pass `--no-log` to `agentic run` to save no log.

---

## 8. Environment references can no longer read server secrets (2026-12-14)

### What changed

Two settings name an environment variable whose value the server then uses. Both are now restricted, because each could be pointed at a server secret through the API:

- An `env:VAR` model override (in a workflow's `model_override`, including `env:VAR|fallback` and `env:VAR|`) is read only when the variable's name contains the word `MODEL` or `MODELS` and nothing that marks a credential or connection string (`KEY`, `TOKEN`, `SECRET`, `PASS`, `AUTH`, `DSN`, `URL` and similar). A name like `REVIEW_MODEL` qualifies; `OPENAI_API_KEY` or `MODEL_API_KEY` does not.
- A provider saved through the settings API may never read an `AGENTIC_*` variable. A provider with a custom `base_url` may send its key only where the server already sends it:
  - any key to a localhost or loopback endpoint (`localhost`, `127.0.0.1`, `::1`);
  - a vendor key to the host the server's environment sets for that vendor, following the pairing in `.env.example`. For example, `MISTRAL_API_KEY` may go to the host in `MISTRAL_BASE_URL`, `MISTRAL_ENDPOINT` or `MISTRAL_HOST`, and an `https` endpoint may not be used over `http`;
  - for any other endpoint, a variable named `ARP_PROVIDER_<NAME>`.
- The probe endpoint also dials the address the SSRF guard validated, and refuses a host name the guard could not resolve.

### What breaks

- A workflow whose `model_override` names any other variable fails with `Model override cannot read environment variable '...'`, even when it has a fallback.
- Saving a remote custom-endpoint provider whose key fits none of those rules returns 422. For example, `OPENAI_API_KEY` sent to a host other than the one in `OPENAI_BASE_URL` is refused. A provider already saved that way is refused when it is probed or used.

### Replacement

Put a model id in a variable named for a model (for example `REVIEW_MODEL`) and update the workflow to match. For a remote custom endpoint, either set the vendor's endpoint variable to that host (for example `MISTRAL_BASE_URL`), or move the key to `ARP_PROVIDER_<NAME>` (for example `ARP_PROVIDER_LAB_KEY`) and update the provider setting.

---

## 9. Step inputs that read an unknown step are rejected at load time (2026-12-08)

### What changed

A step input written as `${steps.X.outputs.K}` must now name a step `X` that exists in the workflow. Both the native engine and the LangGraph adapter check this when the workflow loads, and `agentic validate` reports a missing step as an error. Previously, such an input resolved to `null` at run time without any error. Experimental workflows are not checked.

When `X` exists and declares `outputs` but not `K`, the workflow still loads, because the agent may return keys it doesn't map (the built-in parser returns both `parsed_ast` and `code_metrics`). The loaders log a warning and `agentic validate` prints one. `raw_response` is never reported, since the runtime sets it on model steps.

### What breaks

A workflow whose reference names a misspelled or removed step now fails to load with `has step inputs that can never resolve`, naming the consuming step, the input and the missing step.

### Replacement

Correct the step name in the reference, or to keep an optional value, wrap the reference in `coalesce(...)`, which is not checked.

---

## 10. Dead GitHub Models rungs and the `include_gh_backup` parameter removed (2026-10-12)

### What changed

GitHub retired GitHub Models on 2026-07-30 ([ADR-016](adr/ADR-016-github-token-as-default-e2e-llm.md)), and its legacy endpoint no longer resolves. No tier chain in `model_registry.yaml` routes to `gh:` any more, `get_model_candidates_for_tier` dropped its `include_gh_backup` parameter, and `langchain.model_utils.GH_BACKUP_MODELS` no longer exists. Setting `GITHUB_TOKEN` therefore no longer appends backup models after a tier's local tail. An explicit `gh:` model identifier still builds, but it fails at the network call rather than at build time.

### What breaks

- Code that passes `include_gh_backup=` to `get_model_candidates_for_tier`, or imports `GH_BACKUP_MODELS`, raises `TypeError` / `ImportError`.
- Runs that relied on `GITHUB_TOKEN` as a last-resort fallback now fail with the real failure from the tier's local tail instead of a `gh:` connection error.

### Replacement

Remove the keyword argument and the import, since the tier's local tail is always the last candidate. If you need a cloud fallback, pin a different provider's model through `model_override` or a tier chain. See the root `CHANGELOG.md` entry "GitHub Models out of the tier chains".

---

## 11. Step scoring reports `unavailable` instead of an automatic 0.7 (2026-09-10)

### What changed

Step scoring no longer gives an automatic 0.7 score to any non-empty step output. Quality that was not measured now reports `status: "unavailable"` with a `reason`, and null `weighted_score`, `passed` and `avg_score`, while output presence remains a diagnostic. Averages exclude unavailable observations, so they reflect only measured scores. Runtime step scoring uses the optional EvalKit bridge ([ADR-042](adr/ADR-042-agentic-evalkit-adoption.md)), and without EvalKit installed you get explicit `unavailable` records rather than a missing listener.

### What breaks

Consumers of `metadata.step_scores` that assume numeric `weighted_score`, `passed` or `avg_score` fail on `null`, and dashboards that averaged the old constant now show gaps.

### Replacement

Treat those fields as nullable in your consumer code and branch on `status` / `reason` before you read a number. To get measured scores, install the `eval` extra.

---

## 12. `agentic_v2.rag`, the `agentic rag` CLI and the `[rag]` extra removed (2026-08-10)

### What changed

[ADR-057](adr/ADR-057-remove-rag-package.md) removed the `agentic_v2.rag` package (17 modules), the `agentic rag` CLI command group, the `[rag]` extra and `docs/rag/`. There is no deprecation shim, and the standalone [groundkit](https://github.com/tafreeman/groundkit) repository is the successor.

### What breaks

- `import agentic_v2.rag` and `agentic rag ...` fail.
- `pip install "agentic-workflows-v2[rag]"` no longer selects any extra; pip warns that the extra does not exist and installs the base package only.

### Replacement

Use groundkit for retrieval and call it from a tool or a workflow step. Remove `[rag]` from your install commands and constraints files.

---

## 13. `AGENTIC_SANITIZER_FAIL_OPEN` truthiness narrowed to exactly `"1"` (2026-05-09)

### What changed

The sanitization middleware's fail-open switch, which controls whether requests pass through when sanitization fails, no longer accepts the broad boolean synonyms. Prior to 2026-05-09, `AGENTIC_SANITIZER_FAIL_OPEN` accepted `"true"` and `"yes"` as truthy in addition to `"1"`. The current implementation (`server/middleware/__init__.py:_fail_open_enabled()`) strips surrounding whitespace and then compares strictly: **only `"1"` enables fail-open**. Any other value — including `"true"` and `"yes"` — is treated as fail-closed.

### What breaks

Deployments that set `AGENTIC_SANITIZER_FAIL_OPEN=true` or `AGENTIC_SANITIZER_FAIL_OPEN=yes` silently switch to fail-closed behavior: requests are rejected with HTTP 503 when the sanitizer is unavailable and HTTP 500 on sanitizer errors, instead of passing through unsanitized.

### Replacement

Update deployment scripts to `AGENTIC_SANITIZER_FAIL_OPEN=1` only when you are
deliberately debugging fail-open behavior, and do not use it on an exposed
deployment. [Configuration](configuration.md#file-shell-http-and-mcp-boundaries)
describes the switch.

---

## 14. `presentation/` system extracted to standalone repo (2026-04-22)

### What changed

The presentation, deck, and slide builder subsystem (its TypeScript sources, layout registry, theme tooling, and documentation) was extracted from this monorepo into a separate, private repository. The extraction is deliberate and permanent. This repository's public history was squashed, so you will not find the pre-extraction tree in the log.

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

A clean result is zero active matches. Historical references in the changelog or
in architecture decision records (ADRs) may remain, because they record the
migration.

### Replacement

- **Building a deck:** use the presentation system's new home, a private standalone repository.
- **Theme data:** do not reference it from here. If a workflow needs theme data, copy it into the workflow's input payload instead of re-introducing a cross-repo dependency.
- **Layout family names in a persona or prompt:** remove the reference, because no agent in this repo authors presentation content.

Reversing the extraction would take significant rework, so do not try to re-import the folder.

---

## 15. `AgentProtocol.run` signature tightened from `Any` to `object` (2026-04-21)

### What changed

The `run` method on `AgentProtocol` (in `agentic-workflows-v2/agentic_v2/core/protocols.py`) no longer accepts or returns `Any`. The signature is now:

```python
async def run(self, input_data: object, ctx: Optional[ExecutionContext] = None) -> object:
    ...
```

Type checkers were treating agent input and output as opaque. Tightening the annotation to `object` keeps call sites permissive while forcing downstream consumers to narrow the type intentionally.

### What breaks

Code that implemented `AgentProtocol` with `-> Any` or `input_data: Any` will now produce a mypy error in strict mode. Runtime behavior is unchanged — `object` accepts every value.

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

If you need to narrow the type of `input_data` inside your implementation, use `isinstance` checks or `TypedDict` casts — do not revert to `Any`.

### Out of scope

`ExecutionEngine.execute` still carries `workflow: Any`; tightening it was deferred.

---

## 16. Event wire format — `contracts/events.py` discriminated union (2026-04-21)

### What changed

The runtime previously emitted execution events as loosely structured
dictionaries, and they are now a Pydantic v2 discriminated union in
`agentic-workflows-v2/agentic_v2/contracts/events.py`. The current union
contains workflow, step, token, error, evaluation, and approval events. In your
consumer code, read the union definition instead of copying this list.

Both WebSocket broadcasts (`/ws/execution/{run_id}`) and SSE streams validate emitted events against this union before sending. [ADR-014](adr/ADR-014-pydantic-wire-format.md) ratified the change.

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

- Every breaking change gets an entry here in the same pull request that introduces the break.
- Entries are ordered newest first, so do not reorder or combine them.
- A replacement path must be real, so if it is not written yet, delay the migration.
