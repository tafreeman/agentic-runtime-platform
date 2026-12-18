# Task: ARP architecture follow-ups (3 PRs)

You are working in `C:/Users/tandf/source/agentic-runtime-platform` (ARP), a Python 3.11 uv
workspace. The runtime is in `agentic-workflows-v2/agentic_v2/`. Before you change anything, read
`CLAUDE.md` and `.claude/rules/ci.md`, `testing.md` and `portfolio-context.md`.

## Context

- On 2026-12-17 an Archify architecture diagnosis of `main` @ 530d2fa1 found one import-cycle
  error. Commit `a977f6db` on branch `refactor/import_cycles` (pushed) fixed it, and also
  removed two smaller cycles:
  - `core/__init__.py` no longer re-exports `engine.context` or `engine.dag`. A test in
    `tests/test_core_protocols.py` checks this.
  - Input validation, input seeding and output resolution moved from `workflows/runner.py`
    to the new `workflows/workflow_io.py`. `runner` re-exports the same names.
  - `agents/orchestrator_factories._register_default_factories(register)` no longer imports
    the orchestrator.
- The review and the ranked proposals are in
  `.archify/architecture-agentic-runtime-20261217-064346/architecture-review.md`. Read it.
  Your tasks are proposals 1–3.

## Task 0: get the base branch reviewed

Run `gh pr list --head refactor/import_cycles`. If no PR exists, open one against `main`. Use the
repo PR template if it has one, and write a summary and a test plan from
`git diff main...refactor/import_cycles`. **Do not merge it.**

Branch Tasks 1–3 from `refactor/import_cycles`, or from `main` if it has already merged. Give each
task its own branch, its own worktree and its own PR. Do them in order: 1, 2, 3.

## Task 1: one workflow input contract for both engines

Two loaders parse the same `agentic_v2/workflows/definitions/*.yaml`:

- `workflows/loader.py` builds `WorkflowDefinition` for the native engine.
- `langchain/config.py` builds `WorkflowConfig` for LangGraph.

Each has its own input validator, and the two disagree:

- `workflow_io.validate_workflow_inputs` accepts `None` for a required input.
- `langchain/config.py::validate_workflow_inputs` (around line 360) rejects it, and raises a
  plain `ValueError` with different messages.

1. In a separate first commit, make the native validator treat `None` as missing for required
   inputs, matching LangChain. Add a test in `tests/test_workflow_runner.py`.
2. Make `langchain/runner.py`, which imports the validator from `.config` and calls it around
   line 1164, use the single implementation in `workflow_io`.
   - Both input models expose `.inputs` (each item has `.required`, `.enum` and `.default`)
     and `.name`, so type the parameter as a small `Protocol` rather than importing either
     class.
   - Keep `WorkflowValidationError`, a `ValueError` subclass.
   - Update any test that asserts the old LangChain message on purpose.
   - Check for a new import-time cycle between `langchain` and `workflows`:
     `adapters/__init__.py` imports `langchain.dependencies` at module scope, and
     `workflows/__init__.py` eagerly imports `runner`. Import each touched module first in
     a fresh interpreter.
3. Compare the fields of `WorkflowDefinition` and `WorkflowConfig`.
   - If one PR of about 400 lines can make LangGraph read and parse the YAML once, through
     the same path as the native engine, do it without changing how graphs compile.
   - Otherwise, write a proposal ADR with the migration plan. Take the next number from
     `docs/adr/ADR-INDEX.md` and update the index.
4. Extend `tests/test_adapter_output_parity.py`. For every shipped definition, both engines'
   validation must produce the same result for these inputs:
   - no inputs;
   - defaults only;
   - `None` for a required input;
   - an enum mismatch.

## Task 2: lazy package `__init__` files

Importing `agentic_v2.core.errors`, a leaf module of exception classes, loads about 900 modules,
including FastAPI. This was measured under load, so measure the baseline again yourself. The
cause is three eager package `__init__` files:

- `agentic_v2/__init__.py` imports `agents`, `contracts`, `engine`, `models`, `tools.base` and
  `tools.registry`.
- `engine/__init__.py` imports `executor`, which imports `tools`.
- `workflows/__init__.py` imports `runner`.

This is why 47 files form one cycle in the diagnosis (all of its imports are inside functions).

1. Replace the eager re-exports in those three files with PEP 562 module `__getattr__`, driven
   by a name → submodule map.
   - Keep `__all__`, and keep every public import path working.
   - If mypy or IDE resolution needs them, add the same imports under `if TYPE_CHECKING:`.
2. Some code depends on import-time side effects, such as adapter and tool registration. For
   example, `adapters/__init__.py` imports `native` so that it registers itself. Grep for
   these before making anything lazy, and keep them working.
3. Add these tests:
   - Every name in each package's `__all__` resolves.
   - A fresh-subprocess import of `agentic_v2.contracts` or `agentic_v2.core.errors` loads
     none of `fastapi`, `langchain` or `agentic_v2.server`.
4. Report the module count before and after.

## Task 3: layer-dependency ratchet

Generalise `test_core_does_not_import_engine_at_module_scope` in `tests/test_core_protocols.py`
into a ratchet test:

- Use AST to collect **module-scope** imports between the top-level subpackages of
  `agentic_v2`. Skip `if TYPE_CHECKING:` blocks and imports inside functions.
- Commit the current set of edges as the allowed table. Mark each edge that runs against
  the target order in `architecture-review.md` with a one-line comment. One such edge today:
  `adapters/native/engine.py` imports `workflows.loader` at module scope.
- Fail on any new edge. When an edge disappears, fail with a message telling the developer
  to delete it from the table.
- Make it a plain pytest, not a new CI job. New jobs need `changes` filters and care with
  required checks.

## Constraints

- `main` is protected. Land changes through PRs only, and **never merge a PR or push to
  `main`**.
- Commits use `type(scope): subject`, and the body explains why. Add no AI attribution,
  trailer or footer of any kind.
- One concern per PR, each under about 400 lines. Keep every public import path working.
- **Never use `git stash`**: the user keeps work in progress there. Never read or edit `.env`.
- Other sessions share the main checkout, so don't switch its branch. Work in worktrees under
  `C:/tmp/`, never under the repo: a worktree nested in the repo loads the repo's `.env`.
- The suppression ratchet fails CI on any new ruff `ignore`, per-file-ignore or mypy
  `ignore_errors`. Fix the code instead of silencing it.

## Validation for each PR

Run this from `<worktree>/agentic-workflows-v2`. It uses the shared venv with `PYTHONPATH`
pointed at the worktree:

```bash
PY=C:/Users/tandf/source/agentic-runtime-platform/.venv/Scripts/python.exe
W=<worktree>; export PYTHONPATH="$W/agentic-workflows-v2;$W;$W/agentic-v2-eval/src" PYTHONIOENCODING=utf-8 PYTHONUTF8=1
$PY -m black --check --target-version py311 <changed files>
$PY -m ruff check agentic_v2/ tests/
$PY -m mypy agentic_v2/engine agentic_v2/contracts agentic_v2/tools/builtin agentic_v2/security agentic_v2/governance --config-file pyproject.toml --follow-imports=skip --disallow-untyped-defs --warn-return-any --no-incremental
$PY scripts/check_suppression_ratchet.py
$PY -m pytest tests/ -q -m "not integration and not slow" --ignore=tests/e2e --ignore=tests/integrations/mcp --timeout=120 --cov=agentic_v2 --cov-report=
$PY -m coverage report --fail-under=80
$PY -m pytest tests/integrations/mcp -q --timeout=120
```

- `tests/integrations/mcp` collides with the installed `mcp` package when collected together
  with the other tests, so run it on its own.
- On Windows, mypy reports `RLIMIT_NPROC` errors in `tools/builtin/code_execution.py`. They
  were there before this work; CI runs mypy on Linux.
- The baseline at a977f6db is 5,367 passed, 0 failed, with 86.53% coverage.
- If a contract under `agentic_v2/contracts/` changes, regenerate the schemas and TypeScript
  types: `python -m scripts.generate_ts_types`, then `npm run generate:types` in `ui/`.

After Tasks 1 and 2, rerun the diagnosis and compare it with `diagnosis-py-after/` in the
review folder:

```bash
node C:/Users/tandf/.claude/skills/archify/bin/archify.mjs code-analysis prepare <worktree> --out <review-folder>/diagnosis-py-task<N> --language py --locale en --config C:/Users/tandf/source/agentic-runtime-platform/.archify/analysis-config.json
```

## Report when done or blocked (under 300 words)

For each task, report:

- branch and PR URL;
- what changed;
- test counts (passed and failed);
- coverage %;
- diagnosis before → after (errors and import-cycle warnings);
- the module count for Task 2;
- anything not done, and why.

Also list blockers to merge, and any `Memory candidates:` lines. Do not write to memory files
yourself.
