# Contributing

Use this guide to take a change from a clean clone to a pull request that is
ready for review. If you only want to install and use the platform, start with
[Getting started](getting-started/index.md).

## Repository boundaries

This monorepo contains three Python packages and one frontend, and this table
shows what each path owns:

| Path | Ownership |
|---|---|
| `agentic-workflows-v2/` | Runtime, CLI, FastAPI server, integrations, and UI |
| `agentic-v2-eval/` | Evaluation models, rubrics, runners, and reporters |
| `tools/` | Shared provider and benchmark utilities packaged as `agentic-runtime-tools` |
| `tests/e2e/` | Cross-package behavior |
| `proofs/` | Lean 4 model of `DAGExecutor` and its replay tests ([ADR-060](adr/ADR-060-scheduler-guarantees-lean.md)) |

The runtime and evaluation packages depend on the root `agentic-runtime-tools`
package through the workspace configuration. Do not introduce another cross-package
import or an editable sibling-repository dependency without first reviewing
[Architecture](ARCHITECTURE.md) and the relevant architecture decision
records (ADRs). A test in each package fails if it imports the other, so a
direct import between them does not pass CI.

Notes that apply only to the runtime package are in
[`agentic-workflows-v2/CONTRIBUTING.md`](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-workflows-v2/CONTRIBUTING.md).

## Set up the workspace

Use Python 3.11 or newer and Node.js 22.22.2 or newer (CI uses Node 22). These
commands clone the repository, install every package and turn on the commit
hooks:

```bash
git clone https://github.com/tafreeman/agentic-runtime-platform.git
cd agentic-runtime-platform
just setup
source .venv/bin/activate    # PowerShell: .\.venv\Scripts\Activate.ps1
python -m pip install pre-commit
pre-commit install --install-hooks
```

The `just setup` command installs into `.venv` but does not activate it, and the
`pre-commit install --install-hooks` step also installs the commit-message hook.
On a system without `just`, follow the
[manual installation](getting-started/installation.md#manual-setup), and
note that the `just dev*` recipes run PowerShell scripts and exist on Windows
only.

Do not place provider credentials in committed files. Copy `.env.example` to
the ignored `.env` file only when a live-provider test needs it.

### Fast smoke check

This quick check confirms that your setup can validate and run a workflow, and
it needs no provider key. Activate the environment first, because
`agentic validate` needs the `langchain` extra, and then run these commands
from the repository root.

Bash:

```bash
export AGENTIC_NO_LLM=1
agentic validate test_deterministic
agentic run test_deterministic \
  --input agentic-workflows-v2/tests/fixtures/deterministic_input.json
python -m pytest agentic-workflows-v2/tests/test_approval_gates.py -k fails_closed -q
```

PowerShell:

```powershell
$env:AGENTIC_NO_LLM = "1"
agentic validate test_deterministic
agentic run test_deterministic `
  --input agentic-workflows-v2/tests/fixtures/deterministic_input.json
python -m pytest agentic-workflows-v2/tests/test_approval_gates.py -k fails_closed -q
```

The run should end with `Status: SUCCESS`. With `AGENTIC_NO_LLM=1` set,
`just test` also runs without provider keys, as the `no-llm-smoke` CI job does.
Placeholder mode is not a substitute for provider integration tests:
structured-output, tool-choice, latency, retry, quota, and content-quality
behavior still need live or provider-specific tests. See
[No-LLM mode](NO_LLM_MODE.md).

## Branch, change, and commit

Branch from the current `main` and never push directly to it:

```bash
git switch main
git pull --ff-only
git switch -c feature/short-description
```

Use the prefix `feature/`, `fix/`, `chore/`, or `docs/`.

- Keep the package boundaries intact, and add or update tests when you change
  behavior.
- Update user documentation when a command, endpoint, environment variable,
  schema, workflow, or UI behavior changes (see
  [Write documentation](#write-documentation)).
- Do not edit `CHANGELOG.md` in a feature PR, because every open PR that edited
  its top conflicted with every other one. Write a clear squash-merge title
  instead, since the release notes are generated from those titles
  (`.github/release.yml`) and the changelog is updated once, when a release is
  cut.
- Add an ADR for a material architecture or security-boundary decision.
- Do not reformat unrelated files, and preserve generated files unless the
  source contract changed.
- Keep one concern per pull request, preferably under about 400 changed lines
  (guidance, not a gate). When a change spans layers, slice it: contract and
  generated code first, then backend with tests, then UI and documentation.

Python uses 4-space indentation, Black with an 88-character target, Ruff, and
typed public interfaces. Use `snake_case` for Python modules and functions,
`PascalCase` for classes and React components (`PascalCase.tsx`), and
`UPPER_CASE` for constants. See [Coding standards](CODING_STANDARDS.md).

Use Conventional Commits with a short, present-tense subject and one concern per
commit:

```text
feat(ui): add run filter
fix(server): validate adapter override
docs(engine): correct CLI persistence limits
test(engine): cover timeout cancellation
```

Temporary `wip` commits are fine on a feature branch, but you must squash them
before merge. The repository also removes AI-assistant co-author trailers, while
human and service-bot co-authors are preserved.

## Run checks

Run the broad checks before requesting review, so that a failure shows up on
your machine first:

```bash
just test
just docs
pre-commit run --all-files
npm --prefix agentic-workflows-v2/ui run build
```

Use `just ui-check` instead of the last command when you changed the frontend
or the wire contracts: it also runs the UI tests with their coverage floors.
The `just test` command runs the runtime, evaluation, cross-package, and UI unit
tests, but some live-provider and slow checks are intentionally separate. The
`just docs` command runs the three documentation checks below.

While you work, you can use these narrower commands, which each run one test
suite:

```bash
python -m pytest agentic-workflows-v2/tests -q
python -m pytest agentic-v2-eval/tests -q
python -m pytest tests/e2e -q
npm --prefix agentic-workflows-v2/ui test
```

Documentation checks:

```bash
python agentic-workflows-v2/scripts/check_docs_refs.py
python scripts/check-doc-drift.py
python scripts/generate_doc_stats.py --check
```

To validate the workflow YAML files, run `python scripts/validate-workflows.py`,
and if MkDocs and its plugins are installed, also run `mkdocs build --strict`. Do
not add a command to documentation until it has been run from the directory the
page specifies.

### Match the checks to what you changed

The checks above are the gate before you open a pull request. While you work, run
only the ones that match the code you changed.

Runtime Python (`agentic-workflows-v2/agentic_v2/` and its tests): start in the
repository root, because the commands change into the runtime package and back:

```bash
cd agentic-workflows-v2
python -m ruff check agentic_v2/ tests/
python -m mypy --config-file pyproject.toml --follow-imports=skip \
  --disallow-untyped-defs --warn-return-any --no-incremental
python -m pytest tests/ -q -m "not integration and not slow" \
  --cov=agentic_v2 --cov-report=term-missing
python -m coverage report --fail-under=84
cd ..
python agentic-workflows-v2/scripts/check_suppression_ratchet.py
```

- CI also fails when `ruff check --fix` would still change a file, so run it
  with `--fix` deliberately and commit the result.
- The coverage gate is the whole-package `coverage report --fail-under=84`
  step, with `precision = 2`, so 83.93% fails, and new code should aim for 84%
  on its changed lines.
- Use these exact `mypy` flags, because a plain `mypy` run does not reproduce
  the gate: `--follow-imports=skip` makes everything outside the checked
  packages `Any`, so returning its attributes raises `no-any-return` only with
  the CI flags. The check covers every module in `agentic_v2` (`files` under
  `[tool.mypy]` in `agentic-workflows-v2/pyproject.toml`).
- CI also runs `pydocstyle` on `core/` and `contracts/`:

  ```bash
  python -m pydocstyle --convention=google --add-ignore=D100,D104 agentic-workflows-v2/agentic_v2/core/
  python -m pydocstyle --convention=google --add-ignore=D100,D101,D104 agentic-workflows-v2/agentic_v2/contracts/
  ```

- **Suppression ratchet.** Adding a ruff `ignore`, a `per-file-ignores` entry,
  a mypy override, or a blind `except Exception` handler (one that neither
  re-raises nor logs a traceback) beyond the counts in
  `agentic-workflows-v2/.ruff-suppression-baseline.json` fails CI. A blind
  handler counts even with a `# noqa`, while other inline `# noqa` and
  `# type: ignore` comments are not counted. After a cleanup that shrinks a
  count, lock it in with the script's `--update-baseline` flag. Silencing a
  lint error to get a change through is a blocked path.

Wire contracts (`agentic_v2/contracts/*.py` and the Pydantic classes in
`agentic_v2/server/models.py`): follow
[Change generated contracts](#change-generated-contracts).

UI (`agentic-workflows-v2/ui/`): run `just ui-check`, which runs the unit tests
with coverage floors (including the design-drift and contrast guards), then the
production build.

UI end-to-end tests (see `agentic-workflows-v2/ui/e2e/README.md`): Playwright
starts and owns the backend on `127.0.0.1:8010` and Vite on `127.0.0.1:5173`
and does not reuse running services, so stop your development servers first
(`just dev-stop` on Windows).

```bash
cd agentic-workflows-v2/ui
npx playwright install chromium
npm run test:e2e -- streaming.spec.ts
npm run test:e2e
npm run test:e2e:5x
```

Running the single spec gives you the fast subset, while `npm run test:e2e`
runs the whole suite once, which is what the `e2e-streaming` pull request check
does. The `test:e2e:5x` script runs the whole suite five times, and the nightly
workflow uses it as the flake gate rather than a pull request check.

Evaluation (`agentic-v2-eval/`, `datasets/`, `scripts/eval_gate.py`, or
`agentic_v2/scoring/`):

```bash
AGENTIC_NO_LLM=1 python scripts/eval_gate.py \
  --cases datasets/default/golden_cases.json --threshold 0.80
python -m pytest agentic-workflows-v2/tests/test_eval_gate_independence.py \
  agentic-workflows-v2/tests/test_eval_gate_live.py -q --no-cov
cd agentic-v2-eval
python -m pytest tests -q --cov=src/agentic_v2_eval --cov-fail-under=80
python -m ruff check src/
python -m ruff format --check src/
python -m mypy src/agentic_v2_eval --config-file pyproject.toml
```

The first command is a scorer regression gate, which scores committed results and
never calls a model, so it says nothing about model output quality. The live gate
(`--live`) runs nightly with `--require-live`, so a skip caused by a missing
provider key fails the run. Provider secrets reach only scheduled and manual runs, so a
`run-live-eval`-labelled pull request gets no keys and exits as skipped, which
is not evidence of a live pass. To run the live gate against a branch that
changes live provider routing or judge prompts, start `eval-package-ci.yml`
with "Run workflow" on that branch. A case fails if any step fell back to
placeholder output (no model answered).

Optional extras: the test modules for each optional extra skip themselves when
the extra is missing, so a green run proves nothing until you install it.
Install all three together, as the `EK step-delegation (approval-gate) tests`
job does, confirm each import, and then run the pytest commands from
`agentic-workflows-v2/`:

```bash
python -m pip install -e "./agentic-workflows-v2[dev,server,mcp,langchain,tracing,claude,ek,eval]" -c ci-constraints.txt
python -m pip install -e "./agentic-v2-eval[dev]" -c ci-constraints.txt
python -c "import claude_agent_sdk, executionkit, agentic_evalkit"
cd agentic-workflows-v2
python -m pytest tests/engine/test_step_ek_delegation.py tests/engine/test_step_tool_path.py \
  tests/models/test_ek_adapters.py tests/models/test_ek_provider.py \
  tests/models/test_ek_provider_attempts.py tests/models/test_ek_provider_wrapper.py \
  -q --timeout=120
```

- `eval` extra: run `tests/test_evalkit_bridge.py`, `tests/test_scoring_policy_differential.py`,
  and `tests/contract/test_evalkit_boundary.py`.
- Runtime scoring without the legacy eval package, which CI runs last because
  it uninstalls that package. Keep `agentic-evalkit` installed, run
  `python -m pip uninstall -y agentic-v2-eval`, then
  `python -m pytest tests/test_step_scoring_additional.py -q --timeout=120`
  from `agentic-workflows-v2/`. Reinstall afterwards with
  `python -m pip install -e "./agentic-v2-eval[dev]" -c ci-constraints.txt`
  from the repository root.
- `claude` extra: run `tests/models/test_backends_claude.py`, `tests/test_claude_sdk_agent.py`,
  `tests/test_sdk_task_orchestrator_example.py`, and
  `tests/test_implementations_sanitization.py`.
- `tools/` needs only `[dev]`: `python -m pytest tools/tests -q --timeout=120`
  from the repository root.

Dependencies (`pyproject.toml`, `uv.lock`, `ci-constraints.txt`, the
`Dockerfile`): `ci-constraints.txt` is generated from `uv.lock`, and CI pins a
uv version (the `uv==` line in `.github/workflows/ci.yml`), because a different
local version can produce a spurious diff. Regenerate both files with these
commands and commit them together:

```bash
uv lock
just update-constraints
```

Dependabot bumps `pyproject.toml` and `ci-constraints.txt` but not `uv.lock`;
`just relock` (or the `dependabot-relock` workflow) reconciles it. Python jobs
that install the project packages pass `-c ci-constraints.txt`, and every
`pip install` line in a Dockerfile except `--upgrade pip` must carry it too,
because the `lint` job blocks on this. You can check it from the repository
root with the command below, which exits non-zero on a violation, like the CI
step, and prints each line that is missing the constraints file:

```bash
! { grep -n "pip install" Dockerfile | grep -v -e "--upgrade pip" \
  | grep -v -E -e "-c[[:space:]]+ci-constraints\.txt"; }
```

## What CI checks

The workflow files under `.github/workflows/` are the source of truth, so do not
infer a green full matrix from one local test command. The blocking checks
include:

| Check | Scope |
|---|---|
| Runtime tests | Unit tests excluding marked integration and slow tests in the fast job |
| Runtime coverage | 84% over the runtime package, except the modules that need the `ek` or `claude` extra |
| UI tests and coverage | Vitest thresholds defined in `ui/vitest.config.ts` |
| UI build | TypeScript project build and Vite production bundle |
| Ruff | Runtime source and tests |
| Mypy | Strict settings for every module in `agentic_v2`, and `agentic-v2-eval` source |
| Wire-format drift | Pydantic schemas and generated TypeScript types |
| Documentation drift | Workflow validation, architecture protocol names, local references, and generated homepage statistics |
| Security and dependencies | Secret detection, CodeQL, dependency review, and audit workflows |
| E2E streaming | Full Playwright e2e suite once per PR; repeat-run flake detection (full suite 5x, streaming spec 50x) runs nightly |
| Optional extras (`ek`, `eval`, `claude`) | Dedicated tests with those extras installed together, in the `EK step-delegation (approval-gate) tests` job |

Two of the checks only warn until 2027-01-11 (UTC), and they start to fail from
that date:

- **weakened checks** labels a pull request `weakens-checks` when it lowers a
  coverage floor, adds a test skip, or edits a workflow, a composite action, or
  one of the two check scripts. Add a line to the pull request description that
  starts with `Check change reason:` and says why.
- **workflow lint** runs actionlint and zizmor when a workflow or composite
  action changed.

The nightly workflow also fuzzes the HTTP API with Schemathesis, and its findings
start to fail that job on the same date.

Pull requests are classified by a `changes` job that gates whole jobs, never
whole workflows, so every required check still reports on every pull request.
Do not add workflow-level `paths:` or `paths-ignore:` to a workflow that
reports a required check: a workflow that does not trigger reports nothing, and
the pull request waits forever on a check that never runs.

Pull requests that change only documentation (`docs/`, root and package-level
`*.md`, `mkdocs.yml`, issue and PR templates, `.claude/`) skip the backend, UI
and wire-format jobs, but `lint` and the documentation-drift gates still run.
Any other changed path runs the full pipeline.

Each push to an open pull request starts a new run and cancels the superseded
one, so run a job's commands locally before pushing. The `python-smoke` job
does not run the runtime unit suite, but besides the cross-package tests in
`tests/e2e` it runs suites that `just test` skips. Each one gets its own pytest
process, from the repository root:

```bash
python -m pytest agentic-workflows-v2/tests agentic-v2-eval/tests --collect-only -q \
  -m "not integration and not slow" --ignore=agentic-workflows-v2/tests/e2e
(cd agentic-workflows-v2/evals/swe_ab && python -m pytest tools -q --timeout=120)
python -m pytest tools/tests -q --timeout=120
```

The first command only collects, which catches name or `conftest` collisions
between the runtime and eval test trees. On some local environments it fails
on `tests/integrations/mcp` with `No module named 'mcp.conftest'`, which comes
from the installed `mcp` package and does not happen in CI. If you hit it, add
`--ignore=agentic-workflows-v2/tests/integrations/mcp`, then collect that
directory on its own.

## Change generated contracts

When a Pydantic event or server model changes, you need to regenerate the
committed schemas and TypeScript types so the frontend contract stays in step:

```bash
cd agentic-workflows-v2
python -m scripts.generate_ts_types
cd ui
npm run generate:types
```

Review the generated diff and check `git status --short` for new generated
files, which `git diff` alone does not show. Do not edit generated TypeScript
or JSON schema files by hand.

## Write documentation

Use the shortest page that answers the reader's task. Prefer an exact command
over a description, and put field or endpoint mappings in a table. A small
verified example is better than a large hypothetical one, and a direct
limitation is better than promotional wording. When another page already
explains something, link to that one explanation instead of copying the
section.

When your change falls in one of these rows, update the matching document along
with it:

| Change | Update |
|---|---|
| CLI command or option | `docs/cli-reference.md` |
| Workflow schema or shipped definition | `docs/WORKFLOW_AUTHORING.md` and `docs/workflows/index.md` |
| Environment variable | `.env.example` and `docs/configuration.md` |
| HTTP, SSE, or WebSocket route | `docs/api-contracts-runtime.md` |
| UI route or component contract | `docs/ui/pages.md` or `docs/ui/api-integration.md` |
| Architecture boundary | `docs/ARCHITECTURE.md` and the relevant deep dive |
| Known defect or deployment gap | `docs/KNOWN_LIMITATIONS.md` |
| User-visible behavior | the PR title (release notes are generated from it) |
| Breaking change | `docs/MIGRATIONS.md` |

The root `CONTRIBUTING.md` is the source for the published
`docs/CONTRIBUTING.md`. The docs deployment workflow regenerates that copy and
rewrites repository-root links for the published site, so edit only the root
file.

## Write an ADR

An ADR records why a decision was made, so add one when a change:

- introduces or changes a public wire format;
- adds, replaces, or removes an execution engine, provider, or storage
  backend;
- changes authentication, tool approval, path containment, egress, or another
  security boundary; or
- establishes a pattern future contributors will need to follow.

Use [ADR-INDEX.md](adr/ADR-INDEX.md) to choose the next number and to
review the status of related decisions, and do not reuse a documented numbering
gap. You do not need an ADR for a local refactor that preserves public behavior.

## Pull request

A pull request should give the reviewer enough to check the change without
asking, so include:

- the problem and intended behavior;
- the main implementation choices;
- tests and commands that passed;
- known checks that were not run and why;
- a `Check change reason:` line if the change weakens or edits a CI check;
- linked issues or ADRs;
- screenshots for visible UI changes;
- migration or rollout notes when behavior changes; and
- how to roll back. `main` is protected, so a revert lands as a revert pull
  request.

The pull request template in `.github/PULL_REQUEST_TEMPLATE.md` carries the
checklist and the per-surface checks.

## Security reports

Do not open a public issue for a vulnerability. Report it privately instead, as
described in
[`agentic-workflows-v2/SECURITY.md`](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-workflows-v2/SECURITY.md).

Runtime secrets must be resolved through the repository's secret-provider
abstraction. Do not add new direct `os.environ` reads for credentials without
reviewing the existing provider path.

## Help

- [Architecture](ARCHITECTURE.md)
- [Development guide](development-guide.md)
- [Glossary](GLOSSARY.md)
- [Troubleshooting](operations/troubleshooting.md)
