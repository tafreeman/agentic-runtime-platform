# Runtime pattern catalog

This page points to the files in `agentic-workflows-v2` that implement each
pattern, so you can read or reuse the real code. It is an implementation map, not
a list of AI design ideas.

A pattern that exists in the library is not automatically active in every
workflow. Check the selected adapter and the workflow definition before you
assume that a pattern is part of an execution path.

## Workflow execution

### Dependency-driven execution

Use a directed acyclic graph (DAG) when your steps have explicit dependencies
and independent steps can run at the same time.

- Graph model: `agentic_v2/engine/dag.py`
- Scheduler: `agentic_v2/engine/dag_executor.py`
- Adapter entry point: `agentic_v2/adapters/native/engine.py`

The scheduler runs ready nodes up to the configured concurrency limit. A
dependency failure is propagated instead of reporting the downstream node as
successful.

### Ordered pipelines

Use a pipeline when the order is more important than maximum concurrency.

- Pipeline types and builder: `agentic_v2/engine/pipeline.py`
- Unified dispatch: `agentic_v2/engine/executor.py`

Pipelines support sequential steps, explicit parallel groups, and conditional
branches, but they do not infer dependencies between arbitrary steps.

### Conditional steps

Use a `when` expression in a workflow to decide whether a step runs.

- Native evaluator: `agentic_v2/engine/expressions.py`
- LangGraph evaluator: `agentic_v2/langchain/expressions.py`
- Authoring rules: [Workflow authoring](WORKFLOW_AUTHORING.md)

The runtime evaluates these expressions with its own restricted expression
parser, so they are not Python `eval` expressions.

### Bounded review loops

`loop_until` repeats a step until its condition passes, and `loop_max` sets a
hard limit on the number of repetitions.

- YAML parsing: `agentic_v2/workflows/loader.py`
- Native execution: `agentic_v2/engine/step.py`
- LangGraph wiring: `agentic_v2/langchain/graph_wiring.py`
- Shipped example:
  `agentic_v2/workflows/definitions/iterative_review.yaml`

Always set a useful completion condition and a small upper bound, because
repetition alone does not guarantee a better result.

## Agents and tools

### Typed agent lifecycle

`BaseAgent[TInput, TOutput]` defines initialization, execution, cancellation,
events, tool calls, and output parsing.

- Base lifecycle: `agentic_v2/agents/base.py`
- Configuration and state: `agentic_v2/agents/config.py`
- Concrete agents: `agentic_v2/agents/coder.py`,
  `reviewer.py`, `architect.py`, and `test_agent.py`

See [Agents](deep-dive-agents.md) for the extension contract.

### Tool binding and calls

`BaseAgent._bind_tools()` selects registered tools allowed by the agent's
configured tier. `_handle_tool_calls()` dispatches requested calls and adds
their results to conversation memory.

- Agent integration: `agentic_v2/agents/base.py`
- Registry and tool metadata: `agentic_v2/tools/`

Registration makes a tool available, but it does not make every call safe. Each
tool implementation still needs input validation, timeouts, and clear failure
results.

### Capability-based assignment

Agents declare capabilities such as code generation, review, testing, and
orchestration, which the orchestrator can score against a subtask.

- Capability types and scoring: `agentic_v2/agents/capabilities.py`
- Assignment and fallback handling: `agentic_v2/agents/orchestrator.py`

That score is only an input to routing, so it is not proof that the chosen agent
can complete the task.

### Task decomposition and delegation

`OrchestratorAgent` can request a structured subtask plan, validate it, select
agents, and run dependency-ready work with bounded parallelism.

- Public orchestrator: `agentic_v2/agents/orchestrator.py`
- Plan models and prompt: `agentic_v2/agents/orchestrator_models.py`
- Deterministic planning helpers:
  `agentic_v2/agents/orchestrator_planning.py`
- Input factories: `agentic_v2/agents/orchestrator_factories.py`

The `agentic orchestrate` CLI command currently reports that dynamic
orchestration is not exposed through the default LangGraph workflow path, so use
the Python API when you test this implementation.

### Conversation memory

`ConversationMemory` stores messages within configurable message and token
limits and can summarize older content.

- Implementation: `agentic_v2/agents/memory.py`

This memory is conversation state for a single agent, and it is separate from
the persisted workflow checkpoints.

## Models and reliability

### Model routing and circuit state

`SmartModelRouter` combines model availability and recorded statistics when it
selects a model. `ModelStats` tracks circuit states so repeatedly failing
models can be skipped temporarily.

- Routing: `agentic_v2/models/smart_router.py`
- Statistics and circuit state: `agentic_v2/models/model_stats.py`

Routing decisions depend on the statistics available to that process or to the
configured store, so they are not a service-level guarantee from the provider.

### Consensus

The engine provides majority voting and repeated-sample consistency helpers for
steps where you want more than one model answer before you act on it.

- Implementation: `agentic_v2/engine/consensus.py`
- Shipped workflow:
  `agentic_v2/workflows/definitions/consensus_review.yaml`

Agreement can reduce isolated variation, but several models can still agree on
the same error. Keep your evidence-based checks outside the vote.

## Evaluation and review

### Agent self-review

`CoderAgent.reflect()` implements an optional review pass through the
`SelfReflectionMixin` contract.

- Contract: `agentic_v2/agents/capabilities.py`
- Coder implementation: `agentic_v2/agents/coder.py`

Because a model generates the self-review, it may repeat the original mistake, so
treat it as one more signal rather than independent verification.

### Workflow and output evaluation

The runtime and `agentic-v2-eval` package provide different evaluation paths.

- Runtime scoring: `agentic_v2/scoring/`
- Evaluation package: `agentic-v2-eval/src/agentic_v2_eval/`
- User guide: [Evaluation framework](architecture-eval.md)

Choose one of these paths explicitly, and record its rubric, model, run count,
and input set together with the result.

## Patterns that are not implemented

The `deep_research.yaml` workflow and the antagonist personas are no longer in
the repository. Tree search, chain-of-verification, adversarial review,
confidence gating, and domain-specific recency rules that appear in old ADRs or
changelog entries are not implemented unless a file listed above implements
them. Recheck the data contract, stopping conditions, provider calls, and tests
before reusing one in a new workflow.
