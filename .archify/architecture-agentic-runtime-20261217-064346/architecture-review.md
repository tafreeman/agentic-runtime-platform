# ARP architecture review: diagnosis findings and proposals

Source: Archify Architecture Diagnosis of `origin/main` 530d2fa1 (Python, 406 files;
TypeScript, 158 files), run 2026-12-17. Fixes are on branch `refactor/import_cycles`
(worktree `C:/tmp/arp-arch-fixes`).

## Fixed on `refactor/import_cycles`

| Finding | Cause | Fix |
|---|---|---|
| **Error:** module-scope import cycle `engine/__init__` → `engine/consensus` → `core/__init__` → `engine.context` | `core/__init__.py` re-exported `ExecutionContext`, `ServiceContainer` and `DAG` from `engine`, so the foundation layer imported the layer above it. No production module used those re-exports; one test did. | Removed the re-exports. `core` no longer imports `engine` at module scope. A test parses every `core/*.py` and fails if a module-scope `engine` import comes back. |
| Warning: `adapters/native/engine.py` → `workflows/runner.py` → `adapters` | The native adapter called input validation and output resolution defined in `WorkflowRunner`'s module, the high-level API that dispatches to the adapter. | Moved those helpers to the new `workflows/workflow_io.py`. The adapter now imports from there. `runner` re-exports the same names, so no existing imports change. |
| Warning: `agents/orchestrator.py` ↔ `agents/orchestrator_factories.py` | The factories module imported `OrchestratorAgent` back so it could register itself on it. | `_register_default_factories(register)` now takes the register function as an argument. |

Diagnosis after the fixes: 0 errors (was 1). Import-cycle warnings fell from 5 to 4, and the
large cycle shrank from 49 to 47 files. All remaining cycles contain only deferred imports,
so they are safe at runtime. They exist because of proposal 2.

## Proposals, in order of value

### 1. One workflow contract for both engines (high value, medium effort)

The same `workflows/definitions/*.yaml` files are parsed by two loaders:

- `workflows/loader.py` produces `WorkflowDefinition` for the native engine.
- `langchain/config.py` produces `WorkflowConfig` for LangGraph.

Each loader has its own input validator, and the two have already drifted:

- The native validator (`workflow_io.validate_workflow_inputs`) accepts `None` for a required input.
- The LangChain validator (`langchain/config.py:360`) rejects `None`.
- The two raise different error types and messages.

This is the pattern behind two earlier bugs:

- Step-output parsing: the LangChain path had its own weaker parser (July 2026).
- Fan-in semantics (ADR-062): on LangGraph, the dependents of a failed step still run, while
  the native engine skips them.

Proposal: one parsed model (`WorkflowDefinition`) and one I/O module (`workflow_io`, started
on this branch) that both engines use. The LangGraph adapter would compile from
`WorkflowDefinition` instead of re-reading the YAML, so the engines would differ only in how
they schedule steps.

Guard it by extending `tests/test_adapter_output_parity.py` so each shipped definition is
validated and resolved through both engines. Fixing `None` handling first is a small,
separate behaviour change.

### 2. Thin package `__init__` files (high value, low to medium effort)

`import agentic_v2.core.errors`, a leaf module of exception classes, loads **901 modules**,
72 of them from `agentic_v2`, including FastAPI. The causes:

- `agentic_v2/__init__.py` eagerly imports `agents`, `engine`, `models` and `tools`.
- `engine/__init__.py` imports `executor`, which imports `tools`.
- `workflows/__init__.py` imports `runner`.

Every submodule import therefore pulls in a whole package. That is why 47 files form a single
dependency cycle, and why modules such as `tools/base.py:81` need deferred imports to avoid
import-time cycles.

Proposal: replace the eager re-exports in `agentic_v2/__init__.py`, `engine/__init__.py` and
`workflows/__init__.py` with PEP 562 module `__getattr__`. Public import paths keep working
and nothing loads until it is used. Add an import-budget test, for example "importing
`agentic_v2.contracts` does not load `fastapi`".

Expected result: the 47-file cycle splits up, cold CLI and test start-up get faster, and the
deferred-import workarounds can be removed one at a time.

### 3. Enforce the layer order (low effort)

The order to aim for is:

`contracts` → `core` → `engine` → `adapters`/`langchain` → `workflows` → `server`/`cli`

The code doesn't fully follow it yet. For example, `adapters/native/engine.py` imports
`workflows.loader` at module scope. Nothing enforces the order, which is how `core → engine`
slipped in. The AST test added on this
branch covers one edge. Generalise it to a ratchet: record today's module-scope imports
between subpackages as the allowed set, and fail on any new one. Either a pytest, or an `import-linter` layers contract in the `lint` job, would make
the next inversion fail CI instead of becoming a cycle.

### 4. Split oversized modules when next touched (low urgency)

- `langchain/graph_wiring.py` has 1,544 lines.
- `tools/llm/model_registry.py` has 1,588 lines.

Split each along the responsibilities it already has. Do this when the file is next changed,
not as a standalone refactor.

### 5. Complexity hotspots worth refactoring when touched

| Function | Size | Suggested change |
|---|---|---|
| `engine/integrity_step.py::_builtin_trajectory_audit` | 51 paths, nesting 6 | Move the deepest block into named checks |
| `engine/expressions.py::ExpressionEvaluator._eval_node` | 48 paths | Replace the `if/elif` on node type with a dispatch table keyed by AST node class |
| `server/execution.py::_run_and_evaluate` | 28 paths, 237 lines | Split the run phase from the evaluate/score phase |
| UI `WorkflowEditorPage` | 86 paths | Extract state into a reducer or hooks |
| UI `LiveRunView` | 79 paths | Extract state into a reducer or hooks |
| UI `RunDetailPanel` | 68 paths | Extract state into a reducer or hooks |

### 6. Low priority

- `tools/llm/local_model.py:674` imports its own CLI (`local_model_cli.main`) for
  `python -m` compatibility. `tools/agents/benchmarks/runner.py` and `runner_commands.py`
  import each other in the same way. Both are 2-file cycles of deferred imports. Remove the
  back-import when either file is touched.
- `tools/llm` is depended on by 52% of modules. It is the shared provider layer, so being a
  hub is expected. Keep its public surface narrow.
