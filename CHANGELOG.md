# Changelog

## [Unreleased]

### Added

- The Runs page can cancel or delete several runs at once. The API gains
  `DELETE /api/runs/{filename}`, `POST /api/runs/bulk-cancel` and
  `POST /api/runs/bulk-delete`. An active run is never deleted.
- A run can be saved as an evaluation example with **Add to dataset**. The API
  gains `POST /api/eval/datasets/local` and
  `POST /api/eval/datasets/local/{dataset_id}/samples`. Files the app did not
  create, such as the golden cases, never change.
- The Workflows page can import, export, copy and delete a workflow. The API
  gains `GET /api/workflows/{name}/export`,
  `POST /api/workflows/{name}/duplicate` and `DELETE /api/workflows/{name}`.

## [0.4.0-rc.1] - 2026-12-28

This preview covers everything since v0.3.0. The bundle holds
`agentic-workflows-v2` 0.1.0, `agentic-runtime-tools` 0.1.0 and
`agentic-v2-eval` 0.3.0, as wheels and source archives on the GitHub release.
None of the three is on PyPI.

### Before you upgrade

[docs/MIGRATIONS.md](docs/MIGRATIONS.md) has the steps for each of these:

- The root package is now `agentic-runtime-tools`, and its provider clients are
  extras.
- Every step output in a shipped workflow must meet a contract, and tools that
  read files stay inside `AGENTIC_FILE_BASE_DIR`.
- The shell tools refuse a command with a path in front, and a program inside the
  working folder, such as a repository's own virtual environment.
- An environment reference in a workflow can no longer read a server secret.
- A step input that reads an unknown step is rejected when the workflow loads.
- Step scoring reports `unavailable` when nothing measured the step, instead of
  an automatic 0.7.
- The judges in `agentic-v2-eval` have no default model.
- The `agentic_v2.rag` package is gone. GroundKit replaces it.
- GitHub Models is out of the tier chains.
- Every tier names newer models, so a pinned model id may need an update. With
  `OLLAMA_API_KEY` set, tiers 2 to 4 try Ollama Cloud first, and each call uses
  credits from your Ollama plan.
- Four old import paths, `core.MemoryStore` and `tools.evaluation_agent` are gone.

### Added

- **Workflows:** `plan_tribunal` and `app_improvement_review`, and
  `agentic validate --strict`.
- **Models:** a curated registry with drift checks, a cost ceiling
  (`AGENTIC_MAX_COST_LANE`), and Mistral, DigitalOcean and Claude subscription
  support.
- **Dashboard:** the Evidence Ledger design, named model packs, and a chat
  playground that takes images. A setting changes the keyboard shortcuts or turns
  them off, and screen readers get better labels and status messages. The
  workflow editor and the model packs warn before unsaved changes are lost.
- **Server:** sign-in through an OIDC provider, separate data for each tenant, an
  audit log, rate limits and a Prometheus metrics endpoint.
- **MCP:** the client speaks the 2026-07-28 revision and streamable HTTP, and
  still works with older servers. A workflow step can call MCP tools, and every
  call waits for the approval gate.
- **Tracing:** workflow and agent spans carry the standard OpenTelemetry
  `gen_ai.*` names.
- **Records:** opt-in recording of every tool call.
- **Proof:** a Lean model of the native scheduler, replayed against the engine.

### Fixed

- **Engine:** both schedulers follow one set of rules. A run fails when a step
  never finished, a timeout is reported as a timeout, and a run without a working
  model is reported as degraded.
- **LangGraph:** a step that waits on several others runs once, after all of
  them. A failed stream no longer runs the workflow a second time.
- **MCP:** the client connects to servers that follow the specification, and one
  slow server no longer holds up calls to the others.
- **Dashboard:** a failed request shows its error with a Retry button, and a page
  that crashes no longer takes the header and sidebar with it.
- **Server:** the dataset and run lists are cached, and reading them no longer
  holds up other requests.
- **Models:** retired NVIDIA, GitHub, OpenAI and Gemini model names are replaced,
  and the newer Claude models no longer reject the settings that ARP sends.

### Security

- The approval gate covers every tool on the LangGraph engine, and web results
  that fail the safety check are withheld from the model.
- The most severe finding decides in the sanitizer. Before, a medium finding
  could hide a high one.
- The SSRF guard blocks shared address space and private addresses wrapped in
  6to4.
- A failed agent's error message stays off its trace span unless
  `AGENTIC_TRACE_SENSITIVE=1`.
- Live run streams are limited to the tenant that owns the run.
- A workflow's prompt file must sit inside the prompts folder.
- The compose file publishes the backend on loopback only, and the Azure
  template requires an API key.

The entries below have the detail behind this summary, newest first.

### The MCP client connects to standard servers

- The client could not finish the handshake with a server that follows the MCP
  specification, and could not send over WebSocket at all. Listing, reading,
  prompts and tool calls now work over stdio and WebSocket.
- Server messages up to 16 MiB are accepted over stdio. The limit was 64 KiB.
- A handshake that times out is retried on a new connection.

### Slimmer `agentic-tools` base install

- `anthropic`, `openai`, `langchain-core` and `numpy` moved out of the base
  dependencies into the `llm`, `langchain` and `media` extras. To keep the old set,
  run `pip install -e ".[llm,langchain,media]"`. The `dev` extra of
  `agentic-workflows-v2` already asks for all three.
- The root `agentic-tools` package is marked `Private :: Do Not Upload`.

### LangChain engine: every tool gated, web results checked

- `AGENTIC_REQUIRE_TOOL_APPROVAL` and `AGENTIC_APPROVAL_REQUIRED_TOOLS` now apply
  to every LangChain-engine tool. Before, only `file_write` and `shell_run` were
  gated, so a listed `file_read` or `http_get` still ran.
- `web_search` and `http_get` results that fail sanitization are withheld from the
  model. File and shell results pass unchanged with a logged warning.
  `AGENTIC_SANITIZE_AGENT_LOOP=0` turns the check off.

### Sanitizer: the most severe finding now decides

- `ClassificationPolicy` compared `Severity` members by spelling, so `medium`
  outranked `high` and `critical`. A secret next to any medium finding was
  classified `redacted` and passed through unchanged, and a high finding next to
  a low one was classified `clean`, so a prompt injection with a zero-width
  character passed. Such content is now `blocked`, on the HTTP boundary and in
  the native agent loop.

### Network exposure: loopback-only compose, authenticated Azure ingress

- `docker-compose.yml` now publishes the backend as `127.0.0.1:8010:8010`; the
  dev stack runs without `AGENTIC_API_KEY`, so it must not listen on all interfaces.
- `infra/azure/main.bicep` gains a required `@secure()` `agenticApiKey` parameter
  (no default) wired to a container-app secret and the `AGENTIC_API_KEY` env var,
  so the externally ingressed app cannot be deployed unauthenticated. The example
  param file reads it from the environment. No bind-address startup guard was added:
  the image binds `0.0.0.0` by design inside the container.
### `execute_python` honesty: best-effort denylist, not a sandbox

- The `CodeExecutionTool` docstring and description no longer claim "no file/network
  access" or a Docker sandbox. Neither is a real boundary: the denylist runs in the
  child, rlimits are POSIX-only, and there is no container backend. New
  `docs/KNOWN_LIMITATIONS.md` section 4.12; a test pins `requires_approval is True`.
- The constructor flag is renamed `sandbox=` → `denylist=`, since it only toggles the
  denylist. `sandbox=` still works and emits a `DeprecationWarning`. `_sandbox_preexec`
  is now `_child_preexec`, and the in-child import error says "blocked by the
  execute_python denylist" instead of "not permitted in sandbox mode".

### Strict mypy extended to tools/builtin, security and governance

- Removed the `ignore_errors = true` mypy override for `agentic_v2.tools.builtin.*`
  and fixed the errors it hid (annotations and `Any`-returning calls; no
  `type: ignore` added). `_FileMemoryStore` annotations that its own `list` method
  shadowed now use `builtins.list`.
- CI's `Mypy (strict engine + contracts)` step now also checks
  `agentic_v2/tools/builtin`, `agentic_v2/security` and `agentic_v2/governance`
  (same flags); the check name is unchanged. Suppression baseline lowered (7 -> 6
  `ignore_errors` modules).

### Native engine reaches Ollama Cloud; nightly live gate pinned to Beam

- **`OllamaBackend` routes cloud models to ollama.com.** With `OLLAMA_API_KEY`
  set and the model not served by the local daemon, the native backend now
  calls `https://ollama.com` with bearer auth, the rule the LangChain builder
  already applied (ADR-051 amendment). Before, `run_workflow` on a host with no
  daemon could never reach a cloud model.
- **`AGENTIC_MODEL_TIER_{N}` is honoured by the native router.**
  `ModelRouter.get_chain` tries that tier's override first, then the registry
  chain; a registered or scoped chain still wins. `SmartModelRouter` keeps an
  eligible pin ahead of its health ranking (which would otherwise prefer an
  untried fallback after the pin's first slow success). The LangChain engine
  already read it.
- **A skipped attempt moves on to the next model.** `get_model_for_tier` takes
  `exclude=` and both retry loops (`call_with_fallback`, `run_with_fallback`)
  pass the models already attempted, so a full bulkhead or a resolved circuit
  no longer reselects the same model and ends the request.
- **The cloud reroute asks the backend's own daemon** (`is_served_locally` and
  its tags cache now take a base URL) and rebuilds the ollama.com client when
  `OLLAMA_API_KEY` changes.
- **`ollama:beam:cloud` is in the registry** with cost lane `free` (tagged free
  in the ollama.com library, 2026-10-29), in no tier chain.
- **The nightly `eval-live-gate` pins every tier to `ollama:beam:cloud`**, using
  the existing `OLLAMA_API_KEY` repo secret.

### Live eval gate can no longer pass without calling a model

- **A live run that reached no model now fails.** When every model in a tier's
  chain fails, `agent_resolver` returns a placeholder (`status:
  "llm_unavailable"`) and the step still reports success; `--live` scored that
  structure and could pass. `eval_gate.py --live` now fails the case and names
  the placeholder steps.
- **`--require-live`.** A skipped live run (no provider key, or
  `AGENTIC_NO_LLM` set) exits 1 under this flag. The nightly and manual
  `eval-live-gate` runs pass it; labelled pull requests keep the plain skip.
  Every skip is also written to the GitHub Actions job summary.
- **`OLLAMA_API_KEY` counts as a live credential** and is passed to the job, so
  `ollama:` ids that are not pulled locally can reach ollama.com (ADR-051).
- **The PR-time gate is labelled for what it is.** `eval-golden-gate` is a
  scorer regression gate over committed results; the docs no longer imply it
  measures model output quality.

### CI pruning: fewer jobs, same required checks

- **No required status check changed.** Every required context keeps its job id
  and name; path gating is job-level only (a `changes` job in `ci.yml` and
  `eval-package-ci.yml`, CodeQL gates its steps), pushes to `main` run
  everything, and the gates fail open.
- **Consolidated jobs.** `lint` now also runs the suppression ratchet, pydocstyle,
  workflow validation, doc-drift and homepage-stat checks, the Dockerfile
  constraint pins and the `ci-constraints.txt` vs `uv.lock` check;
  `ek-delegation-tests` also runs the claude, EvalKit and scoring-without-legacy
  suites; `python-smoke` also runs `tools/tests` and no longer repeats the runtime
  unit suite; `frontend-build` also runs the vitest coverage gate. The absorbed
  checks are now merge-blocking.
- **PR concurrency.** A newer push cancels the superseded PR run; main-branch runs are
  never cancelled. The non-existent `agenticv2` branch is gone from every trigger.
- **Playwright runs once per PR.** The 5x repeat moved to `nightly.yml`, which now
  runs the streaming spec 50x, the first-span sample, the SLO-data publish, then the
  full suite 5x (last, so it cannot affect SLO publishing).
- **Pages publishing is one workflow.** `load-report-pages.yml` is folded into
  `docs.yml` (serialized, with the load-report drift check), which also fixes three
  broken links that had failed the strict docs build.
- **New:** `weekly-telemetry-snapshot.yml` (CI-run statistics ledger).

### Discovered ONNX models run in chat, with weight verification

- **`onnx:<folder>` model ids now work in `/api/chat` and `get_chat_model`.**
  They route to a new `build_onnx_model` over `OnnxBackend` (prompt-only, no
  tool-calling) instead of falling through to Ollama. Ids must be relative
  folders containing `genai_config.json` under the configured ONNX roots; the
  backend keeps one model loaded at a time.
- **`AGENTIC_STRICT_MODEL_VERIFY=1` now covers `OnnxBackend`.** Weights are
  verified once per cached path before loading; non-strict mode only logs.

### Run logger filters safely and writes records atomically

- **`RunLogger.list_runs(workflow_name)` no longer treats the name as a glob.**
  The name is sanitized like the filename segment, and when sanitizing is lossy
  (for example `team/flow` vs `team_flow`) the recorded `workflow_name` is
  confirmed, so unrelated runs are not returned. Non-run JSON files are skipped.
- **Run records are written atomically.** `log()` and `annotate_run()` write a
  temp file and replace the record, so readers never see a partial file. The
  replacement keeps the original mode bits, extended attributes/ACLs and (when
  permitted) ownership.

### Tools inventory command and classify_error repaired

- **`python -m tools.llm.model_inventory` works from the repository root.** It
  imported `llm_client` as a top-level module, resolved the repo root one level
  too shallow and pointed at a missing Windows AI bridge path. This resolves
  Known Limitations 4.12.
- **`tools.core.errors.classify_error` accepts `return_code` again** (accepted,
  currently unused). The `tools-tests` job no longer deselects its test, which
  resolves Known Limitations 4.15.

### NVIDIA free-tier discovery reports what the catalog says

- **`model_probe --discover` no longer lists every hosted NVIDIA model as free.**
  `/v1/models` has no free-tier flag, so the NVIDIA entry now checks the
  build.nvidia.com "Free Endpoint" catalog (38 entries) against the live list.
  The entry reports `free_available` (catalog models the API serves),
  `free_catalog_only` (catalog models the API does not serve), and
  `free_endpoint_catalog_count`. Consumers of `-o` output that read the old
  `available` list as "free" should read `free_available` instead.
  The IDs in both lists carry the same `nvidia:` prefix as `available`.
- **The free status is `unknown` unless the hosted API answered.** A self-hosted
  `NVIDIA_NIM_HOST`, an unset host, or a failed `/models` call sets
  `free_status` to `unknown` with empty free lists, rather than classifying
  on-prem or unavailable models.

### Benchmark LLM judge runs again

- **The benchmark pipeline's LLM-judge path was silently off, and is back.**
  `tools/agents/benchmarks/evaluation_pipeline.py` imported its report helpers
  from `llm_evaluator` after they had moved to `evaluator_reporting`. The
  optional-import guard swallowed the `ImportError`, so `HAS_LLM_EVALUATOR`
  was always `False` and every `evaluate_task_output_llm` call fell back to
  legacy pattern matching. It now makes the LLM-judge call again. Benchmark
  scores produced from here on are judge scores, not pattern-match scores, and
  each scored task costs one extra provider call, so compare runs only within
  one side of this change.
- **Ten `tools/tests` cases gate again.** They were deselected in the
  `tools-tests` CI job as "stale"; they were catching this bug. A new test
  fails if the import guard masks a broken in-repo import. One unrelated case
  stayed deselected until `classify_error` was repaired (see "Tools inventory
  command and classify_error repaired" above).

### Eval gate scores through the runtime, and rejects bad inputs

- **`eval-golden-gate` no longer needs `agentic-v2-eval`.** `scripts/eval_gate.py`
  scores through the new `agentic_v2/scoring/criterion_aggregation.py`, and the
  evalkit bridge uses the same arithmetic (ADR-042). A missing criterion keeps
  its weight in the average, where EvalKit drops it. The CI job installs the
  runtime package instead of the legacy one and also runs the gate-independence
  and mocked-live tests. The legacy package is not removed yet.
- **The gate now fails on bad score inputs instead of scoring them 0.** A null,
  boolean, malformed or non-finite score in a manifest or golden result, a
  missing rubric criterion, and a threshold outside `[0, 1]` each fail the
  run. Before, they were coerced to 0 and could still pass. If a dataset
  maintained outside this repo relied on that, fix its scores.

### Secret masks keep JSON replies parseable

- **Masking no longer corrupts JSON replies.** The response sanitizer masks
  secrets before step outputs are parsed. Its `password=`/`api_key=`-style
  masks ran to the next whitespace, so a secret inside a JSON string also took
  the string's closing quote and the following comma, and the reply stopped
  parsing. A mask now ends at that closing quote when the secret before it is
  long enough to match. Detection is unchanged, and a value too short before
  the quote is masked in full as before (ADR-061).
- **More connection strings are masked, and fewer harmless URLs.**
  `postgresql://`, driver URLs such as `postgresql+asyncpg://` and
  `mysql+pymysql://`, `mongodb+srv://`, `rediss://` and password-only
  `redis://:password@host` now match `connection_string`. Before, credentials
  in those URLs reached step outputs unmasked. A match now needs a real
  `user:password@` before the host. So a credential-free URL with a port and
  an `@` in its query (`postgresql://db:5432/app?contact=ops@example.com`) is
  no longer masked.
- **`SecretDetector.version` is now `1.1.0`.** Sanitization results record
  it, so they show which rules produced them.

### GitHub Models out of the tier chains

- **No tier chain routes to `gh:` any more.** GitHub retired GitHub Models on
  2026-07-30 (ADR-016), and its legacy endpoint, `models.inference.ai.azure.com`,
  no longer resolves. `gh:openai/gpt-4o-mini` is gone from tier 1 and
  `gh:openai/gpt-4o` from tiers 2-5. Nothing replaces them: each tier still has
  three cloud rungs ahead of its local Ollama tail. Both ids stay in
  `model_registry.yaml` as `deprecated` with `tiers: []` and curated `paid`, so
  `AGENTIC_MAX_COST_LANE=free` routing does not change.
- **A `GITHUB_TOKEN` no longer appends backup models after the local tail.**
  `get_model_candidates_for_tier` dropped its `include_gh_backup` parameter and
  `langchain.model_utils.GH_BACKUP_MODELS` is gone. The backup append put
  `gh:openai/gpt-4o-mini` after `ollama:qwen3-coder:30b`. So when the local
  model failed, the step crossed into a dead paid provider and reported
  "last model=gh:openai/gpt-4o-mini: Connection error" in place of the real
  failure. The tier's local tail is now always the last candidate.
- **An explicit `gh:` model id still builds.** The provider, its discovery and
  the `GITHUB_TOKEN` gate are unchanged, so a pinned `gh:` id fails at the
  network, not at build time.

### Retired NVIDIA DeepSeek V4 models and judge default

- **Tiers 2-3 now use `nvidia:z-ai/glm-5.3-flash` as their NVIDIA rung, and
  tiers 4-5 use `nvidia:z-ai/glm-5.3`.** NIM retired
  `deepseek-ai/deepseek-v4-flash` and `deepseek-ai/deepseek-v4-pro` on
  2026-08-07 and now answers HTTP 410 Gone for both. The boot drift check had
  already quarantined them, so these tiers were routing around the gap without
  saying so. Both replacements were chat-verified through `POST /api/chat` on
  2026-10-11. `deepseek-ai/deepseek-v4.1-flash` was correct on every call, but
  six calls in a row took 45-66s each, so it lost the tier 2-3 slot to
  `glm-5.3-flash`. Both new rungs stay curated `paid`, like the entries they
  replace, so `AGENTIC_MAX_COST_LANE=free` routing does not change. A new
  registry test pins that: under a free ceiling, each tier keeps only its local
  Ollama tail.
- **`special.judge_default` is now `nvidia:z-ai/glm-5.3`.** The old default,
  `deepseek-v4-pro`, made every default `LLMJudge` call fail with a 410 from
  2026-08-07 on. Explicit-model judging has no fallback, so those runs got no
  score at all. Judge scores from now on are not comparable with
  `deepseek-v4-pro` scores from before that date. The SWE-fix A/B campaign is
  not affected, because its advisory judge (`evals/swe_ab/judge_free.py`, weight
  0.0) doesn't read this slot.
- **NIM requests for `z-ai/glm-*` also send `reasoning_effort: "low"`.** GLM
  ignores the `chat_template_kwargs: {"thinking": false}` field every NIM
  request already carries, and on a long input it spent the judge's whole
  1,200-token budget reasoning, returning no answer. `"low"` is the lowest
  level GLM honours. GLM also gets `chat_template_kwargs.clear_thinking: true`,
  so an earlier turn's reasoning is never re-rendered into the prompt (702 vs 41
  prompt tokens when one is present). Neither engine sends reasoning back today,
  and a new test pins that. Both engines send these fields, and
  `NVIDIA_DISABLE_THINKING=0` still turns all of it off. `LLMJudge` now raises a clear "returned no answer
  (finish_reason=…, max_tokens=…)" error for an empty or null reply instead of
  an `AttributeError`.
- **Seven retired ids are gone from the NIM free-endpoint block:**
  `deepseek-v4-flash-0731`, `deepseek-v4-pro-0813`, `minimax-m3`,
  `mistral-nemotron`, `nemotron-3-nano-30b-a3b`, `gpt-oss-120b` and
  `step-3.7-flash`. Each returned 410 on 2026-10-11. The registry comment now
  lists their end-of-life dates. `tools/llm/model_registry.py` also drops the
  three retired ids it still marked `working` and lists the two replacements.

### Reviewer reports survive damaged JSON

- **`review_report` keeps the whole report.** Before, a reviewer reply whose
  JSON failed to parse was stored as only `{"overall_status": ...}`, dropping
  `quality_score`, `summary` and `findings`. Two things broke that JSON: the
  response sanitizer's secret mask removing a string's closing quote, and
  output-token caps cutting the reply short. The parser now repairs both
  kinds of damage and keeps the recovered report.
- **Gating changes.** All of these follow the reviewer's actual report:
  - An `<<<ARTIFACT review_report>>>` block that is not valid JSON now
    supplies the status it states. Before, it always gated as
    `NEEDS_FIXES`.
  - A report returned without the `review_report` wrapper (a top-level
    `overall_status`) now gates on its own status. Before, it was replaced by
    the `NEEDS_FIXES` default.
  - When a damaged reply's report is recovered, the gate uses that report's
    own `overall_status`. Before, it used the first `overall_status` anywhere
    in the text, which could be a preliminary one stated earlier.
  - A full report outranks a preliminary status-only block in the same reply.
- **Both engines pick the same JSON block.** Each now reads ```json blocks
  surrounded by prose; the native engine previously parsed them only when it
  could salvage the declared keys one by one. When a reply holds several
  objects, both take the one carrying the step's declared outputs, so an
  explanatory block before the result is skipped.

### fullstack_generation ships and re-reviews its rework

- **Reworked code now ships.** `developer_rework` declares `backend_code`,
  `frontend_code`, `migrations` and `integration_tests`. A new deterministic
  `apply_rework` step (`tier0_overlay`, on both engines) lays the reworked
  files over the generated ones by path, and keeps the files the rework left
  out. `assemble_feature`, `feature_package` and `all_code` now carry the
  merged code. Before this change they always carried the pre-rework code.
  A reworked artifact that fails the `code_artifact` contract is ignored
  rather than partially applied.
- **`review_report` is now the latest review.** When the overlay applied any
  reworked code, `re_review_code` reviews the merged code once, and the
  workflow's `review_report` output is that re-review. Otherwise it is still
  the first review.
- **Rework no longer runs on APPROVED reviews under the LangGraph adapter.**
  `when:` conditions now resolve `${coalesce(...)}` the same way step inputs
  and the native engine do. Before, the gate always resolved to `None`, so it
  was true for every review.
- **Native engine: a failed rework now skips assembly.** If `developer_rework`
  fails, its dependents cascade-skip, so `feature_package` (optional) is
  absent. The run already reported failure in that case.

### Retired NVIDIA tier-1 model

- **Tier 1's NVIDIA rung is now `nvidia:nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`.**
  NIM retired `meta/llama-3.1-8b-instruct` on 2026-08-26 and answers HTTP 410
  Gone for it. The replacement was chat-verified on 2026-10-11 under both the
  `nvidia:` prefix and the `openai:` alias, and stays curated `paid` like the
  entry it replaces, so `AGENTIC_MAX_COST_LANE=free` routing does not change.
- **HTTP 410 is a permanent "model retired" error.** `classify_error` returns
  the new `ErrorCode.MODEL_RETIRED` (`model_retired`, not retryable) for a 410
  status or end-of-life wording instead of falling through to `transient`, so
  the `/api/chat` error frame and log name the real cause and retry loops stop.
  `SmartModelRouter` evicts a model on a 410 status the same way it does on
  401/403/404.

### Mistral La Plateforme provider

- **New `mistral:` prefix, probe and builder.** Ids are `mistral:<id>` exactly as
  `GET https://api.mistral.ai/v1/models` lists them, gated on `MISTRAL_API_KEY`
  (`PROVIDER_ENV_KEYS`, `.env.example`; optional `MISTRAL_BASE_URL`). The
  LangChain builder uses the first-party `langchain-mistralai` (`ChatMistralAI`,
  now in the `langchain` extra), not `ChatOpenAI`: Mistral's API is only partly
  OpenAI-compatible. Discovery is a keyed header-auth listing that keeps exactly
  the models advertising `capabilities.completion_chat`, so embeddings, OCR,
  moderation and transcription models drop out while Labs models
  (`labs-leanstral-…`, the same listing and endpoint) and `-latest` aliases stay.
- **Price label.** Mistral's listing publishes no prices and its free tier belongs
  to the account, so mistral models are `unknown` ("free tier not confirmed").
  Setting `MISTRAL_FREE_TIER=1` declares a free account and labels them `free`
  ("free tier declared for mistral"); a non-Mistral `MISTRAL_BASE_URL` voids it.
- **Capabilities.** The listing's `function_calling`, `vision`, `reasoning` and
  `audio` flags ride along as `tools`, `vision`, `reasoning` and `audio` tags
  (`CloudModelInfo.capabilities`), which `enumerate_known_models` copies onto the
  probe row as display-only `capabilities`. Pack validation uses pack overrides,
  tier settings and registry capabilities; provider-reported tags are marked in
  the builder and do not satisfy tier requirements until configured there.
- **LangChain engine only**, like DigitalOcean: no native `MultiBackend` backend,
  no `model_registry.yaml` entry and no tier-chain membership. On the native
  engine, `mistral:` and `digitalocean:` ids now raise "served only by the
  LangChain engine" instead of falling through to the bare-name OpenAI default,
  which on a machine whose `OPENAI_BASE_URL` is another vendor's API would have
  sent them to that vendor.
- **Price label.** A registry entry explicitly curated `cost_lane: paid` now reads
  `paid` ("curated as paid") instead of inheriting a provider-wide free
  declaration (NVIDIA's, the `OPENAI_BASE_URL`-to-NVIDIA alias's when no price
  speaks, or the `MISTRAL_FREE_TIER` opt-in). Live and curated prices still decide
  first.

### UI design guardrails

- The design rules from the accessibility pass are now enforced in CI rather
  than by periodic audits. `designDrift.test.ts` fails on text below 11px,
  colour literals in TS/TSX, `transition-all` and layout-property transitions;
  `tokens.contrast.test.ts` checks WCAG AA for every ink/surface pair in both
  themes. Each rule carries its own mutation check.
- `PRODUCT.md`, `DESIGN.md` and `.impeccable/design.json` are tracked at the repo
  root, and `.claude/rules/ui-design.md` loads the rules automatically for any
  change under `agentic-workflows-v2/ui/`.
- `just ui-check` runs UI coverage, tests and the build in one step, plus the
  Impeccable detector when `IMPECCABLE_DETECT` is set.

### UI accessibility and design-system pass

- Text contrast: muted and faint ink now pass WCAG AA (4.5:1) on every
  surface in both themes; light faint was 2.95:1 and muted 4.41:1. Inputs,
  selects and graph nodes get a 3:1 `--el-control-border`. The verified ratio
  table lives in `ui/src/styles/tokens.css`.
- Type floor: no essential text below 11px. The ~420 `text-[9–11px]` sites
  now use the new `text-micro` (11px) or `text-xs` (12px) sizes.
- Focus: every control shows a solid 2px `#9e321c` focus ring. This replaces
  the 50%-tint rings and the `outline-none` sites that had no visible
  replacement.
- Navigation: `/live` now redirects to `/live/latest` instead of 404ing. The
  duplicate "providers & tiers" entry is gone, leaving seven destinations;
  `/settings` stays as a deep-link alias. On mobile, a labeled "More" sheet
  reaches every page. The palette hint shows ⌘K on Apple platforms and Ctrl K
  elsewhere.
- API down: one shell-level banner with the `just dev` remedy, instead of
  page banners stacking. Errors read as summary, server detail and remedy
  rather than "API 502:". Run, save, send and compare actions are disabled
  with a visible reason. Metrics with no data show "—" instead of 0.0%.
- One status marker (icon plus sentence-case word) replaces the
  `[ ok ]`/`[fail]` labels. A ruled scoreline replaces the KPI cards. The CLI
  strip shows a real `agentic` command, or none, instead of invented ones.
  Presentational Evaluations pills with no backend behind them are removed.
- Motion and tokens:
  - Reduced motion now stops loops and transform motion but keeps short
    color feedback.
  - Nothing animates width or padding, and nothing uses `transition-all`.
  - Legacy `b-*` classes and graph colour literals are gone in favour of
    `el-*` / `--el-graph-*` tokens.
  - `dark:` follows the app's theme toggle.
  - A theme-key collision that made every `border-b` draw a full box is
    fixed.
- UI tests: 446 → 664. Statement coverage 71.5% → 79.3%; branch coverage
  65.6% → 75.8%.
- Docs: the Evidence Ledger spec is updated; the matching Impeccable context
  is tracked at the repo root (see `docs/ui/impeccable-context-changes.md`).

### plan_tribunal workflow

- New bundled workflow `plan_tribunal`: five persona judges research proposed
  plans and alternatives, vote on a first candidate, rule on it, and a
  synthesis step writes a ranked report with dissent. Per-role models come from
  `TRIBUNAL_MODEL_<ROLE>` variables. It needs the default langchain adapter:
  the native adapter ignores `model_override` and lacks `search_files` and
  `web_search`.
- A step `model_override` of the form `env:VAR|` (an empty inline fallback) is
  now an optional override: when the variable is unset the step uses normal
  tier routing instead of raising. `env:VAR` and `env:VAR|fallback` are
  unchanged.
- Tests only: an exhaustive replay of every plan of up to 3 steps (4 steps
  nightly) against the Lean model, and a differential test that pins the
  orchestrator's scheduler to `DAGExecutor` (#361, #362).

### study telemetry and SWE-AB ledger

- `SmartRouterProvider` takes an optional `attempt_callback` that receives a
  `ProviderAttempt` (model, latency, ok, exception class name, streaming) for
  every real backend call, including each fallback hop and retry. Candidates
  the bulkhead sheds make no call and produce no record. A call cut short by
  cancellation, or a stream closed early, is still reported (`ok=False`) but
  not charged to the circuit breaker. Observer exceptions are logged and
  swallowed. The EK step-delegation entry points
  (`complete_turn_via_ek`, `structured_via_ek`, `run_tool_loop_via_ek`)
  forward it, plus an EK `trace` callback. Both default to `None` and no
  runtime caller attaches one yet.
- The EK plain-completion turn calls `checked_complete` and
  `_note_truncation` directly instead of `_TrackedProvider`, which cannot
  forward `trace` (ExecutionKit 0.4.0 included). ARP's private-symbol
  dependency moves from `_TrackedProvider` to `_note_truncation`, and the
  consumer contract test binds the new call shapes.
- SWE-AB ledger queries read only active trials. Since a trial can be
  superseded (#297), a bare `FROM trial` counted a corrected cell twice.
- `evals/swe_ab/run_ab.py` enforces ADR-059's cost-lane ceiling
  (`--max-cost-lane`, default `free`), and prints one progress line per
  finished sample. A model above the ceiling, or one the registry has not
  curated, is refused once through `bridge.py --preflight` before any
  worktree is prepared or sample runs; the run exits 6 instead of reporting
  every sample as an execution error.

### DAG executor fails closed (ADR-060)

- `DAGExecutor` records a step that finishes with a non-terminal status
  (PENDING, RUNNING or RETRYING) as FAILED, with `error_type`
  `NonTerminalStatus` and the original status in
  `metadata["nonterminal_status"]`; its dependents are skipped and the run
  fails. Previously such a step unlocked its dependents and the run could
  report SUCCESS. The execution context marks the step failed and drops any
  completion recorded for it. Only injected step executors can return these
  statuses; the built-in `StepExecutor` always finishes terminal.
- A step whose task raises now ends like any other failed step: a FAILED
  lifecycle, a `step_end` event, `error_type` set to the exception class, and
  the step marked failed in the execution context. Previously its lifecycle
  stayed RUNNING and observers never saw it finish. Each completion is now
  fully recorded (lifecycle, result, dependents skipped or unlocked) before
  its callbacks are awaited, so a workflow timeout during `step_end` no longer
  leaves a finished step RUNNING.
- Cancellation has a defined contract. A step task that ends cancelled (its
  own code cancelled it or raised `CancelledError`) is a failed step with
  `error_type` `CancelledError`: `execute()` returns a `WorkflowResult` and
  skips its dependents, where it used to raise `CancelledError` and lose the
  result. Cancelling `execute()` itself still raises `CancelledError`, but
  first cancels and awaits every in-flight step task, which used to keep
  running unobserved.
- An exception raised by the `on_update` observer no longer changes the run.
  It is logged with its traceback and counted in the new
  `WorkflowResult.metadata["observer_errors"]`; cancellation still
  propagates, even when the observer masks it with another exception. Previously it escaped `execute()` mid-run and orphaned running
  steps, failed a step whose work never ran (on `step_start`), or discarded
  the finished result (on `workflow_end`). With checkpointing enabled,
  `NativeEngine` still writes a successful step's checkpoint when the caller's
  callback raises on its `step_end`.
- The Lean model in `proofs/` now proves the rest of ADR-060's guarantees for
  every legal completion order. A step starts only after its dependencies
  ended with SUCCESS or a condition skip, and no step starts twice, for any
  plan. For a validated plan with `max_concurrency >= 1` the deadlock branch is
  unreachable and every run finishes. Such a run reports exactly the recursive
  spec's per-step results and overall status, which the replay previously only
  sampled. The replay also checks that each recorded completion order meets
  the theorems' legality hypothesis. No runtime code changed.

### ExecutionKit 0.4 and EvalKit 0.4.1

- The `ek` extra now pins `executionkit>=0.4.0,<0.5.0` and the `eval` extra
  `agentic-evalkit>=0.4.1,<0.5.0`; both were `>=0.3.0,<0.4.0`. `uv.lock` and
  `ci-constraints.txt` resolve ExecutionKit 0.4.0 and EvalKit 0.4.1, so the
  `ek-delegation-tests` and `evalkit-bridge-tests` jobs now exercise those
  releases.
- EvalKit 0.4.1 redacts run manifests and resolved dataset metadata the way it
  already redacted results. Under 0.3.0 an installed EvalKit could write
  unredacted policy and dataset metadata into reports. The new floor means the
  `eval` extra can no longer resolve to a version without the fix.
- ExecutionKit 0.4.0 counts `RetryConfig.max_retries` as retries after the
  first call. The EK completion path (`AGENTIC_EK_PROVIDER`) passes
  `retry=None` and so uses EK's default, which now makes up to four attempts
  per call on a retryable error instead of three.

### LangGraph response redaction

- The LangGraph engine now masks secrets in each step's final model response
  before parsing its outputs. Previously only the native engine did, inside
  the shared LLM client. LangGraph agents never call that client, so a secret
  a model echoed on the default path for named YAML workflows reached step
  outputs, context, traces and run results unmasked. The same
  `ResponseSanitizer` runs under the same switches as the native path
  (`AGENTIC_SANITIZE_AGENT_LOOP`, skipped under `AGENTIC_NO_LLM`). Intermediate
  turns inside a LangGraph agent are still not scanned; `docs/configuration.md`
  states what each engine covers.
- `ResponseSanitizer`, `SecretDetector` and `UnicodeSanitizer` gain synchronous
  forms (`sanitize_response_sync`, `scan_and_mask_sync`, `sanitize_sync`). The
  async methods now delegate to them, so the two paths share one
  implementation. The LangGraph step nodes are synchronous, which is why this
  path needs them.

### workflow adapter contract completion

- CLI execution and native server execution share adapter-owned loading,
  input validation and output resolution. Explicit YAML paths select the
  requested file for either adapter.
- LangChain executes supplied `WorkflowConfig` contents without reloading
  their names or reusing a graph cached for different contents. Progress
  callbacks observe execution and propagate observer failures without replay.
- Runner, server and run-log step evidence share status, token, model and
  timestamp conversion. Missing status fails closed; failed or incomplete
  steps cannot produce an overall successful result.

### step-scoring evidence and EvalKit cutover

- Removed the automatic 0.7 score for nonempty step output. Unmeasured quality
  now reports `unavailable` with null score/pass fields; output presence remains
  a diagnostic. Averages exclude unavailable observations.
- Runtime step scoring uses the optional EvalKit bridge and bundled runtime
  rubrics without the legacy evaluation package. Trusted deterministic graders
  may supply criterion evidence; ordinary agent output cannot grant a pass.
- Consumers of `metadata.step_scores` must handle nullable `weighted_score`,
  `passed`, and `avg_score`, and inspect `status`/`reason`. Missing EvalKit now
  produces explicit unavailable observations instead of omitting the listener.


All notable changes to this project are documented here.

---

### ARP public-truth and ADR governance drift controls (2026-09-03)

- Removed current-facing references to the retrieval package and command surface deleted by ADR-057, and pointed migration guidance at the standalone groundkit repository.
- Marked ADR-042 Accepted while retaining the implementation tracker's honest partial-slice status; removed accepted ADR-054 and ADR-057 from the parked-number note.
- Expanded the documentation drift gates to reject retired runtime surfaces, ADR body/index status disagreements, and accepted ADR numbers still described as parked or in flight.
### Native YAML adapters now honor the declared input/output contract (2026-09-03)

- **CLI and server native execution now validate workflow inputs and seed them under `inputs`.** Shipped `${inputs.*}` expressions no longer resolve to `None`, input-controlled branches agree with the LangGraph adapter, and missing required inputs fail before execution.
- **Native results now expose declared workflow outputs.** The deterministic smoke workflows return `processed_text` and `step_count` instead of the executor's internal context, and server results retain the requested run identity.
- **Adapter parity is behavior-tested across every shipped YAML.** The suite checks status/topology, input-driven decisions, and declared outputs under `AGENTIC_NO_LLM=1`; native tier-0 echo/count handlers no longer fall through to an LLM placeholder, and LangGraph now executes the shipped deterministic consensus handler instead of treating it as an unknown no-op.

### SWE-bench A/B campaign evidence lands on main; `swe-ab` extra (2026-09-02)

- **`evals/swe_ab/reports/` is now tracked** (42 reports, ~9 MB): the per-sample verdicts are the evidence the campaign exists to produce, and they previously lived only on whichever machine last ran a wave. `artifacts/`, `sandbox/` and the case trees stay ignored. `docs/EVIDENCE.md` §1.6 is regenerated from the corpus and carries the trust caveats per slice; nothing is deleted (WAVE-RUNBOOK rule 3).
- **New `swe-ab` extra carries `pandas`**, which only `evals/swe_ab/tools/build_swebench_cases.py` imports (to read the SWE-bench Verified parquet). It was briefly a core runtime dependency on the campaign branch; it is not one on `main`. The kit's runbook commands pass `--extra swe-ab` because a plain exact `uv sync` drops extras it was not asked for (EVIDENCE.md §2.12).
- Campaign harness fixes since the PR #282 squash: WAVE_MIX rebalanced onto the buckets with remaining pool depth, a failed Ollama call can no longer silently fall through to the operator's paid Claude subscription, and a provider under test keeps its own credential while every other paid credential is blanked (`NVIDIA_API_KEY`, `OPENROUTER_API_KEY`, `DIGITALOCEAN_TOKEN`).

### DigitalOcean Serverless Inference joins as a LangChain-path provider (2026-09-01)

- **New `digitalocean:` prefix and `build_digitalocean_model`.** A `ChatOpenAI` base-URL swap to `https://inference.do-ai.run/v1`, the same shape as the OpenRouter builder: DigitalOcean fronts DeepSeek, GLM, Kimi, Qwen and Nemotron behind one OpenAI-compatible surface. Ids are the bare catalog id (`digitalocean:deepseek-v4-flash-0731`), gated on `DIGITALOCEAN_TOKEN` (`PROVIDER_ENV_KEYS`, `.env.example`). Verified end-to-end against `deepseek-v4-flash-0731`.
- **LangChain engine only.** No native `MultiBackend` backend, no discovery probe and no `model_registry.yaml` entry — invoke it by explicit id, as with OpenRouter before ADR-050 formalized it.

### NVIDIA NIM reasoning models no longer return empty content (2026-08-29)

- **`build_nvidia_model` now disables NIM's internal reasoning phase.** Several NIM-hosted models (`deepseek-ai/deepseek-v4-flash-0731`, the `nvidia/nemotron-3` family, `nvidia/nemotron-3.5-lightning-30b-a3b`, `moonshotai/kimi-k3`) spend their output token budget on chain-of-thought before emitting an answer, so a call with a modest `max_tokens` returned `content=''` — indistinguishable from "the model failed". Requests now carry `extra_body={"chat_template_kwargs": {"thinking": False}}`. Applied unconditionally: probed model by model against the cloud endpoint, no model returned a 4xx for the field and none answered differently *because of* it — it was silently ignored by `meta/muse-glimmer-30b` and `openai/gpt-oss-{20b,120b}` (which gate reasoning on `reasoning_effort` instead) and by the non-reasoning `nvidia/ising-calibration-1.5-31b`, whose output was byte-identical either way.
- **New `NVIDIA_DISABLE_THINKING` escape hatch** (`0`/`false`/`no`/`off`), for a self-hosted NIM whose chat template rejects the field. Unset means the field is sent.
- **Empty content now degrades to the model's reasoning rather than to `""`.** `ChatOpenAI` documents that non-standard provider fields such as `reasoning_content` are not extracted or preserved, so there was previously nothing to fall back to; `build_nvidia_model` now returns the provider-specific subclass that warning points at, which preserves the field in `additional_kwargs`. `extract_agent_response_text` falls back to it — and to Ollama's `thinking` — when content is blank, logging a `WARNING`, mirroring `OllamaBackend`'s existing `response.thinking` fallback. This matters for the default registry, which already routes tier chains and `judge_default` at `nvidia:deepseek-ai/deepseek-v4-{flash,pro}`.
- **Not fixed here:** the native (non-LangChain) lane has the same defect — `NvidiaBackend` inherits `OpenAIBackend.complete_chat`, which reads `message["content"]` with no thinking-disable and no fallback.

### Curated cost-lane ceiling and five new discovery paths — ADR-059 (2026-08-28)

- **New `AGENTIC_MAX_COST_LANE` operator control (`local`/`free`/`paid`, default `paid` — unset, no behavior change).** Every registry entry now carries a curated `cost_lane`; an uncurated model fails closed to `paid`. The ceiling filters the *full* candidate list in both engines — `langchain.models.get_model_candidates_for_tier`, the native `ModelRouter`/`SmartModelRouter`, and explicit-model call sites (`fallback_selector.run_with_fallback`, `EKProvider.complete`) that previously bypassed tier-based selection (and with it, any ceiling) entirely. A pinned `model_override`/explicit `model=` cannot bypass the ceiling either. If filtering would empty an otherwise non-empty candidate set, the call raises `CostLaneCeilingExceededError` naming the ceiling rather than silently returning nothing or falling through unfiltered. Ollama's `cost_lane` is dynamic, not merely curated: it downgrades from `local` when `OLLAMA_API_KEY` is set and the model isn't pulled locally (matching `build_ollama_model`'s ADR-051 reroute to the account-bound cloud endpoint), or when the configured `OLLAMA_BASE_URL` itself isn't loopback — an operator can point any locally-branded provider at a remote host, and the lane now reflects that.
- **A failover step that crosses into a strictly more expensive cost lane is now visible.** Logged at `WARNING` and recorded as a `lane_crossings` run event in the step's metadata (success and failure paths, including the contract-validation failure route), even when the default ceiling permits the crossing.
- **Three previously-unprobed local serving paths are now discovered:** Lemonade (Ryzen AI hybrid NPU), Docker Model Runner, and Foundry Local (`foundry-local:` prefix — distinct from Azure AI Foundry's `azure-foundry:`). A new `models.discovery_snapshot.discover_all_models()` facade returns one uniform record — id, provider, endpoint, cost lane, reachability — across all seven serving paths (the four above plus cloud, Ollama, LM Studio/ONNX), replacing five differently-shaped functions callers previously had to reconcile by hand. Every locally-branded provider's reported endpoint and lane account for a non-default, non-loopback configured host, not just Ollama's.
- NVIDIA NIM's curated free-endpoint models are now declared directly in `model_registry.yaml` (`tiers: []` — deliberately never promoted into a tier chain, per ADR-040).

### RAG package removed — superseded by groundkit (2026-08-10)

- **`agentic_v2.rag` is removed outright.** The 17-module package (`agentic_v2/rag/`), the `agentic rag` CLI group (`cli/rag_commands.py` plus the RAG helpers in `cli/helpers.py`), 14 dedicated test files plus the RAG sections of `tests/test_protocol_conformance.py`, the `[rag]` optional extra (`lancedb>=0.15,<1`, `litellm>=1.84,<2`), `docs/rag/`, `examples/02_rag_pipeline.py`, and the non-blocking `rag-extra-tests` CI job are all gone. See [ADR-057](docs/adr/ADR-057-remove-rag-package.md).
- **Superseded, not deprecated in place: the standalone groundkit repo replaces it.** groundkit's `ADR-0001-promote-vs-rewrite` (Accepted 2026-08-10) ran a 9-agent inventory over this package, confirmed every claimed production gap (no cross-process persistence, no directory-scale ingestion, unimplemented metadata filtering, Protocol-naming mismatches, and more), and recorded the owner decision explicitly: no cherry-pick of fixes back into ARP.
- **No deprecation shim.** A repo-wide import scan found zero non-test consumers of `agentic_v2.rag` outside its own CLI wiring, so there was no call site to protect with a warning period — this is a clean removal, not a phased migration.
- **Migration:** projects that need RAG functionality should target groundkit once it ships v0.1.0; there is no ARP-side replacement or compatibility layer in the interim, and `pip install agentic-workflows-v2[rag]` no longer resolves.

### agentic-evalkit pin moved to the published 0.3.x series (2026-08-09)

- **The `eval` extra now pins `agentic-evalkit>=0.3.0,<0.4.0`**, was `>=0.1.1,<0.2.0` — two minor series behind the published release. The constraints export no longer excludes the package (`--no-emit-package agentic-evalkit` dropped from `ci.yml` and both `justfile` targets), so the extra is actually constrained in CI rather than silently unpinned.
- **CI now installs and exercises the extra.** A new `evalkit-bridge-tests` job installs the `eval` extra plus `agentic-v2-eval`, asserts `agentic_evalkit` really imports (so a resolution failure cannot pass as a silent skip), and runs the bridge and boundary suites. Both previously `importorskip`ed in every job, so the ARP-to-EvalKit adapter had never actually run in CI.
- The boundary test's version assertion is now **derived from the pin in `pyproject.toml`** instead of a hardcoded `0.1.` prefix. The hardcoded literal is what silently rotted when the pin moved, and nothing caught it because no job installed the extra.

### Typed step artifact contracts — ADR-052 (2026-07-14)

- **Typed step artifact contracts (ADR-052).** A live `fullstack_generation` run reported 8/8 steps successful while every downstream consumer received an `api_code` placeholder ("see backend_code for implementation") instead of the real `backend_code` file map — `coalesce()` picks the first non-null value, and key presence was the only success criterion. New opt-in per-step `input_contracts`/`output_contracts` (first kind: `code_artifact`) validate artifact content through one shared validator in both execution engines: canonical-first alias promotion, placeholder/refusal-prose rejection, unsafe-path rejection, structured diagnostics. `fullstack_generation` adopts the contract for `backend_code`/`backend_tests` (`api_code`/`api_tests` remain parse-only migration aliases), and a placeholder-only `AGENTIC_NO_LLM=1` run now reports `failed` instead of a hollow success. String payloads are parsed with the canonical FILE/ENDFILE grammar from `engine/llm_output_parsing.py` — contract validation defines no grammar of its own.

### Workflow runs with empty required inputs rejected at submit (2026-07-14)

- **Empty required inputs now fail at submit with 422.** `POST /api/run` accepted runs whose required inputs were blank and let them die asynchronously — the console navigated to a live view that instantly showed "Input validation failed" with 0/8 steps. The runner's input validation is now a shared `validate_workflow_inputs` helper called at submit (after dataset-backed evaluation inputs resolve), returning 422 with the violation list; the run form blocks the same cases client-side, and dataset-backed evaluation runs skip the client check because their inputs resolve server-side.
### Release engineering for v0.4.0-rc.1 (2026-07-14)

- Added an explicit platform-bundle manifest that maps the GitHub prerelease tag
  to the independently versioned `agentic-tools`, `agentic-workflows-v2`, and
  `agentic-v2-eval` distributions.
- Added isolated wheel installation, import, CLI, metadata, and tag checks to the
  release pipeline and exposed the same artifact gate as `just release-check`.
- Repaired the release image contract: the backend uses its `production` stage
  with the default LangChain runtime extra, and the dashboard now has a non-root
  nginx production stage with SPA fallback and a health endpoint.
- Made the generated load report deterministic by deriving its displayed time
  from committed evidence instead of the CI runner clock.
- Refreshed vulnerable Python dependency locks and raised direct runtime floors
  to the first fixed releases reported by the release dependency audit.

### Evidence Ledger UI, Model Router, and multimodal playground — ADR-054 (2026-07-14)

- Replaced the production shell and semantic token system with the light-first
  Evidence Ledger design: warm-paper surfaces, editorial display typography,
  hairline structure, restrained orange focus/action treatment, responsive
  desktop/mobile navigation, owned shadcn/Radix primitives, and route-level
  code splitting. `/settings` now redirects into the consolidated Model Router
  and the mock-only `/prototypes` route is no longer shipped.
- Added provider editing, safe enable/disable and classified saved-provider
  probes; tier routing dry-run; and immutable named model packs with versioning,
  validation, activation, duplication, workflow binding, dependency-aware
  archive, and JSON import/export. Workflow launches can select an exact pack;
  context-local resolution prevents concurrent-run leakage and completed runs
  retain the source, immutable pack snapshot, requested override, and resolved
  model/provider per step.
- Promoted the existing SSE chat endpoint into a first-class Playground and
  added multimodal input/output. Messages accept bounded PNG/JPEG/WebP/GIF data
  URLs, image previews/removal, attachment-only turns, abortable streaming, and
  typed safe raster output events. Remote/SVG inputs and unsafe provider media
  blocks are rejected without exposing credentials.
- Added Pydantic/JSON/TypeScript drift coverage for multimodal chat contracts,
  backend lifecycle and precedence tests, UI lifecycle/payload/provenance tests,
  and updated the UI architecture, page, component, API, migration, and ADR
  documentation.
- Made workflow editing discoverable from the workflow catalog with a separate,
  feature-gated edit action on every definition while preserving the existing
  run-configuration/detail action.
- Updated live model discovery to LM Studio's native `/api/v1/models` contract
  with optional `LM_API_TOKEN`, retained legacy fallbacks, and replaced the
  capped OpenRouter allowlist with its complete text-output chat catalog via
  `output_modalities=all`. Ollama discovery remains on the official `/api/tags`.
- Added per-model LM Studio loading through native `POST /api/v1/models/load`.
  Downloaded but unloaded chat models now expose a bounded `load` action with
  progress, classified errors, idempotent already-loaded handling, and an
  automatic provider rescan when loading completes.
- Added overloaded HTTP chat requests: clients can provide either an exact
  `model` or a capability `tier` (1–5). Tier requests reuse the configured
  model-router candidate chain and emit the selected model as a typed `route`
  SSE event before completion output.
- Added a responsive all-provider status-card grid above the searchable model
  catalog. Providers with no detected models remain visible and use an explicit
  amber state instead of disappearing or implying liveness.

### No-LLM badge now server-reported (2026-07-09)

- **No-LLM badge now server-reported.** The dashboard's no-LLM indicator (`Sidebar`, `ConsoleHeader`, `ConsoleStatus`) read `isNoLlmModeEnabled()`, a client build-time flag baked in at `vite build` — it could silently disagree with how the server was started. `GET /api/health` now returns an additive `no_llm_mode` field read live from `AGENTIC_NO_LLM` each request (not the cached `Settings` singleton); all three surfaces derive the badge from it via the shared `["backend-health"]` query. The orphaned build-time flag (`isNoLlmModeEnabled()`, the `__AGENTIC_NO_LLM_MODE__` Vite/Vitest define, `VITE_AGENTIC_NO_LLM` plumbing) was removed as dead code.

### Process-wide token budget wired up — ADR-048 (2026-07-09)

- **Process-wide token budget wired up (ADR-048).** `LLMClientWrapper.set_budget()` and the `TokenBudget` enforcement it arms had zero production callers — `models.get_client()` never armed a budget, so the cap was dead code. New `AGENTIC_TOKEN_BUDGET` (env var, default unlimited) arms a cumulative `ProcessWideTokenBudget` on the shared client singleton via `_maybe_set_token_budget()`. It always accumulates spend (the post-dispatch accounting paths charge tokens already spent and ignore `consume()`'s return, so a plain reservation `TokenBudget` would drop an overrun unrecorded and let the cap be bypassed) — making it a real circuit breaker. Cumulative across the process (singleton, not per-run — see ADR-048), fails safe to disabled on a bad value (a blank env var is silently unset), skipped under `AGENTIC_NO_LLM`. Enforcement + accumulation tests included.

### Docs homepage stats derived from source (2026-07-09)

- **Docs homepage stats now derived, not hand-typed.** `docs/index.md`'s "By the numbers" strip (backend test count, ADR count, production workflow count) carried hand-maintained literals that had drifted (ADR count hard-typed 38 vs an actual 44). New `scripts/generate_doc_stats.py` recomputes each from source (AST-counted test functions, `docs/adr/ADR-*.md` filename parsing, non-`test_*` workflow YAML defs); `just docs` runs it in `--check` mode and a new `doc-stats-drift` CI job enforces it on push and PR. `docs/project-overview.md`'s ADR cell now defers to the ADR index without a numeral.

### Model registry drift detection (2026-06-25)

- Added probe-time drift detection (`detect_registry_drift`, ADR-040). On every provider probe (server startup and `/api/models/probe`) the curated registry is diffed against the live `discover_cloud_models()` listings; any pinned id a keyed provider no longer lists is **quarantined** (dropped from routing by both engines) and logged at WARNING — automatically catching the next retired model instead of discovering it as a runtime 404. A provider that returns no listing is treated as unknown (no false-positive mass-quarantine); newly discovered ids are never auto-promoted into a chain. No-op under `AGENTIC_NO_LLM`; `AGENTIC_REGISTRY_STRICT=1` raises instead of warning so a CI/probe job fails loudly. The `DriftReport` is surfaced as an additive `drift` key in the probe response.

### Curated model registry (2026-06-25)

- Added a single source-of-truth model registry (`config/defaults/model_registry.yaml` + `models/model_registry.py`). Tier fallback chains, the special-purpose model ids (judge default, NotebookLM fallback, ultimate fallback), and a per-token price table now live in one place that feeds both the native router (`DEFAULT_CHAINS`) and the LangChain engine (`_TIER_FALLBACK_CHAINS` / `_TIER_DEFAULTS`), plus the judge and NotebookLM call sites. Eliminates the triple-maintained model-id lists behind the retired-`gemini-2.0` 404 incident; a dangling id reference now fails loudly at load time.
- Reconciled the previously divergent native-router and LangChain tier chains into one canonical chain per tier (cloud-capability-first with a local Ollama tail; tiers 4–5 escalate to `gemini-2.5-pro` / `claude-opus-4-6`). See ADR-040.

### CI Test Fixes (2026-05-27)

- `test_path_safety_fallback_branch_without_is_relative_to`: replaced hardcoded Windows-style paths with `os.sep`-based paths so the fallback branch passes on Linux CI and Windows.
- `test_score_step_handles_eval_unavailable_and_missing_default`: added mid-test `pytest.skip` for the `load_rubric` monkeypatch section; `load_rubric` is only in the module namespace when `agentic_v2_eval` is installed.
- `test_score_step_falls_back_to_default_rubric`: added `@pytest.mark.skipif(not hasattr(step_scoring, "load_rubric"), ...)` for the same reason.

### Test Fixes (2026-05-26)

- Fixed `_agenerate` NameError in `agentic_v2/integrations/langchain.py` by adding router lookup for the model name (resolves 3 test failures).
- Regenerated stale golden file `tests/golden/code_review_output.json` after `agent_resolver.py` placeholder-key change.
- Marked 2 environment-sensitive `tools.llm` provider tests as skipped pending isolated venv execution.

### Epic 7: First-Run Experience (2026-05-21)

- **E7-1 — Onboarding docs + setup hardening** — `docs/ONBOARDING.md`, `README.md`, `agentic-workflows-v2/README.md`, and `scripts/setup-dev.ps1` updated to surface `agentic run test_deterministic` as the recommended zero-credential first step. All `--input` inline-JSON examples converted to the file-based form (`--input input.json`). `just` installation instructions added for contributors who prefer the task runner. Onboarding QA confirmed < 10 minutes on a fresh Windows clone.
- **E7-2 — `GettingStartedCard` dashboard component** — New React component rendered on `DashboardPage.tsx` for users who have no prior runs recorded. Cards are dismissible (close button) and the dismissed state is persisted in `localStorage` so the card does not reappear on reload. Component lives at `ui/src/components/GettingStartedCard.tsx`.
- **E7-3 — `NoProviderConfiguredError` + actionable CLI and server guidance** — `agentic_v2/core/errors.py` gains `NoProviderConfiguredError`. The CLI now catches this error and renders a Rich panel listing the required environment variables and pointing at `docs/ONBOARDING.md` instead of surfacing a traceback. The server returns HTTP 503 with a structured JSON body (`{"error": "no_provider_configured", "guidance": "…"}`) so API consumers can detect and display the condition. 7 new tests cover the CLI panel, the HTTP response shape, and the error class itself.
- **E7-4 — Devcontainer PR gate** — `.github/workflows/devcontainer-validate.yml` added. The workflow triggers on pull requests that touch `.devcontainer/**`, `Dockerfile*`, or `pyproject.toml`. It builds the devcontainer image and runs the `agentic run test_deterministic` smoke test inside the container, blocking merge if either step fails.
- **E7-5 — Onboarding QA audit** — Full timed walkthrough of `docs/ONBOARDING.md` Quick Start on a clean Windows clone confirmed end-to-end completion in under 10 minutes. All commands verified copy-pasteable (no shell expansion required, no inline JSON fragments).

### Epic 8: Production Readiness Pack
- **E8-1: OIDC Authentication** - Replaced opt-in API keys with mandatory OpenID Connect (OIDC) JWT validation. Closes the previous failed-open authentication gap. Added `OIDCAuthMiddleware` to `agentic_v2/server/auth_oidc.py`.
- **E8-2: Tenant Isolation** - Introduced hard tenant boundaries for runs and datasets, ensuring cross-tenant data leakage is structurally prevented. Added `agentic_v2/core/tenant.py` and scoped endpoints.
- **E8-3: Append-Only Audit Logging** - Deployed a durable, append-only audit ledger for all workflow executions, tool invocations, and system configuration changes (`agentic_v2/server/audit_log.py`).
- **E8-4: Supply-Chain Provenance** - Introduced hash manifest verification for local model weights via `agentic_v2/models/weight_integrity.py`.
- **E8-5: Security Gap Report** - Consolidated security posture and gap analysis created in `docs/audit/epic-8-security-posture.md` and updated existing threat models.

### Production Hardening (Sprint 1 — Quick Wins & Throttling, 2026-05-14)

- **S1-1 — Wire-format coverage extended to 4 additional HTTP shapes** — `DAGResponse`, `WorkflowInputSchemaResponse`, `WorkflowEditorStep`, and `RunsSummaryResponse` are now covered by the automated drift gate. Schema snapshots added under `tests/schemas/*.schema.json`; corresponding TypeScript interfaces emitted to `ui/src/api/*.generated.ts` by `scripts/generate_ts_types.py`. The `wire-format-drift` CI job in `.github/workflows/ci.yml` now regenerates and fails the PR on any mismatch across all six covered shapes. 30 new tests cover the schema round-trip.
- **S1-2 — API rate limiting + per-IP 401 throttle** — Global `slowapi` limiter applied at the FastAPI app level; default `60/minute` per IP (`AGENTIC_RATE_LIMIT_DEFAULT`; set `AGENTIC_RATE_LIMIT_DISABLED=1` to bypass in dev/test). A new `AuthThrottle` class in `agentic_v2/server/auth.py` maintains a per-IP sliding-window counter for failed authentication attempts: after `AGENTIC_AUTH_LOCKOUT_THRESHOLD` (default `5`) failures within `AGENTIC_AUTH_LOCKOUT_WINDOW_SECONDS` (default `60`) seconds, the IP is locked out for `AGENTIC_AUTH_LOCKOUT_DURATION_SECONDS` (default `300`) seconds and every subsequent request returns HTTP `429` with a `Retry-After` header. `agentic_v2/server/app.py` wires the throttle into the authentication middleware path. 36 new tests cover the global limiter, sliding-window accumulation, lockout boundary conditions, and `Retry-After` header values.
- **S1-3 — DAG executor top-level `timeout=` watchdog** — `agentic_v2/engine/dag_executor.py` accepts a `timeout` parameter (seconds, float). When the deadline is reached, all in-flight `asyncio` tasks are cancelled structurally (via `task.cancel()` + `asyncio.gather(..., return_exceptions=True)`), downstream steps are cascade-skipped rather than left in a pending state, and an OTEL span attribute `dag.timeout_exceeded=true` is emitted on the root span. The executor raises `DAGTimeoutError` so callers get a typed exception rather than a raw `asyncio.CancelledError`. 12 new tests cover: normal completion, exact-boundary timing, cascade-skip behaviour, OTEL attribute presence, and `DAGTimeoutError` propagation.
- **S1-4 — Global `pytest-timeout` of 30 s; slow tests tagged** — `pyproject.toml` `[tool.pytest.ini_options]` now sets `timeout = 30`. Three tests that legitimately exceed this budget (streaming replay, nightly reliability loop, and the full RAG ingest integration) are decorated `@pytest.mark.slow` and excluded from the default run via `-m 'not slow'`. No test in the standard suite can silently hang CI longer than 30 seconds.
- **S1-5 — 48 baselined F401 unused-import violations cleared** — 95 import sites across ~45 files (concentrated in `__init__.py` re-export modules and adapter stubs) were cleaned. `F401` is removed from the ruff `ignore` baseline in `pyproject.toml`, so the rule now enforces on every new commit. Zero F401 violations remain in the codebase.
- **S1-6 — Eager LangChain adapter validation at startup** — `agentic_v2/adapters/registry.py` gains a new `validate_selected()` method that confirms the selected adapter's dependencies are importable before the server begins accepting requests. `agentic_v2/server/app.py` calls `validate_selected()` inside the FastAPI lifespan context; if the `langchain` adapter is selected (controlled by `AGENTIC_DEFAULT_ADAPTER`, default `langchain`) but `langchain-core` is not installed, the process exits with a `ConfigurationError` that includes the full `pip install agentic-workflows-v2[langchain]` hint — replacing the previous behaviour where the traceback surfaced mid-workflow on first agent invocation. 11 new tests cover: valid adapter passes, missing-dependency path, correct error message content, and that the app refuses to start (not just log-and-continue) on validation failure.

### Security (Sprint 1 — Tool Safety & Silent Failures)

- **S1-01 — Sanitization middleware fail-closed** — `server/middleware/__init__.py` now returns HTTP 400 on sanitization errors instead of silently passing unvalidated input downstream. Any unhandled exception in the sanitization pipeline is treated as a block, not a pass-through.
- **S1-02 — File tools fail-closed without `AGENTIC_FILE_BASE_DIR`** — All six file tools (`FileReadTool`, `FileWriteTool`, `FileCopyTool`, `FileMoveTool`, `FileDeleteTool`, `DirectoryCreateTool`) reject operations with a clear error when `AGENTIC_FILE_BASE_DIR` is unset, preventing unintentional host filesystem access. `.env.example` updated with required operator guidance.
- **S1-03 — `run_id` traversal test corpus** — Added parametrized tests covering path traversal, null-byte injection, and unicode normalization bypass attempts against the existing `run_id` validator.
- **S1-04 — `_validate_ast` attribute-escape closed** — The expression evaluator's AST sandbox now rejects attribute access (`ast.Attribute` nodes) that could escape to `__class__.__mro__` chains or dunder traversal. Existing safe-expression corpus extended with adversarial fixtures.
- **S1-05 — `ShellTool` allowlist replaces substring blocklist** — `AGENTIC_SHELL_ALLOWED_COMMANDS` env var (comma-separated command names) controls which executables `ShellTool` may run. When unset, all shell commands are disabled (fail-closed). Defeats double-space, absolute-path, uppercase, and fullwidth-unicode blocklist bypasses. `.env.example` entry added. `_SHELL_METACHARS` + `_split_command` preserved as a second safety layer.
- **S1-06 — `CodeExecutionTool` sandbox hardened** — `__import__` replaced in the wrapper's `_safe_builtins` with a constrained importer that enforces the same `_DANGEROUS_IMPORTS` blocklist at runtime, closing `__import__('os')` bypass while preserving `import math` etc. `resource.setrlimit(RLIMIT_AS=512 MB, RLIMIT_NPROC=32)` added via `preexec_fn` on POSIX to prevent memory-bomb and fork-bomb DoS. Sandbox escape test corpus added.
- **S1-06 follow-up — loader-traversal escape closed** — `"sys.modules"` and `"__loader__"` added to `_DANGEROUS_PATTERNS`, blocking `sys.modules['builtins'].__loader__.load_module('os')` traversal on Windows. Regression tests added.
- **S1-07 — Sparse subprocess env across all tools** — New `agentic_v2/tools/subprocess_utils.py` with `minimal_subprocess_env()` helper. `GitTool` and `ShellTool` (including `ShellExecTool`) now pass `env=minimal_subprocess_env()` to all subprocess calls, preventing API key leakage to child processes. Test corpus verifies `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GITHUB_TOKEN`, etc. are excluded.

### Documentation

- **Architecture umbrella + roadmap + honesty docs** (commit `41bd0d8`) — new `docs/ARCHITECTURE.md` index linking the four existing `architecture-*.md` deep-dives (closes the broken `docs/README.md` reference); new `docs/ROADMAP.md` surfacing Epic 1/2/3/5/6 status, explicit Epic 4 tombstone, and proposed Epic 7 scope (closes the in-repo backlog gap flagged by the final review); new `docs/KNOWN_LIMITATIONS.md` documenting the 35 unresolved `agentic-v2-eval` mypy findings, the empty-window SLO trivial-pass, the schema-drift root-only blind spot, and the Python→TypeScript manual mirror; new `docs/MIGRATIONS.md` with first entries for the `presentation/` extraction, the `AgentProtocol.run` signature tightening, and the `langchain` adapter deprecation.
- **Epic retrospectives + three new ADRs** (commit `7b082fd`) — retrospective plan docs for Epics 3 (DevEx), 5 (UI Polish), and 6 (Eval Depth), covering stories, commits, load-bearing decisions, and process notes; **ADR-014** (Pydantic discriminated-union wire format for execution events), **ADR-015** (SLO rolling window stored in git as JSON artifacts — acknowledges the empty-window trivial-pass as open debt), **ADR-016** (GitHub Models via `GITHUB_TOKEN` as default E2E LLM provider — documents the zero-cost-vs-vendor-coupling trade-off); `ADR-INDEX.md` refreshed from 10 → 13 ADRs with updated lineage chains. Archive headers added to the Epic 1/2 prospective plan docs so unchecked boxes read as history rather than WIP.
- **Stale-artifact triage and count-drift fixes** (commit `205b314`) — deletes ~2,050 lines of orphaned content: `MCP_IMPLEMENTATION_{COMPLETE,PLAN,STATUS}.md`, `LANGCHAIN_MIGRATION_PLAN.md` (directly contradicted ADR-013), `chatlg.md` (1052-line raw conversation log at `agentic-v2-eval/`), `playwright-tester-training-prompt.md`, and several `handoff.md` stubs. Count drift corrected in `ONBOARDING.md` / `GLOSSARY.md` / `CLAUDE.md` (24 → 7 agent personas, 78+ → 100+ test files, 10 → 6 workflow definitions). Corrected a factual claim in `docs/MIGRATIONS.md`: `presentation/` is not fully gone — the top-level directory retains leftover theme-collection scripts and raw-themes data pending a follow-up cleanup.
- **Post-v0.3.0 doc cleanup** (commit `e7c2a69`) — drops superseded `IMPLEMENTATION_SUMMARY.md`, `MASTER_MANIFEST.md`, and `docs/contribution-guide.md` (all replaced by newer artifacts landed during the doc overhaul); relocates `docs/eval-harness/*` planning artifacts to `planning-artifacts/eval-harness/` so the user-facing `docs/` tree only contains user-facing content; adds a ⚠️ STALE banner to `ACTIVE_VS_LEGACY_TOOLING_MAP.md` linking to current sources of truth rather than rewriting it blind.

### Cleanup & Refactoring

- **UI build artifacts untracked** (commit `9522baf`) — `agentic-workflows-v2/ui/dist/index.html` and `agentic-workflows-v2/ui/tsconfig.tsbuildinfo` are now in `.gitignore`; they were showing up dirty after every `npm run build` and polluting every PR diff. Fulfills the spawned task filed during Sprint A triage.

### Stabilization (Sprint B)

- **SB-1 — Path-based dataset sample endpoints with deprecated redirect aliases** — Dataset sample browsing now uses `GET /eval/datasets/{source}/{dataset_id:path}/samples` and `GET /eval/datasets/{source}/{dataset_id:path}/samples/{sample_index}`. The previous query-param endpoints remain for one release cycle as deprecated `302` redirect aliases, and the UI dataset client now targets the path-based URLs while preserving slash-containing dataset identifiers.

- **SB-2 — No-LLM smoke CI job, deterministic fixture, and improved no-provider guidance** — `.github/workflows/ci.yml` now includes a `no-llm-smoke` job that validates deterministic placeholder execution with `AGENTIC_NO_LLM=1` and no provider secrets. Added `tests/fixtures/deterministic_input.json`, documented the no-key contributor workflow in `docs/CONTRIBUTING.md`, and surfaced clearer router/CLI guidance when no LLM provider is configured.

- **SLO p95 empty-window trivial-pass fixed** (commit `c9c4f33`, Sprint B #2) — `readP95` in `agentic-workflows-v2/ui/e2e/slo-storage.ts` previously returned `0` on an empty rolling window, which silently satisfied the `<= 2000ms` assertion and produced a permanently green gate after any `slo-data` branch reset. Now throws a new `InsufficientDataError` when the window has fewer than `DEFAULT_MIN_SAMPLES` (= 10) records, and the Playwright spec converts that to `test.skip(...)` during bootstrap. Bootstrap semantics: deferred, not passed. From the 11th nightly onward the p95 budget is a hard gate.
- **All 35 `agentic-v2-eval` mypy findings cleared** (commit `ed78ee2`, Sprint B #1) — dropped `continue-on-error: true` from `.github/workflows/eval-package-ci.yml` in the same commit. Workstream breakdown: `types-PyYAML` added (2 errors), `_eval_one` refactored to a discriminated union `tuple[Literal[True], R] | tuple[Literal[False], Exception]` (6 errors across `runners/streaming.py`), optional-import guards via `_require_*_module()` helpers in `datasets.py` (6 union-attr + 1 no-any-return), 10 missing annotations added, 10 `no-any-return` fixes via typed locals. 241 tests still pass. One new `# type: ignore[return-value]` at `runners/streaming.py:199` documented with justification (`inspect.isawaitable` narrowing limitation).
- **Wire-format drift gate** (commit `ae3878c`, Sprint B #3) — new automated Python ↔ TypeScript mirror for `agentic_v2.contracts.events.ExecutionEvent`. `agentic_v2/contracts/events.py` is the source of truth; `scripts/generate_ts_types.py` emits `tests/schemas/events.schema.json`; `ui/scripts/generate-ts-types.mjs` uses `json-schema-to-typescript` to emit `ui/src/api/events.generated.ts`. New `wire-format-drift` CI job regenerates and fails the PR on mismatch. The migration caught three latent client-type mismatches (`status: StepStatus` vs. the wire `string`, non-nullable `input`/`output` that are actually nullable, `criteria` shape drift on `EvaluationCompleteEvent`), now coerced at the `useWorkflowStream.ts` boundary. Client-only transport events (`error`, `keepalive`, `connection_established`) live in a hand-defined `ChannelEvent` union since they are not in the Python contract. Contributor docs updated.
- **Sprint B #5 — Placeholder / no-LLM mode.** `AGENTIC_NO_LLM=1` installs a deterministic placeholder at both engine chokepoints (`get_client()` → `MockBackend`; `get_chat_model()` → `PlaceholderChatModel`). Native and LangChain engines both run end-to-end without provider credentials. Not a simulator — structured parsers and evaluation runs still need real keys. (commit `c2aff71`)

---

## [0.3.0] — 2026-04-22

First tracked release of the `agentic-workflows-v2` platform. Bundles
**Epic 1** (Platform Foundation), **Epic 2** (Observable Execution),
**Epic 3** (DevEx / Windows), **Epic 5** (Console UI Polish), and
**Epic 6** (Evaluation & Data Depth). See **Known Limitations** below
for items shipped with caveats and **Migration Notes** for breaking
changes vs. the prior unversioned state.

> **Note on Epic 4.** Epic numbering jumps from 3 to 5. Epic 4 was
> never authored in this repository — the number was skipped during
> planning. Not a regression, just a tombstone for the record.

### New Features

- **Epic 1 — Platform Foundation (agentic-workflows-v2)**
  - **Typed core protocols** — `AgentProtocol.run` no longer accepts/returns `Any`; signature tightened to `object` so type checkers stop treating agent I/O as opaque. Companion `ToolProtocol` conformance test added.
  - **Consolidated `Settings`** — All environment variable reads routed through a single typed `pydantic-settings` class; scattered `os.environ` lookups removed so misconfigured deployments fail fast at startup instead of deep inside a run.
  - **Adapter registry test isolation** — Autouse fixture resets the `AdapterRegistry` singleton between tests, eliminating cross-test leakage and flakes when suites register alternate engine backends.
  - **Schema-drift CI gate** — New snapshot test on `contracts/` Pydantic models fails the build on any unreviewed wire-format change; `scripts/generate_schemas.py` refreshes the canonical snapshot.
  - **OTEL parent-child trace assertion** — Regression test verifies the engine → agent span chain is preserved end-to-end so distributed traces remain connected in Jaeger / Tempo.
  - **Golden-output regression test** — Deterministic fixture locks the `code_review` workflow's final output; any behavioral drift in the native engine trips the test.
  - **CI lint + coverage enforcement** — Ruff runs as a required job and the 80% coverage floor is now enforced in GitHub Actions rather than advisory.
  - **MCP results cleanup** — Ruff `UP006` / `S324` fixes across `mcp/results` remove legacy typing forms and insecure hash defaults.

- **Epic 2 — Observable Execution (agentic-workflows-v2)**
  - **Typed execution-event wire format** — New `contracts/events.py` Pydantic discriminated union covers `workflow_start`, `step_start`, `step_end`, `step_complete`, `step_error`, `workflow_end`, and `evaluation_*`. WebSocket and SSE broadcasts validate before emit; client union in `ui/src/api/types.ts` stays in lockstep.
  - **Live DAG animation** — `@xyflow/react` nodes and edges animate through queued → running → complete / error states as events arrive on `/ws/execution/{run_id}`, so users can watch a run progress without opening server logs.
  - **StepNode B2 redesign** — Each node now renders an ASCII status chip, LLM tier pill, token counter, and a streaming-progress bar driven by live events.
  - **Step drill-down panel** — Click a node to see a five-field detail pane (inputs, outputs, status, timing, errors) that handles partial state gracefully while a step is still running.
  - **Playwright streaming PR gate** — New E2E job runs the streaming flow 5× per PR using `data-testid` hooks added across the UI; any single failure blocks merge.
  - **WebSocket reconnect-replay test** — Fault-injection E2E kills the socket mid-run and asserts the server's 500-event replay buffer restores UI state on reconnect.
  - **Time-to-first-span SLO + p95 gate** — New measurement test records first-span latency and fails the build if the p95 regresses past the contract.
  - **Nightly 50× reliability job** — Streaming E2E runs 50× on a nightly cron with a rolling flake-rate gate; reconnect and p95 contracts hardened alongside.

- **Epic 3 — DevEx / Windows (agentic-workflows-v2)**
  - **Windows bring-up hardening** — `scripts/setup-dev.ps1` one-command bootstrap validated in CI so a fresh Windows clone installs deps, validates workflows, and runs a smoke test without manual intervention.
  - **`port-guard` devex tool** — Detects and reports processes holding dev ports (8010 / 5173 / 6006) before server startup so conflicts surface with an actionable message instead of a cryptic bind error.
  - **`workspace-test-runner` tool** — Single entry point to run the right test suite for whichever package you're in (backend pytest, eval pytest, UI vitest).
  - **`workflow-linter` tool** — Validates YAML workflow definitions against the required-fields contract (`name`, `agent`, `description`, `depends_on`, `inputs`, `outputs`) before they reach the runtime.
  - **Windows Unicode CLI fix** — `agentic` CLI no longer crashes on the Windows default codepage when rendering non-ASCII output; CLI verification added to CI to prevent regressions.

- **Epic 6 — Evaluation & Data Depth (agentic-workflows-v2)**
  - **Contracts** — Additive Pydantic v2 models (`EvaluationCriterionDetail`, `ScoreLayersModel`, `HardGatesModel`, `FloorViolationModel`, `RunEvaluationDetail`, `DatasetSampleSummary`, …) mirrored as TypeScript interfaces in `ui/src/api/types.ts`; `EvaluationCompleteEvent` expanded with `passed`, `pass_threshold`, `criteria`.
  - **Tokens-30d stat** — `RunsSummaryResponse` gains `tokens_30d`; `run_logger.summary()` aggregates tokens across all runs started in the last 30 days; Dashboard live stat wired to real data.
  - **`GET /runs/{filename}/evaluation`** — Returns full rubric breakdown for any stored run, including criteria scores, score layers, hard gates, and floor violations.
  - **Dataset sample endpoints** — `GET /eval/datasets/sample-list?dataset_id=…&limit=…` and `GET /eval/datasets/sample-detail?dataset_id=…&sample_index=…`; dataset IDs use query params to handle slash characters.
  - **Evaluations page** — `EvaluationRubricAccordion` with lazy `[+]`/`[-]` expansion: criterion table (normalized %, ASCII progress bar, `[FLOOR]` badge), score layers, hard gate `[OK]`/`[FAIL]` rows, floor violation list.
  - **Datasets page** — 3-pane browser: dataset catalog → `SampleIndexGrid` (paginated `[<]`/`[>]`) → `DatasetDetailPane` (collapsible `[meta +/-]`, field rendering, JSON viewer, workflow preview badge).

- **Epic 5 — Console UI Polish (agentic-workflows-v2/ui)**
  - `StatusBadge` migrated to ASCII bracket format: `[OK ]` `[RUN]` `[ERR]` `[WARN]` using `--b-*` CSS tokens; works across dark / paper / bolt themes.
  - `useHotkeys` hook — global keyboard shortcuts (n / f / / / j / k / Esc) with input-focus guard and unmount cleanup.
  - Dashboard filter — `/` and `f` focus the filter input; `Esc` clears and blurs; narrows runs by workflow name or run ID.
  - State pages — `EmptyState` (`$ no <entity> yet`), `ErrorBanner` (`[!] {msg}`), `NotFoundPage` (404 terminal-style), `AppErrorBoundary` (React error boundary).
  - Skip-to-main link — visually hidden, appears on first Tab; `<main id="main-content">` as target.
  - Focus ring audit — `focus:ring-1 focus:ring-b-clay/50` added to all interactive elements; audit notes at `docs/a11y-focus-ring-audit.md`.
  - Paper theme contrast QA — `--b-text-dim` on `--b-bg1` verified at 7.45:1 (passes AA); bolt 5.92:1; dark 3.80:1 (dim tier, intentional).
  - `BDagMini` — pure SVG static DAG thumbnail; reuses `layoutDAG` (Kahn topological sort); linear chains render as vertical, parallel branches center-aligned per rank; themed via CSS vars.

- **`skill-architect` agent** — New AI persona specialized in designing, extracting, and refactoring skills as reusable prompt programs. Added to the canonical agent roster with full documentation.
- **`verify-and-correct` skill** — Bounded self-correction loop: automatically runs tests, lint, and type checks after code changes, then retries fixes (up to a limit) before reporting back. Reduces back-and-forth on build failures.
- **`session-plan` skill** — Plan a focused session with 1–2 goals, explicit success criteria, and a TODO checklist. Prevents mega-sessions that hit rate limits by scoping work upfront.
- **Headless prompts** — New infrastructure for running agent prompts without an interactive session.
- **Adapter registry CLI wiring (ADR-001)** — Orchestrator, workflow runner, and CLI now route through the adapter registry, making engine backends (native DAG, LangGraph) fully swappable at runtime.
- **SmartModelRouter hardening (ADR-002)** — Added persistence across restarts, `Retry-After` header support, and degraded-mode fallback so the router stays operational when providers are rate-limited or unavailable.

### Improvements

- **CI pipeline upgrades** — Updated `actions/setup-python` from v4 → v5 across all workflows. Added cross-package E2E job, expanded security scanning with `pip-audit`, and tightened dependency review to fail on severity `moderate`.
- **Release pipeline** — New tag-triggered `deploy.yml` with build provenance for reproducible releases.
- **Performance regression detection** — Rewrote `performance-benchmark.yml` to compare against a stored baseline and fail on detected regressions.
- **Secret sanitization rule** — Always-on sanitization middleware now redacts API keys, tokens, and passwords before they reach LLM context. Covers all agent sessions by default.
- **Backlog tracking** — Added 11 new backlog tickets (rows 34–44) covering architectural debt, test gaps, and documentation tasks.

### Security

- **P0 tool-layer hardening** — `http_ops`, `search_ops`, and `shell_ops` received critical security fixes: SSRF URL validation, shell injection blocklist (20+ blocked patterns), `shlex.split` with `shell=False`, path traversal guards, and `__builtins__` restriction in the code execution sandbox.

### Bug Fixes & Documentation

- Fixed factual drift across monorepo documentation (CLAUDE.md, AGENTS.md, README files, ADRs).
- Corrected 40+ dangling references to deleted prompts and removed workflows.
- Removed 23 duplicate tests, fixed 2 broken tests as part of ADR-008 test coverage overhaul.
- Aligned stale agent config entries with the current agent roster.

### Test Coverage (ADR-008)

- Added tests for 12+ previously untested modules, including evaluation pipeline, workflow pipeline, server backends, LLM judge, and scoring.
- Hardened server test coverage for streaming backends and session handling.
- Overall test coverage for `agentic_v2` raised toward the 80% target.

### Cleanup & Refactoring

- **Presentation system extracted** — The presentation/deck builder has been moved to the standalone Architecture Deck System repository (`separate presentation-system repository`). 245 files removed from this repo; raw-themes data and scripts are preserved in the new repo.
- Removed deprecated agent prompts, workflow definitions, local assistant config, and stale GitHub Actions workflows.
- Removed dead prompt constants, obsolete artifact files, and cleaned up `.gitignore`.

### Migration Notes

- **`presentation/` system extracted to a standalone repo (`separate presentation-system repository`).** If you imported anything from `presentation/*` or ran its deck-builder / token-generation scripts, those paths no longer exist here. 245 files moved.
  - **What moved:** brutalist deck builder, JSX + PPTX slide generators, theme registry, raw-theme token configs, Storybook catalog, and the accompanying test suite.
  - **What stayed:** `decks-generated/` (the output artifacts from the old builder) remains in this repo until downstream consumers migrate.
  - **Action required:** Update imports of `presentation.*` or `src/tokens/*` to point at the new `separate presentation-system repository` repo, OR pin a pre-2026-04 commit of this repo if you are not ready to migrate.
- **`agentic_v2.core.protocols.AgentProtocol.run` signature tightened** from `Any` to `object`. Code that relied on implicit-`Any` call sites may now surface previously hidden `mypy` errors; update call sites to use the bounded `TypeVar`s (`TInput` / `TOutput`) from `agentic_v2.agents.base`.

### Known Limitations

This release ships with the following known issues. All are tracked for Sprint B or later; none block the primary workflows documented in `docs/ONBOARDING.md`.

- **35 mypy findings in `agentic-v2-eval/`** are now visible in CI (`continue-on-error: true`, not blocking merges). One of them (`agentic_v2_eval/runners/streaming.py:216-235`) raises an object that is not derived from `BaseException` and is a real bug worth fixing in Sprint B. Tracked as "Sprint B #7-followup" in `eval-package-ci.yml`.
- **SLO p95 gate can pass trivially on empty data.** `readP95({ windowDays: 7 })` in `ui/e2e/slo-storage.ts` returns `0` when the rolling window has no records, which silently satisfies the `<= 2000ms` assertion. Mitigated by the nightly workflow appending one sample per run, but the first night after an `slo-data` branch reset is a free pass.
- **Schema-drift guard is root-properties-only.** `tests/test_schema_drift.py` checks the top-level `properties` of covered Pydantic models; field removals on nested models referenced via `$defs`, as well as any type narrowing (e.g., `str` -> `Literal[...]`), pass silently. Tracked for extension in Sprint B.
- **No true placeholder / no-LLM mode.** Both local runs and CI require at least one configured LLM provider. In CI we use `GITHUB_TOKEN` + `models: read` to reach GitHub Models (zero-cost on public repos). The Epic 2 plan referenced a placeholder toggle, but the toggle was not implemented. See ADR-016 (planned) for the rationale.
- **Python -> TypeScript wire-format mirror is manual.** `agentic_v2/contracts/events.py` is hand-mirrored in `ui/src/api/types.ts`; there is no codegen or drift-detection gate. An intentional schema change must be made in both files; a missed edit ships as a silent frontend bug.
- **UI build artifacts are git-tracked.** `agentic-workflows-v2/ui/dist/index.html` and `agentic-workflows-v2/ui/tsconfig.tsbuildinfo` are historical tracked files that re-dirty after every `npm run build`. A follow-up task is filed; expect `git status` noise after building the UI locally.

---

## Earlier History

For changes prior to March 2026, see the git log:

```
git log --oneline --before="2026-03-01"
```

---

## Version Links

[Unreleased]: https://github.com/tafreeman/agentic-runtime-platform/compare/v0.4.0-rc.1...HEAD
[0.4.0-rc.1]: https://github.com/tafreeman/agentic-runtime-platform/compare/v0.3.0...v0.4.0-rc.1
[0.3.0]: https://github.com/tafreeman/agentic-runtime-platform/releases/tag/v0.3.0
