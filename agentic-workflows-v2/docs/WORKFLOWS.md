# Built-in workflows

The runtime loads its built-in workflow definitions from
`agentic_v2/workflows/definitions/`, where each definition is a YAML file that
declares inputs, steps, dependencies, conditions, loops, and outputs. The table lists
the inputs each one accepts, and the repository-level
[workflow reference](../../docs/workflows/index.md) explains every definition in more
detail.

## Definitions

| Workflow | Purpose | Inputs |
| --- | --- | --- |
| `app_improvement_review` | Analyze an existing app through six independent lenses, challenge the evidence, score it, and build a prioritized improvement or redesign roadmap | `app_path`, `app_context`, `improvement_goal`, `change_appetite`, `score_weights` |
| `bug_resolution` | Move from a bug report through diagnosis, a proposed fix, regression checks, and a report | `bug_report`, `code_file`, `resolution_depth` |
| `code_review` | Run several reviews of one file and combine the results | `code_file`, `review_depth` |
| `conditional_branching` | Select quick, thorough, security, and deployment checks with `when:` conditions | `feature_spec`, `review_depth`, `target_env` |
| `consensus_review` | Collect three independent verdicts and require a configurable level of agreement | `code_file`, `min_agreement` |
| `fullstack_generation` | Generate API, frontend, migration, and test artifacts in parallel, then review and package them | `feature_spec`, `tech_stack` |
| `iterative_review` | Repeat review and rework up to a configured limit | `feature_spec`, `max_review_rounds` |
| `plan_tribunal` | Have five persona judges research proposed plans and alternatives, vote on a first candidate, rule on it, then synthesize a ranked report. Per-role models (`TRIBUNAL_MODEL_<ROLE>`) need the langchain adapter | `plan_paths`, `grounding_paths`, `focus`, `min_agreement` |
| `test_deterministic` | Check the executor with two tier-0 agents and placeholder output in no-LLM mode | `input_text` |
| `test_workflow` | Provide a zero-input placeholder fixture for server and evaluation tests | `input_text` is optional |

## Validate and run

Validate the definition and review its execution plan with `--dry-run` before you run
it with real input. Use an activated development environment:

```powershell
agentic validate code_review
agentic run code_review --dry-run
agentic run code_review --input .\input.json --output .\result.json
```

`--input` accepts a path to a JSON file, and a named workflow uses the
`langchain` adapter unless you supply `--adapter native`.

## Add a workflow

1. Add a YAML file to `agentic_v2/workflows/definitions/`.
2. Declare the public inputs and outputs.
3. Give every step a stable name and explicit dependencies.
4. Keep `when:` expressions and loop limits small enough to review easily.
5. Run `agentic validate <workflow-name>` to check that the file loads and compiles.
6. Add loader tests and behavior tests under `tests/`.
7. Update this table and `../../docs/workflows/index.md` so readers can find it.

See [Workflow Authoring](../../docs/WORKFLOW_AUTHORING.md) for the supported
schema and expression syntax.
