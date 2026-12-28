# Workflow authoring guide

This guide shows you how to write, validate, and run a YAML workflow, which is
a file of steps and the dependencies between them. Each step runs either
deterministic Python or a model-backed agent, and it can read the workflow
inputs and the outputs of earlier steps. The executor starts a step as soon as
its dependencies finish, up to its concurrency limit, so independent steps with
satisfied dependencies can run in parallel.

The built-in workflow definitions live in
`agentic-workflows-v2/agentic_v2/workflows/definitions/*.yaml`. At run time:

1. `WorkflowLoader` parses the YAML and builds the dependency graph.
2. `WorkflowRunner` checks required inputs and allowed `enum` values.
3. The executor schedules steps, conditions, and bounded loops;
   `ExpressionEvaluator` resolves `${...}` references.
4. The runner maps step results to the workflow's declared outputs.

---

## Workflow structure

| Key | Required | Description |
|---|---|---|
| `name` | No | Workflow identifier; defaults to the filename |
| `version` | No | Version string; defaults to `"1.0"` |
| `description` | No | Short explanation |
| `inputs` | No | Input parameter declarations |
| `outputs` | No | Mappings from step results to workflow outputs |
| `steps` | Yes | Non-empty list of executable steps |
| `capabilities` | No | Input and output names, used to match workflows to datasets |
| `evaluation` | No | Inline rubric for scoring workflow quality |
| `experimental` | No | When `true`, `list_workflows()` hides the workflow by default |
| `_templates` | No | YAML anchor definitions for reusable step settings (ignored by the loader) |

`agentic validate` is stricter than the loaders: it also requires `name` here,
and `description` on every step.

The following minimal skeleton contains one input, one step, and one output
declaration:

```yaml
name: my_workflow
description: A short description of what this workflow does
version: "1.0"

inputs:
  topic:
    type: string
    description: The research topic
    required: true

steps:
  - name: step_one
    agent: tier2_coder
    description: Generate code from the topic
    inputs:
      topic: ${inputs.topic}
    outputs:
      code: generated_code

outputs:
  code:
    from: ${steps.step_one.outputs.code}
```

---

## Inputs

Each key under `inputs:` declares a parameter that a caller can supply to the
workflow. Before any step executes, the runner applies the declared default
values and validates the supplied arguments.

```yaml
inputs:
  feature_spec:
    type: string                     # descriptive label
    description: Natural language description of the feature
    required: true                   # default: true

  review_depth:
    type: string
    enum: [quick, standard, deep]    # constrain to allowed values
    default: standard                # applied when the caller omits it

  seed_urls:
    type: array
    required: false
    default: []
```

The `type` field is descriptive metadata, and the runner does not enforce it.
Shipped definitions use `string`, `integer`, `number`, `object`, and `array`,
but runtime validation enforces only required values and `enum` constraints.

## Outputs

Outputs determine what the caller receives after execution finishes, and each
key under `outputs:` maps a workflow-level output name to a `from:` expression,
which is resolved against the step results.

```yaml
outputs:
  review:
    from: ${steps.review_code.outputs.review}

  # Optional outputs resolve to null when the source step was skipped
  summary:
    from: ${steps.generate_summary.outputs.summary}
    optional: true

  # Composite: a map of expressions assembled into one dict
  all_code:
    from:
      backend: ${coalesce(steps.rework.outputs.backend, steps.generate.outputs.backend)}
      frontend: ${steps.generate.outputs.frontend}
```

---

## Steps

Each entry in `steps:` becomes a node in the dependency graph, and the following
configuration fields control what the node runs and when it runs.

| Field | Required | Type | Description |
|---|---|---|---|
| `name` | Yes | string | Unique step identifier within the workflow |
| `agent` | Yes | string | Agent name in `tier{N}_{role}` form, such as `tier2_coder` |
| `description` | No | string | What the step does; model-backed steps receive it as task context |
| `inputs` | No | mapping | Step-local input names mapped to values or `${...}` expressions |
| `outputs` | No | mapping | Step output keys mapped to context variable names |
| `input_contracts` | No | mapping | Validates opted-in step inputs before the step runs |
| `output_contracts` | No | mapping | Validates and normalizes opted-in outputs before the step succeeds |
| `depends_on` | No | list | Steps that must finish first |
| `when` | No | string | Boolean `${...}` expression; the step runs only if it is true |
| `tools` | No | list | Tool allowlist (omit for the tier's default tools) |
| `prompt_file` | No | string | Persona prompt file, relative to `prompts/` |
| `persona` | No | string | Persona id from `config/defaults/personas.yaml`; wins over `prompt_file` (LangGraph engine only) |
| `model_override` | No | string | Pin a model, for example `gemini:gemini-2.5-flash` (LangGraph engine only) |
| `model_params` | No | mapping | `max_tokens` on both engines; `temperature` and `top_p` on LangGraph only |
| `observers` | No | list | Event channels the step reports to: any of `trace`, `websocket`, and `scoring`; omit it for all three |
| `loop_until` | No | string | `${...}` expression; the step re-runs until it is true |
| `loop_max` | No | integer or `${...}` | Maximum loop iterations (default 3) |

Annotated example:

```yaml
steps:
  - name: review_code
    agent: tier3_reviewer                    # tier 3, reviewer role
    description: >-
      Review all generated code for correctness,
      security, and style compliance.
    prompt_file: reviewer.md                 # optional persona override
    tools: [file_read, search_files, code_analyze]  # explicit tool allowlist
    depends_on: [generate_api, generate_frontend]   # wait for both
    when: ${inputs.review_depth} != 'quick'  # conditional execution
    inputs:
      backend: ${steps.generate_api.outputs.api_code}
      frontend: ${steps.generate_frontend.outputs.ui_code}
    outputs:
      review_report: code_review             # stored in context as "code_review"
      suggested_fixes: fixes
```

### Agent names

Agent names follow the `tier{N}_{role}` naming convention, in which the numbered
capability tier determines both the category of model and the maximum number of
output tokens:

| Tier | Behavior | Token limit |
|---|---|---|
| `tier0` | Deterministic Python (no LLM call) | 0 |
| `tier1` | Lightweight LLM | 4,096 |
| `tier2` | Balanced LLM | 8,192 |
| `tier3` | Strong LLM | 16,384 |
| `tier4` | Heavy LLM | 16,384 |
| `tier5` | Maximum capability | 32,768 |

The resolver also recognizes the `tier4_` and `tier5_` prefixes, but no shipped
workflow currently uses either of them.

The role suffix (for example `coder`) selects the persona prompt file at
`agentic_v2/prompts/{role}.md`. When that file does not exist, the loader falls
back to `prompts/default.md`, but no `default.md` ships with the repository, so
the agent then runs with only the engine's inline output-format instructions.

### Typed artifact contracts

Step input and output mappings normally check only the declared names, not the
values behind them. For generated code, you can opt in to content validation by
declaring `input_contracts` and `output_contracts`:

```yaml
steps:
  - name: generate_api
    agent: tier2_coder
    description: >-
      Generate the API. Return backend_code as a non-empty
      relative-path-to-source file map.
    outputs:
      backend_code: backend_code
    output_contracts:
      backend_code:
        kind: code_artifact
        required: true
        aliases: [api_code]  # read only for legacy response/checkpoint compatibility

  - name: review_code
    agent: tier3_reviewer
    depends_on: [generate_api]
    inputs:
      backend: ${coalesce(
        steps.generate_api.outputs.backend_code,
        steps.generate_api.outputs.api_code
        )}
    input_contracts:
      backend:
        kind: code_artifact
        required: true
    outputs:
      review_report: review_report
```

The `code_artifact` contract accepts either a non-empty mapping of safe relative
file paths to non-blank source strings, or one or more complete `FILE`/`ENDFILE`
blocks. It rejects absolute or traversal paths, empty content, placeholders,
refusals, and prose that only refers to code elsewhere. It also rejects a Python
or JSON file that does not parse.

- Use one canonical name in `outputs`. A contract alias is not requested from
  the model; it is promoted only when the canonical value is absent or
  invalid and the alias validates on its own.
- Put the canonical expression first in downstream `coalesce()` calls, because
  `coalesce()` takes the first non-null value and only the contract decides
  whether content is usable.
- Contracts are optional. Without one, an LLM step that leaves out a declared
  output still counts as a success, and later steps receive null.
- Use `kind: non_empty` for a value that is not code, such as a report or a spec.
  It rejects null, blank text, and an empty map or list.
- Use `kind: present` for a result that can truthfully be empty, such as a list of
  findings. It accepts an empty list or map but rejects a missing value.
- Use `kind: label` for a word that a `when`, a `loop_until` or a vote compares, such
  as a status. List the allowed words in `values`; without a list, any one word or id
  passes. Case is ignored, and `{"status": "APPROVED"}` is reduced to `APPROVED`.
- Add a contract to every output and every input that comes from another step.
  `tests/test_workflow_contracts.py` checks this for the shipped workflows.
- Give a step the content it needs as an input, not a file path, and set
  `tools: []` when its inputs are complete. To get that content from a file,
  use a `tier0_parser` step, which returns the file's `source`.
- Set `required: false` on an output the model may leave out. The prompt then
  tells the model to omit the block instead of writing "no changes", which a
  `code_artifact` contract would reject.

When an answer breaks its contract, both engines ask again and tell the model
what was wrong. The native engine uses the step's retry budget, while the
LangChain engine tries the other model candidates and then asks the first
rejected model again, at most twice. If no answer passes, the step fails, and
the run log records why each attempt was rejected.

This inline content contract does not implement the run-scoped path
materialization proposed in
[ADR-034](adr/ADR-034-path-first-workflow-io-contracts.md), and
[ADR-052](adr/ADR-052-typed-step-artifact-contracts.md) records what it does
cover.

---

## Expression language

You use `${...}` expressions to reference inputs and step outputs, to call
`coalesce()`, and to control conditional execution. `ExpressionEvaluator` parses
each expression and rejects anything outside a small allowlist. The rejected
constructs include imports, function calls other than `coalesce()`, attribute
assignment, lambdas, comprehensions, built-in Python functions, and names that
start with `__`.

### References

```yaml
topic: ${inputs.topic}                                   # workflow input
ast: ${steps.parse_code.outputs.ast}                     # step output
status: ${steps.review_code.outputs.review_report.overall_status}   # nested
```

### `coalesce()`

`coalesce()` returns its first non-null argument, which is how a workflow falls
back to an earlier result when a conditional step was skipped:

```yaml
evidence: ${coalesce(
  steps.round3.outputs.evidence,
  steps.round2.outputs.evidence,
  steps.round1.outputs.evidence
  )}
```

When you split an expression over several lines, indent every line after the
first more than its key, including the closing `)}`, because otherwise the file
is not valid YAML.

### Conditions

A `when:` expression decides whether a step runs, and a step whose `when:`
evaluates to `false` is skipped.

```yaml
when: ${inputs.review_depth} != 'quick'
when: ${steps.review_code.outputs.overall_status} not in ['APPROVED', 'APPROVED_WITH_NOTES']
when: ${inputs.max_rounds} >= 2 and not ${steps.audit_round1.outputs.gate_passed}
```

| Category | Operators |
|---|---|
| Comparison | `==`, `!=`, `<`, `<=`, `>`, `>=` |
| Membership | `in`, `not in` |
| Boolean | `and`, `or`, `not` |
| Arithmetic | `+`, `-`, `*`, `/`, `%` |
| Identity | `is`, `is not` |

### Skipped steps

Reading the outputs of a skipped step does not raise an exception. The engine
instead returns a `_NullSafe` sentinel (a placeholder object) that allows deep
attribute chaining, is false in a boolean context, equals `None` in
comparisons, and is ignored by `coalesce()`. So
`${steps.skipped_step.outputs.some_value}` resolves to `None`.

---

## Execution patterns

These are the shapes you build a graph from, and one workflow can use several
of them.

**Sequential.** Chain steps with `depends_on`, so that each step waits for the
previous one.

**Fan-out and fan-in.** Steps that share the same dependency can run in
parallel. A downstream step that lists all of those parallel steps as
dependencies waits until every one of them has finished:

```yaml
steps:
  - name: design
    agent: tier3_architect
    description: Design the system architecture
    inputs:
      spec: ${inputs.feature_spec}
    outputs:
      api_spec: api_design
      components: frontend_components

  # These two run in parallel (both depend only on design)
  - name: generate_api
    agent: tier2_coder
    description: Generate backend API
    depends_on: [design]
    inputs:
      api_spec: ${steps.design.outputs.api_spec}
    outputs:
      api_code: backend_code

  - name: generate_frontend
    agent: tier2_coder
    description: Generate frontend components
    depends_on: [design]
    inputs:
      components: ${steps.design.outputs.components}
    outputs:
      ui_code: frontend_code

  # Fan-in: waits for both
  - name: integrate
    agent: tier2_tester
    description: Generate integration tests
    depends_on: [generate_api, generate_frontend]
    inputs:
      backend: ${steps.generate_api.outputs.api_code}
      frontend: ${steps.generate_frontend.outputs.ui_code}
    outputs:
      tests: integration_tests
```

**Bounded iteration.** `loop_until` runs a step repeatedly until its
condition becomes true or the `loop_max` iteration limit is reached:

```yaml
- name: qa_rework_loop
  agent: tier2_coder
  description: Run tests, review, and rework until passing
  depends_on: [build_verify]
  loop_until: >-
    ${steps.qa_rework_loop.outputs.review_report.overall_status} in ['APPROVED']
    and ${steps.qa_rework_loop.outputs.overall_test_status} in ['PASS']
  loop_max: 2
  outputs:
    review_report: qa_review
    overall_test_status: qa_status
```

**Conditional steps.** A step whose `when:` condition is false receives the
status `SKIPPED`. Its dependent steps still run, and any reference to its
outputs resolves to `None`:

```yaml
- name: developer_rework
  agent: tier2_coder
  description: Rework code from review feedback
  depends_on: [review_code]
  when: ${steps.review_code.outputs.overall_status} not in ['APPROVED', 'APPROVED_WITH_NOTES']
  inputs:
    backend: ${steps.generate_api.outputs.api_code}
    review_report: ${steps.review_code.outputs.raw_response}
  outputs:
    backend_code: reworked_backend
```

**Combined.** Real workflows mix all four. The shipped
`fullstack_generation` workflow runs a sequential design step, fans out into four
parallel generators, fans in to a review, and then runs a conditional rework
pass. A deterministic `tier0_overlay` step (`apply_rework`) merges the reworked
files over the generated ones, and one re-review checks the merged code. The
definition uses `coalesce()` throughout, so it can fall back across alternate
output keys and skipped steps.

---

## Advanced features

### YAML anchors for shared step settings

YAML anchors let you avoid repeating the same configuration across several
steps. Define anchors (`&name`) under `_templates` and merge them into a step
with `<<: *name`. PyYAML resolves the merge before the loader sees the step.

```yaml
_templates:
  retrieval_step: &retrieval_step
    agent: tier2_researcher
    tools: [web_search, http_get, context_store]

steps:
  - <<: *retrieval_step
    name: retrieval_round1
    description: Gather evidence (round 1)
    depends_on: [plan_round1]
    inputs:
      search_plan: ${steps.plan_round1.outputs.search_plan}
    outputs:
      evidence: evidence_round1
```

Each step that merges this anchor inherits the `agent` and `tools` settings, and
it defines its own `name`, `description`, `depends_on`, `inputs`, and `outputs`.

### Inline evaluation rubrics

A workflow can embed a scoring rubric, in which each criterion has a 1-5 rating
scale, a relative weight, and a critical floor, which is a minimum normalized
score. The following excerpt is from the shipped `code_review.yaml`, which
declares four criteria (`correctness_rubric`, `code_quality`, `efficiency`,
`documentation`) whose weights sum to 1.0:

```yaml
evaluation:
  rubric_id: code_review_v1
  scoring_profile: B
  criteria:
    - name: correctness_rubric
      definition: Review output correctness and requirement alignment.
      evidence_required:
        - Requirement-to-review mapping
        - No contradiction with code facts
      scale:
        "1": Major requirement failures
        "3": Minimum acceptable correctness
        "5": Fully correct and robust
      weight: 0.35
      critical_floor: 0.70
      formula_id: zero_one
```

The native loader (`WorkflowLoader`) applies these rules to the evaluation
configuration, but the LangGraph loader and `agentic validate` do not check
them:

- Criterion weights must sum to 1.0 (+/- 0.01).
- `critical_floor` must be in `[0.0, 1.0]`.
- `formula_id` must be a registered normalization formula, such as `zero_one`.

See [Runtime evaluation gates](evaluation/gating.md) for how floors and weights
affect the final evaluation result.

### Model override

A step's capability tier comes from the `tier{N}_` prefix of the agent name. To
pin a specific model for one step on the LangGraph engine, use `model_override`,
which can read an environment variable and fall back to a fixed model. The
native engine ignores this field:

```yaml
- name: review_code
  agent: tier3_reviewer
  model_override: env:REVIEW_MODEL|gemini:gemini-2.5-flash
```

The expected format is `env:ENV_VAR_NAME|provider:model_name`. If the
environment variable is set, the runtime uses its value, and otherwise it uses
the model that follows the `|` separator.

### Tool allowlist

By default a step can use every tool that is registered for its capability tier.
You can restrict that default access with an explicit `tools:` allowlist in the
step configuration:

```yaml
- name: analysis
  agent: tier3_analyst
  tools: [context_store]   # only this tool
```

An empty list (`tools: []`) disables all tools for the step. The
`GET /api/tools` endpoint lists the tool names that a step can allow: `file_read`, `file_write`, `file_list`, `code_analyze`,
`shell_run`, `search_files`, `web_search`, `context_store`, and `http_get`.

### MCP tools

A step can also call a tool from an MCP (Model Context Protocol) server, on either
engine. Install the `mcp` extra, list the server in `.mcp.json` in the folder you run
from, and name the tool as `mcp_<server>_<tool>`:

```json
{
  "servers": {
    "files": {
      "type": "stdio",
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "./data"]
    }
  }
}
```

```yaml
- name: read_notes
  agent: tier2_analyst
  tools: [mcp_files_read_file]
```

A step gets only the MCP tools that it names, and leaving out `tools:` gives it none.
Write a character that is not a letter, digit, hyphen or underscore as `_`.

Two things need approval, and without an approval provider the step fails before any
server starts:

- **Using the server:** the request is named `mcp_server:files` and shows the command or
  the URL. It is asked once per process.
- **Each call:** the request is named after the tool, such as `mcp_files_read_file`.

Register a provider in the code that starts the runtime. This one approves by name:

```python
from agentic_v2.governance import PolicyApprovalProvider, set_approval_provider

set_approval_provider(
    PolicyApprovalProvider(frozenset({"mcp_server:files", "mcp_files_read_file"}))
)
```

The step also fails when the server or the tool cannot be found, because the workflow was
written around it. The [MCP client README](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-workflows-v2/agentic_v2/integrations/mcp/README.md)
covers the configuration file, remote servers and protocol versions.

### Prompt file override

The `prompt_file` field replaces the persona prompt that would otherwise be
derived from the agent role:

```yaml
- name: implement_shared
  agent: tier2_coder
  prompt_file: reviewer.md   # uses prompts/reviewer.md instead of prompts/coder.md
```

### Capabilities

The `capabilities` block lists the names of the workflow's inputs and outputs,
and the evaluation framework uses those names to match the workflow to
compatible datasets:

```yaml
capabilities:
  inputs: [feature_spec, tech_stack]
  outputs: [feature_package, review_report, all_code]
```

---

## Validate and run

```bash
agentic validate <workflow_name>
agentic run <workflow_name> --input params.json
agentic list workflows
```

Run validation before you execute a new or modified definition. It needs the
`langchain` extra, and it checks the following properties:

1. YAML syntax and the top-level mapping.
2. The required `name` and `steps` keys, with at least one step.
3. A `name`, `agent` and `description` on every step, and unique step names.
4. Step names in `depends_on` and in step inputs.
5. Step inputs that name an undeclared output, as a warning. Add `--strict` to
   fail on warnings.
6. Artifact-contract configuration.
7. LangGraph compilation.

It does not check that an agent name has a matching role, that the top-level
`outputs` resolve, or that evaluation weights add up, and it does not find every
dependency cycle. The Python call below does find cycles:

```python
from agentic_v2.workflows.loader import WorkflowLoader
from agentic_v2.workflows.runner import run_workflow

workflow = WorkflowLoader().load("my_workflow")
workflow.dag.validate()   # raises on a missing dependency or a cycle

result = await run_workflow("code_review", code_file="main.py")
```

---

## Worked example: bounded review with conditional rework

This example generates an implementation, reviews it, and reworks the code only
if the first review does not approve it. A second review then checks the
reworked code, and the final step picks the best available code with
`coalesce()`.

```yaml
name: codegen_with_review
description: Generate code with bounded review cycle (max 2 passes)
version: "1.0"

inputs:
  feature_spec:
    type: string
    description: Feature description
    required: true

steps:
  - name: generate
    agent: tier2_coder
    description: Generate code from the feature spec
    inputs:
      spec: ${inputs.feature_spec}
    outputs:
      code: generated_code

  - name: review_pass1
    agent: tier3_reviewer
    description: Review generated code (pass 1)
    depends_on: [generate]
    inputs:
      code: ${steps.generate.outputs.code}
    outputs:
      review_report: review_r1
      suggested_fixes: fixes_r1

  # Runs only if the first review did not approve
  - name: rework
    agent: tier2_coder
    description: Apply fixes from review feedback
    depends_on: [review_pass1]
    when: ${steps.review_pass1.outputs.overall_status} not in ['APPROVED', 'APPROVED_WITH_NOTES']
    inputs:
      code: ${steps.generate.outputs.code}
      review_report: ${steps.review_pass1.outputs.review_report}
      fixes: ${steps.review_pass1.outputs.suggested_fixes}
    outputs:
      code: reworked_code

  # Runs only if rework happened
  - name: review_pass2
    agent: tier3_reviewer
    description: Re-review after rework (pass 2)
    depends_on: [rework]
    when: ${steps.review_pass1.outputs.overall_status} not in ['APPROVED', 'APPROVED_WITH_NOTES']
    inputs:
      code: ${coalesce(steps.rework.outputs.code, steps.generate.outputs.code)}
      previous_review: ${steps.review_pass1.outputs.review_report}
    outputs:
      review_report: review_r2

  # Always runs
  - name: assemble
    agent: tier1_assembler
    description: Assemble the final deliverable from best available code
    depends_on: [review_pass1, review_pass2]
    inputs:
      code: ${coalesce(steps.rework.outputs.code, steps.generate.outputs.code)}
      review: ${coalesce(steps.review_pass2.outputs.review_report, steps.review_pass1.outputs.review_report)}
    outputs:
      package: final_package

outputs:
  package:
    from: ${steps.assemble.outputs.package}
  review_status:
    from: ${coalesce(steps.review_pass2.outputs.review_report, steps.review_pass1.outputs.review_report)}
    optional: true
```

```text
generate -> review_pass1 -+- [APPROVED]     -> assemble
                          +- [NOT APPROVED] -> rework -> review_pass2 -> assemble
```

## Checklist for a new workflow

- [ ] `name` matches the YAML filename (clearer CLI output)
- [ ] Every step has `name`, `agent`, `description`, `inputs`, `outputs`
- [ ] Every `depends_on` target is a valid step name, with no cycles
- [ ] `when:` conditions use valid `${...}` syntax
- [ ] `coalesce()` covers every output a skipped step might have produced
- [ ] Evaluation criterion weights sum to 1.0, if `evaluation:` is present
- [ ] `agentic validate <workflow_name> --strict` passes
