---
title: First workflow
description: Create, validate, and run a small YAML workflow without a model provider.
tags:
  - getting-started
  - workflow
---

# First workflow

You will write a two-step workflow that runs without a model, validate it, and
run it on both execution engines. It uses the same tier-0 agents as the
repository's deterministic smoke test, so you can focus on the YAML contract
instead of provider setup.

## 1. Create the definition

Save this file as `my-first-workflow.yaml` in the repository root:

```yaml
name: my_first_workflow
description: Process text and count the result
version: "1.0"

inputs:
  input_text:
    type: string
    description: Text to process
    required: true

outputs:
  processed_text:
    from: ${steps.process.outputs.result}
  character_count:
    from: ${steps.count.outputs.count}

steps:
  - name: process
    agent: tier0_process
    description: Process the input text
    inputs:
      text: ${inputs.input_text}
    outputs:
      result: processed_text

  - name: count
    agent: tier0_counter
    description: Count characters in the processed text
    depends_on: [process]
    inputs:
      text: ${steps.process.outputs.result}
    outputs:
      count: count_value
```

Each top-level section of the definition has a distinct job:

| Section | Meaning |
|---|---|
| `name`, `description`, `version` | Workflow identity and human-readable context |
| `inputs` | Values callers may or must supply |
| `outputs` | Values returned from the completed workflow |
| `steps` | Work to execute and the dependencies between steps |

Each step has a unique `name` and an `agent`, and `depends_on` creates a graph
edge, so here `count` cannot run until `process` succeeds.

Expressions connect the values that flow between the workflow and its steps:

- `${inputs.input_text}` reads a workflow input.
- `${steps.process.outputs.result}` reads an earlier step output.
- top-level `outputs` select the values returned in `final_output`.

The mapping under a step's `outputs` declares the public output name on the
left and its internal context alias on the right, and downstream expressions
always use the public name.

## 2. Validate

Validate the file before you run it, so structural mistakes show up without
running any step:

```bash
agentic validate ./my-first-workflow.yaml --verbose
```

Validation runs in two stages, a structural lint and then a LangGraph
compilation, and between them they check:

- YAML syntax
- required workflow and step fields
- duplicate step names
- references to missing steps in `depends_on` and step inputs
- LangGraph compilation

Validation does not detect every dependency cycle, so a native run can still
fail with `Cycle detected in DAG`. The compilation check requires the `langchain` extra
even if you later run with `--adapter native`, because validation always
compiles the graph through LangGraph. A valid file prints this line:

```text
OK Workflow 'my_first_workflow' is valid!
```

## 3. Create an input file

The workflow declares `input_text` as required, so put that value in a JSON
file that you pass to the run command.

Bash:

```bash
printf '{"input_text":"hello"}\n' > /tmp/my-first-input.json
```

PowerShell:

```powershell
'{"input_text":"hello"}' |
  Set-Content -Encoding ascii .\my-first-input.json
```

## 4. Run

Bash:

```bash
AGENTIC_NO_LLM=1 agentic run ./my-first-workflow.yaml \
  --input /tmp/my-first-input.json \
  --verbose
```

PowerShell:

```powershell
$env:AGENTIC_NO_LLM = "1"
agentic run .\my-first-workflow.yaml `
  --input .\my-first-input.json `
  --verbose
```

The `AGENTIC_NO_LLM=1` setting keeps the run free of any provider call, and a
successful run prints this status line:

```text
Status: SUCCESS
```

The resolved output should contain the processed text and its character
count. To inspect the result as JSON, write the run summary to a file with
`--output`, which records the status, outputs and per-step results:

```bash
agentic run ./my-first-workflow.yaml \
  --input /tmp/my-first-input.json \
  --output my-first-result.json
```

## 5. Run through the native engine

`agentic run` uses the LangGraph adapter by default, so select the native
engine explicitly to compare them:

```bash
agentic run ./my-first-workflow.yaml \
  --input /tmp/my-first-input.json \
  --adapter native
```

Both adapters should return the same output for this workflow, because tier-0
agents run deterministic Python handlers on both engines.

## 6. Add a parallel branch

Steps whose dependencies are all satisfied can run at the same time, which is
how a workflow fans out work. To try it, add this step after `count`:

```yaml
  - name: second_count
    agent: tier0_counter
    description: Independently count the original input
    inputs:
      text: ${inputs.input_text}
    outputs:
      count: original_count
```

`second_count` has no dependency, so it can run at the same time as
`process`. Next, add its result to the top-level outputs:

```yaml
outputs:
  processed_text:
    from: ${steps.process.outputs.result}
  character_count:
    from: ${steps.count.outputs.count}
  original_character_count:
    from: ${steps.second_count.outputs.count}
```

Validate again after every change to the graph. Validation catches an unknown
step in `depends_on` or a step input, but it does not check the top-level
`outputs` block, where a wrong name resolves to `None` in a run that still
reports success.

```bash
agentic validate ./my-first-workflow.yaml --verbose
```

## Common errors

### Input is missing

`agentic validate` does not read your input file, so a missing input shows up
only at run time. If the input JSON omits `input_text`, `agentic run` rejects
it with an input-validation error before any step executes, and you fix it by
comparing the file with the top-level `inputs` block.

### Dependency name is wrong

`depends_on` uses step names, not agent names, so a dependency such as
`depends_on: [tier0_process]` is invalid unless a step is actually named
`tier0_process`.

### Output cannot be resolved

An unresolved output usually means one of three names does not match, so check
each of them:

1. the producer step name
2. the step's public output name
3. the top-level `from` expression

An expression for this file must use
`${steps.process.outputs.result}`, not the internal alias
`processed_text`.

### LLM-backed step returns placeholder text

Tier-1 and higher agents call a model, and under `AGENTIC_NO_LLM=1` they
receive fixed placeholder text that may not satisfy JSON or typed-artifact
contracts. Use tier-0 steps while you learn the graph, then configure a real
provider before you test model-dependent output.

## Next

- [Workflow authoring](../WORKFLOW_AUTHORING.md)
- [Workflow reference](../workflows/index.md)
- [Pattern catalog](../PATTERN_CATALOG.md)
- [CLI reference](../cli-reference.md)
