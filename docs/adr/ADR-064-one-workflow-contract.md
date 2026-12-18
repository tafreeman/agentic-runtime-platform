# ADR-064: One Workflow Contract for Both Engines

**Status:** Proposed

- **Date:** 2026-12-18
- **Related:** ADR-001 (dual execution engine), ADR-020 (adapter eager validation),
  ADR-062 (LangGraph join-once semantics), ADR-034 (path-first workflow I/O contracts)

## Context

Both engines run the same `agentic_v2/workflows/definitions/*.yaml`, but each
reads and parses the files with its own loader:

- `workflows/loader.py` (`WorkflowLoader`) builds `WorkflowDefinition` for the
  native engine.
- `langchain/config.py` (`load_workflow_config`) builds `WorkflowConfig` for the
  LangGraph engine.

Each loader encodes the contract (what a valid workflow and a valid set of inputs
are) separately, and the two copies drift. Input validation had drifted: the
native engine accepted `None` for a required input and LangGraph rejected it, and
the two raised different exceptions with different messages. The July 2026
step-output parser bug and ADR-062, where LangGraph fan-in ran the dependents of
a failed step, came from the same duplication. The first step was one input
validator, `workflows.workflow_io.validate_workflow_inputs`, typed against a
structural protocol so it accepts either model, plus a parity test that runs
both engines' validation on every shipped definition.

Field by field, the two models compare as follows:

| Concern | Native `WorkflowDefinition` | LangGraph `WorkflowConfig` |
|---|---|---|
| `name`, `description`, `version`, `experimental` | same | same |
| `inputs` | `WorkflowInput` | `InputConfig`: the same six fields, parsed by a duplicate of the same code |
| `outputs` | `WorkflowOutput` (`from_expr` required) | `OutputConfig` (`from_expr` defaults to `""`): parsed by duplicate code |
| `capabilities` | `WorkflowCapabilities(inputs, outputs)` | `dict[str, list[str]]`: any key, values coerced to `str` |
| `evaluation` | strict: validates weights, derives weights from criteria, checks formula ids and scales | lax: takes `weights` as written, keeps only criteria that have a name |
| Steps | `dag: DAG` of executable `StepDefinition`s: agents resolved to callables, `when` compiled to closures | `steps: list[StepConfig]`: raw expression strings plus LangGraph-only fields (`tools`, `prompt_file`, `model_override`, `persona`, `observers`, `model_params`, input and output contracts) |
| Structural checks | DAG cycle and missing-dependency checks; placeholder DAG for experimental definitions | unknown step references, undeclared output references, contract bindings, `depends_on`, `model_params` and `observers` shape |
| YAML read | own `yaml.safe_load`, per-loader cache | own `yaml.safe_load`, `lru_cache` |

Giving LangGraph its parsed workflow from the native loader (one YAML read, one
parse) cannot be done in one small change without changing how graphs compile.
The graph compiler reads `StepConfig` fields that `StepDefinition` does not
have, and `StepDefinition` carries compiled closures the compiler cannot use.
The two `evaluation` parsers also disagree on what they accept, so sharing one
changes which YAML loads on one engine or the other.

## Decision (proposed)

**One parse of the workflow-level contract, and one execution model per engine.**

1. A module below both engines owns the workflow-level contract: the YAML read,
   `name`, `description`, `version`, `experimental`, `inputs`, `outputs`,
   `capabilities`, `evaluation`, input validation, the raw step mappings, and
   the structural checks both engines need. It is a top-level module,
   `agentic_v2/workflow_contract.py`, beside `artifact_contracts.py` and
   `step_references.py`, which both loaders already share. It cannot live in
   `workflows/` because `langchain` sits below `workflows` in the layer order.
2. Each engine keeps its own step model and builds it from that parsed contract:
   the native engine builds its `DAG` of `StepDefinition`s, and LangGraph builds
   its `StepConfig`s. Graph compilation does not change.
3. `WorkflowDefinition`, `WorkflowConfig`, `WorkflowLoader.load` and
   `load_workflow_config` keep their names and signatures during the migration.
   Moved names stay importable from their old modules.
4. The input-validation parity test in `tests/test_adapter_output_parity.py`
   stays as the guard. Each step extends it to the part of the contract that
   step unifies.

### Migration steps

Each step is one PR of about 400 lines and changes no behaviour unless it says
so.

1. **Inputs and outputs.** One `WorkflowInput` and `WorkflowOutput` pair, one
   parser for the `inputs` and `outputs` blocks, and the input validator, all in
   `workflow_contract.py`. `InputConfig` and `OutputConfig` become aliases.
   `workflow_io` re-exports the validator. LangGraph then imports it at module
   scope, which removes the deferred import and the lazy re-export that the
   shared validator needs today.
2. **Capabilities and evaluation.** One parser for each. This step changes
   behaviour: LangGraph adopts the native engine's strict `evaluation` rules, so
   YAML that only LangGraph accepted today is rejected at load. Shipped
   definitions must pass first; the PR lists anything it rejects. Consumers of
   `WorkflowConfig.capabilities` as a `dict` get an adapter or move to the
   dataclass.
3. **One YAML read.** `workflow_contract` reads and caches the document once,
   and both loaders build from the cached parse. One cache replaces two, so
   `clear_cache` and `lru_cache` users move to it.
4. **Structural step checks.** Both engines run the same step-reference and
   dependency checks, so they reject the same broken definitions. The parity
   test gains invalid-definition cases.

When step 4 lands, the only parsing left in each engine is building its own step
model.

## Alternatives considered

- **LangGraph consumes `WorkflowDefinition`.** Rejected: `StepDefinition` lacks
  the LangGraph step fields and carries compiled closures, so graph compilation
  would change.
- **The native engine consumes `WorkflowConfig`.** Rejected for the same reason
  in reverse: the native engine needs resolved agents and compiled conditions.
- **Keep two loaders and rely on parity tests.** Rejected as the end state:
  parity tests catch drift only in the cases they enumerate. They stay as the
  guard while the migration runs.
- **Pydantic models for the contract.** Deferred: ADR-014's Pydantic contracts
  are the event wire format, with generated schemas and TypeScript. Workflow
  definitions are not on the wire, and moving them there adds a drift surface
  without fixing the duplication.

## Consequences

- The workflow contract has one owner. A rule change lands in one place and
  both engines pick it up.
- `workflow_contract.py` is a new top-level module that both engines depend on.
  It must stay engine-free: no imports from `engine`, `adapters`, `langchain`
  or `workflows`.
- Step 2 can reject YAML that LangGraph accepts today. That is a deliberate,
  announced behaviour change, not a side effect.
- Until step 3 lands, each engine still reads the YAML itself, and the
  parity test is the only check that the two parses agree.
