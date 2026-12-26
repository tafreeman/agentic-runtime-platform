---
title: Evaluation datasets
description: Load benchmark tasks and browse repository or local datasets through the server.
tags:
  - evaluation
---

# Evaluation datasets

Evaluation needs input tasks, and the repository gives you two ways to reach
them, one for Python evaluation code and one for the dashboard:

- `agentic_v2_eval.datasets` loads benchmark tasks for Python evaluation code.
- The runtime server lists and pages through repository and local datasets for
  the dashboard.

Neither interface executes a workflow or scores a result by itself, so you
pair them with a runner or with the server's evaluation settings.

## Benchmark API

The evaluation package exposes these benchmark identifiers:

| ID | Source type | Main use |
| --- | --- | --- |
| `swe-bench` | Hugging Face | Repository issue resolution |
| `swe-bench-verified` | Hugging Face | Human-validated SWE-bench subset |
| `swe-bench-lite` | Hugging Face | Smaller SWE-bench subset |
| `humaneval` | Hugging Face | Python function generation |
| `humaneval-plus` | Hugging Face | HumanEval with additional tests |
| `mbpp` | Hugging Face | Basic Python problems |
| `mbpp-sanitized` | Hugging Face | Cleaned MBPP subset |
| `codeclash` | GitHub | Multi-file development tasks |
| `custom-local` | Local files | Repository-defined tasks |

The registry is defined in `tools/agents/benchmarks/datasets.py`, so query it at
runtime instead of copying dataset sizes or URLs into application code, where
they would go stale when the registry changes:

```python
from agentic_v2_eval.datasets import (
    get_benchmark_definition,
    list_benchmarks,
    load_benchmark,
)

print(list_benchmarks())
definition = get_benchmark_definition("humaneval")
print(definition.source_url if definition else "not found")

tasks = load_benchmark("humaneval", limit=5, language="python")
for task in tasks:
    print(task.task_id, task.prompt[:80])
```

`load_benchmark()` accepts:

| Argument | Default | Meaning |
| --- | --- | --- |
| `benchmark_id` | required | Registry identifier |
| `limit` | `None` | Maximum tasks to load |
| `language` | `None` | Filter loaded tasks by language |
| `difficulty` | `None` | Filter loaded tasks by difficulty |
| `force_refresh` | `False` | Bypass the loader's existing cache |

The loader applies `limit` first and the `language` and `difficulty` filters
after it, so `limit=5, language="python"` can return fewer than five tasks.
When you need an exact count, load more tasks than you need and slice the
filtered list yourself.

Benchmark loading needs the repository's `agentic-runtime-tools` package and can
need network access. The evaluation package declares `agentic-runtime-tools` as a
dependency, but it only imports it when you call a dataset function.

Treat benchmark licenses, prompts, tests and upstream revisions as part of the
evaluation evidence, because a change to any of them changes what a score
means. Record the benchmark ID, the source revision when available, the filters
and the sample count with any published result.

## Local dataset format

The runtime server accepts a local dataset file that holds either a top-level
JSON list or a JSON object containing one of these list fields:

- `tasks`
- `samples`
- `items`

Example:

```json
{
  "samples": [
    {
      "id": "sum-001",
      "input": {
        "feature_spec": "Return the sum of two integers"
      },
      "expected_output": "A tested implementation that returns a + b"
    }
  ]
}
```

The keys under `input` must match the inputs that the selected workflow
declares. A record can carry more metadata than this example, but evaluation
code should not assume that optional fields exist in every record.

The server looks for local JSON files in the folders below and skips any that do
not exist. In a fresh checkout, only the first one, the test fixtures folder,
exists.

- `agentic-workflows-v2/tests/fixtures/datasets/`
- `agentic-workflows-v2/evaluation/datasets/`
- `tools/agents/benchmarks/gold_standards/`

The server also reads `datasets/<tenant>/` at the repository root for the
request's tenant, and a request with no OIDC tenant claim and no `X-Tenant-ID`
header uses the `default` tenant. Only the `default` tenant also sees the three folders
above, so every other tenant sees only its own datasets.

## Server API

The dashboard uses these routes:

| Method | Route | Purpose |
| --- | --- | --- |
| `GET` | `/api/eval/datasets` | List repository datasets, local datasets, and configured evaluation sets |
| `GET` | `/api/workflows/{workflow_name}/preview-dataset-inputs` | Preview how one sample maps to workflow inputs |
| `GET` | `/api/eval/datasets/{source}/{dataset_id}/samples` | Return a page of sample summaries |
| `GET` | `/api/eval/datasets/{source}/{dataset_id}/samples/{sample_index}` | Return one sample |

The source is normally `repository` or `local`, and the UI URL-encodes dataset
IDs in the path-based routes, so a client of your own should do the same.

The older query-based sample routes are deprecated and now answer with a
`302` redirect to the path-based routes, so new clients should call the routes
in the table directly.

The [REST endpoints](../api-contracts-runtime.md) page has the complete route
map and the authentication behavior for each route.

## Workflow compatibility

When `/api/eval/datasets` receives a `workflow` filter, the server compares
the workflow's required inputs with the first sample of each dataset only. The
filter also needs the LangChain extras, and the route returns `501` without
them. It helps you find candidate datasets, but it does not validate every
row, so a dataset that passes the filter can still fail partway through a run.

Before a long evaluation, work through these steps to catch those rows before
they cost you a run:

1. Load the intended workflow.
2. Inspect at least one complete dataset sample.
3. Validate every required workflow input across all selected rows.
4. Record skipped or malformed rows.
5. Keep the dataset revision and evaluation configuration with the results.

## Safety

Treat benchmark tasks and local datasets as untrusted input, because they can
contain code, instructions, URLs or text written to change model behavior.

- Do not execute generated code outside an appropriate sandbox.
- Do not put credentials in dataset files.
- Review licensing before redistributing dataset content.
- Restrict network and file access for workflows that process external tasks.
- Do not treat a benchmark score as evidence for an unrelated production use.
