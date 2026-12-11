# Workflow authoring guide

This guide shows how to write, validate, and run a YAML workflow.

A workflow is a YAML file of steps and the dependencies between them. Each step
runs either deterministic Python or a model-backed agent, and can read workflow
inputs and the outputs of earlier steps. The executor starts a step as soon as
its dependencies finish, up to its concurrency limit.

Built-in definitions live in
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

Minimal skeleton:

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

Each key under `inputs:` declares a workflow parameter. The runner applies
defaults and validates supplied values.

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

`type` is descriptive metadata; the runner does not enforce it. Shipped
definitions use `string`, `integer`, `number`, `object`, and `array`. Runtime
validation enforces required values and `enum` constraints only.

## Outputs

Each key under `outputs:` maps a workflow-level output name to a `from:`
expression that resolves against step results.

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

Each entry in `steps:` is a node in the dependency graph.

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
| `model_override` | No | string | Pin a model, for example `gemini:gemini-2.5-flash` |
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

Agent names follow `tier{N}_{role}`. The tier sets the model class and the
output token limit:

| Tier | Behavior | Token limit |
|---|---|---|
| `tier0` | Deterministic Python (no LLM call) | 0 |
| `tier1` | Lightweight LLM | 4,096 |
| `tier2` | Balanced LLM | 8,192 |
| `tier3` | Strong LLM | 16,384 |
| `tier4` | Heavy LLM | 16,384 |
| `tier5` | Maximum capability | 32,768 |

The resolver recognizes `tier4_` and `tier5_`, but no shipped workflow uses
them.

The role suffix (for example `coder`) selects a persona prompt,
`agentic_v2/prompts/{role}.md`. When no such file exists, the loader falls
back to `prompts/default.md`. No `default.md` ships, so the agent then runs
with only the engine's inline output-format instructions.

### Typed artifact contracts

Step input and output mappings normally check names only. For generated code,
opt in to content checks with `input_contracts` and `output_contracts`:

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

`code_artifact` accepts a non-empty mapping of safe relative file paths to
non-blank source strings, or one or more complete `FILE`/`ENDFILE` blocks. It
rejects absolute or traversal paths, empty content, placeholders, refusals,
and reference-only prose.

- Use one canonical name in `outputs`. A contract alias is not requested from
  the model; it is promoted only when the canonical value is absent or
  invalid and the alias validates on its own.
- Put the canonical expression first in downstream `coalesce()` calls. The
  contract, not `coalesce()`, decides whether content is usable.
- Contracts are optional. `code_artifact` is the only supported kind.

This inline content contract does not implement the run-scoped path
materialization proposed in
[ADR-034](adr/ADR-034-path-first-workflow-io-contracts.md). See
[ADR-052](adr/ADR-052-typed-step-artifact-contracts.md) for what it does cover.

---

## Expression language

`${...}` expressions reference inputs and step outputs, call `coalesce()`, and
drive conditions. `ExpressionEvaluator` parses each expression and rejects
anything outside a small allowlist: imports, function calls other than
`coalesce()`, attribute assignment, lambdas, comprehensions, built-in Python
functions, and names that start with `__`.

### References

```yaml
topic: ${inputs.topic}                                   # workflow input
ast: ${steps.parse_code.outputs.ast}                     # step output
status: ${steps.review_code.outputs.review_report.overall_status}   # nested
```

### `coalesce()`

Returns the first non-null argument, which is how a workflow falls back when a
step was skipped:

```yaml
evidence: ${coalesce(
  steps.round3.outputs.evidence,
  steps.round2.outputs.evidence,
  steps.round1.outputs.evidence
)}
```

### Conditions

A step whose `when:` evaluates to `false` is skipped.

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

Reading the outputs of a skipped step does not raise. The engine returns a
`_NullSafe` sentinel that allows deep attribute chaining, is false in boolean
context, equals `None` in comparisons, and is ignored by `coalesce()`. So
`${steps.skipped_step.outputs.some_value}` resolves to `None`.

---

## Execution patterns

**Sequential.** Chain steps with `depends_on`. Each step waits for the previous
one.

**Fan-out and fan-in.** Steps that share a dependency run in parallel. A
downstream step that lists all of them waits for every one:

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

**Bounded iteration.** `loop_until` re-runs a step until the condition is
true or `loop_max` is reached:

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

**Conditional steps.** A step whose `when:` is false gets status `SKIPPED`.
Steps that depend on it still run, and its outputs resolve to `None`:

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

**Combined.** Real workflows mix all four. The shipped `fullstack_generation`
workflow runs a sequential design step, fans out into four parallel
generators, fans in to a review, then runs a conditional rework pass. A
deterministic `tier0_overlay` step (`apply_rework`) merges the reworked files
over the generated ones, and one re-review checks the merged code. It uses
`coalesce()` throughout to fall back across alternate output keys and skipped
steps.

---

## Advanced features

### YAML anchors for shared step settings

Define anchors (`&name`) under `_templates` and merge them with `<<: *name`.
PyYAML resolves the merge before the loader sees the step.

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

Each step inherits `agent` and `tools` and defines its own `name`,
`description`, `depends_on`, `inputs`, and `outputs`.

### Inline evaluation rubrics

A workflow can embed a scoring rubric. Each criterion has a 1-5 scale, a
weight, and a critical floor. This excerpt is from the shipped
`code_review.yaml`, which declares four criteria (`correctness_rubric`,
`code_quality`, `efficiency`, `documentation`) whose weights sum to 1.0:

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

Rules:

- Criterion weights must sum to 1.0 (+/- 0.01).
- `critical_floor` must be in `[0.0, 1.0]`.
- `formula_id` must be a registered normalization formula, such as `zero_one`.

See [Runtime evaluation gates](evaluation/gating.md) for how floors and weights
affect the result.

### Model override

The step's tier comes from the `tier{N}_` prefix. To pin a model for one step,
use `model_override`. It can read an environment variable and fall back to a
fixed model:

```yaml
- name: review_code
  agent: tier3_reviewer
  model_override: env:REVIEW_MODEL|gemini:gemini-2.5-flash
```

The format is `env:ENV_VAR_NAME|provider:model_name`. If the variable is set,
its value is used; otherwise the model after `|` is used.

### Tool allowlist

By default a step can use every tool registered for its tier. Restrict it with
`tools:`:

```yaml
- name: analysis
  agent: tier3_analyst
  tools: [context_store]   # only this tool
```

`tools: []` disables all tools. `GET /api/tools` lists the tool names a step
can allow: `file_read`, `file_write`, `file_list`, `code_analyze`,
`shell_run`, `search_files`, `web_search`, `context_store`, and `http_get`.

### Prompt file override

`prompt_file` replaces the persona prompt derived from the agent role:

```yaml
- name: implement_shared
  agent: tier2_coder
  prompt_file: reviewer.md   # uses prompts/reviewer.md instead of prompts/coder.md
```

### Capabilities

The `capabilities` block lists the workflow's input and output names. The
evaluation framework uses it to match workflows to compatible datasets:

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

Validation checks:

1. YAML syntax and the top-level mapping.
2. At least one executable step, for a non-experimental workflow.
3. Step names and resolvable agents.
4. Dependency names and dependency cycles.
5. Artifact-contract configuration.
6. Evaluation weights, floors, and normalization formula names.

From Python:

```python
from agentic_v2.workflows.loader import WorkflowLoader
from agentic_v2.workflows.runner import run_workflow

workflow = WorkflowLoader().load("my_workflow")
workflow.dag.validate()   # raises on structural errors

result = await run_workflow("code_review", code_file="main.py")
```

---

## Worked example: bounded review with conditional rework

Generate code, review it, rework only if the review does not approve, then
re-review. The final step picks the best available code with `coalesce()`.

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
- [ ] `agentic validate <workflow_name>` passes
