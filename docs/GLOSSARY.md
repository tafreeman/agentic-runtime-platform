# Glossary

This page defines the terms used in the repository and points to the code
behind each one. Source paths are relative to `agentic-workflows-v2/` unless
stated otherwise.

## Workflow runtime

**Adapter**

An implementation of the runtime execution interface, which you select with
`--adapter`. The CLI supports:

- `langchain`, which compiles a workflow to LangGraph and is the default for
  named YAML workflows
- `native`, which runs the repository's dependency-light DAG executor

See `agentic_v2/adapters/`.

**Agent**

The function or model-backed worker that executes one workflow step, which the
step names in its `agent:` field.

See `agentic_v2/engine/agent_resolver.py`.

**Agent tier**

A number from 0 through 5 used to select model capacity, output limits, and
available tools. Tier 0 means no model, and the six tier-0 agents in the resolver's
registry (`tier0_parser`, `tier0_process`, `tier0_counter`, `tier0_consensus`,
`tier0_overlay` and `tier0_integrity`) run deterministic Python functions. A
`tier0_` name outside that registry resolves to a model-backed step on the native
engine and does nothing on the default LangChain engine, so check the name against
the list.

**Checkpoint**

Saved workflow state that a compatible execution engine can use to resume work.
Checkpoint support is an optional engine capability, not a guarantee for every
adapter.

See `agentic_v2/core/protocols.py`.

**Condition**

A `when:` expression on a workflow step, which runs only when the expression
resolves to true. A skipped step has no usable output, so downstream mappings
should use `coalesce()` when they also accept another source.

**DAG**

A directed acyclic graph, meaning a set of linked steps with no loops back.
Workflow steps are the graph nodes and `depends_on` values are the edges, and
the runtime rejects missing dependencies and cycles.

See `agentic_v2/engine/dag.py`.

**Execution context**

The state for one workflow run, which holds the workflow inputs, step results,
services, and lifecycle events.

See `agentic_v2/engine/context.py`.

**Expression**

A value inside `${...}` that can read inputs, step outputs, and context values.
Expressions support a restricted set of comparisons, boolean operations,
arithmetic, collection literals, and `coalesce()`, and they reject imports and
arbitrary function calls.

See `agentic_v2/engine/expressions.py`.

**Fan-out / fan-in**

A dependency shape where several independent steps run after the same parent,
then a later step waits for all of them.

**Loop**

Bounded repetition of one step. `loop_until:` defines the stop condition and
`loop_max:` limits how many times the step can run.

**Step**

One unit of work in a workflow. A YAML step has a name and agent, and may
declare dependencies, inputs, outputs, conditions, artifact contracts, tools,
and a bounded loop.

**Workflow**

A YAML file that declares inputs, steps, dependencies, and outputs, with the
built-in definitions in `agentic_v2/workflows/definitions/`.

See [Workflow authoring](WORKFLOW_AUTHORING.md).

## Contracts and artifacts

**Artifact contract**

Optional validation attached to a step input or output. The current
`code_artifact` contract accepts source code as a non-empty relative-path map
or as complete `FILE`/`ENDFILE` blocks. It rejects unsafe paths, empty content,
placeholder-only output, and Python or JSON files that do not parse. The
`non_empty` contract accepts any value with content, `present` also accepts an
empty list or map, and `label` accepts one word from a declared list.

See `agentic_v2/artifact_contracts.py`.

**Contract**

A typed boundary model shared by runtime components, and most public contracts
use Pydantic models under `agentic_v2/contracts/`.

**Protocol**

A Python structural interface, which a class satisfies by providing the
required methods and properties. It does not need to inherit from the protocol.

See `agentic_v2/core/protocols.py`.

**Run record**

The JSON representation of a completed workflow run, used by the dashboard,
comparison, and offline evaluation routes.

See `agentic_v2/workflows/run_logger.py`.

## Models and tools

**Fallback chain**

An ordered list of model identifiers. When a model is unavailable or a call
fails in a retryable way, the router can try the next configured model.

**Model provider**

A service or local runtime that accepts model requests. The repository has
backends for both kinds, and whether one is available depends on installed
extras, credentials, and reachable endpoints.

See [Configuration](configuration.md).

**Model tier**

See **Agent tier**.

**Tool**

A named operation an agent can call, such as reading a file or making an HTTP
request. The runtime filters tools by tier and by a step's `tools:` allowlist,
and an empty allowlist disables tools for that step.

See `agentic_v2/tools/` and `agentic_v2/engine/tool_execution.py`.

**Tool approval**

A policy decision applied before a tool with side effects runs, where the
outcome depends on the configured policy and provider.

## Retrieval

ARP ships no retrieval (RAG) package or command. The `agentic_v2.rag` package
and its terms (chunking, embeddings, BM25, hybrid retrieval, vector stores) were
removed by [ADR-057](adr/ADR-057-remove-rag-package.md), and the standalone
[groundkit](https://github.com/tafreeman/groundkit) repository is the
successor.

## Evaluation

**Criterion**

One named part of a rubric, with a weight and scoring guidance.

**Dataset**

Input cases and expected values used by an evaluation runner.

**Evaluator**

Code that scores a result. The `agentic-v2-eval` package registers four
evaluators: `LLMEvaluator` (model-backed judge), `PatternEvaluator`,
`QualityEvaluator` and `StandardEvaluator`.

**LLM judge**

A model-backed evaluator that scores output against explicit criteria. Its
score is evidence from that judge configuration, not a human verdict.

**Rubric**

A set of weighted criteria used to score output. In runtime scoring the resolved
weights must sum to 1.0, give or take 0.01, or scoring raises an error, while
the `agentic-v2-eval` `Scorer` divides by the total weight instead.

**Runner**

Code that applies an evaluator to one or more dataset cases and collects the
results.

See [Evaluation framework](architecture-eval.md).

## Operations

**No-LLM mode**

A development mode, enabled with `AGENTIC_NO_LLM=1`, in which supported
model-client paths return deterministic placeholder text. It is useful for
interface tests, but it does not make every subsystem deterministic.

See [No-LLM development mode](NO_LLM_MODE.md).

**OpenTelemetry (OTEL)**

The tracing standard used by the optional runtime instrumentation, which is
disabled unless you configure it.

**Readiness check**

An endpoint that reports whether the server is ready to accept work, which in
this repository is `GET /api/health/ready`.

**Smoke test**

A small check that confirms a basic path works. `test_deterministic` is the
recommended provider-free workflow smoke test.
