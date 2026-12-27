---
title: Evaluation runners
description: Run evaluator functions in batches, streams, or bounded async streams.
tags:
  - evaluation
---

# Evaluation runners

An evaluation runner applies a function you supply to a collection of test
cases, so you do not have to write the loop, progress reporting and error
handling each time. Runners do not choose a rubric or decide whether a score
passes, which stays the job of your evaluator function and of the
[runtime evaluation gates](gating.md).

## Choose a runner

| Runner | Evaluator type | Result delivery | Concurrency |
| --- | --- | --- | --- |
| `BatchRunner` | Synchronous | One `BatchResult` after all cases | Sequential |
| `StreamingRunner` | Synchronous | Callback or iterator as cases finish | Sequential |
| `AsyncStreamingRunner` | Synchronous or asynchronous | Async iterator as cases finish | Bounded; default `5` |

`BatchRunner` and `StreamingRunner` are exported from
`agentic_v2_eval.runners`, but `AsyncStreamingRunner` is not, so you import it
directly from `agentic_v2_eval.runners.streaming`.

## Batch runner

```python
from agentic_v2_eval.runners import BatchRunner

cases = [
    {"actual": "A", "expected": "A"},
    {"actual": "B", "expected": "C"},
]

def evaluate_case(case: dict[str, str]) -> dict[str, bool]:
    return {"matches": case["actual"] == case["expected"]}

runner = BatchRunner(
    evaluator=evaluate_case,
    on_progress=lambda current, total: print(f"{current}/{total}"),
)
batch = runner.run(cases)

print(batch.results)
print(batch.errors)
print(batch.success_rate)
```

`BatchResult` contains:

| Field | Meaning |
| --- | --- |
| `results` | Successful evaluator return values |
| `errors` | `(case_index, exception)` pairs |
| `total` | Submitted cases |
| `successful` | Calls that returned without an exception |
| `failed` | Calls that raised |
| `success_rate` | `successful / total` |

`success_rate` measures how many evaluator calls completed without an
exception, not how good the answers were, so a run where every case scored
badly can still report `1.0`.

The constructor accepts:

```python
BatchRunner(
    evaluator,
    on_progress=None,
    on_error=None,
    continue_on_error=True,
)
```

With `continue_on_error=False`, the runner stops and raises the first
evaluator exception instead of recording it in `errors`.

For a result list without statistics, use:

```python
from agentic_v2_eval.runners import run_batch_evaluation

results = run_batch_evaluation(cases, evaluate_case)
```

## Synchronous streaming runner

Use `StreamingRunner` when the input may be an iterator or the caller should
receive each result immediately:

```python
from agentic_v2_eval.runners import StreamingRunner

runner = StreamingRunner(
    evaluator=evaluate_case,
    on_result=lambda result: print(result),
    on_error=lambda case, error: print(case, error),
)

stats = runner.run(cases)
print(stats.processed, stats.successful, stats.failed)
```

To consume results as an iterator:

```python
for result in runner.iter_results(cases):
    print(result)
```

`iter_results()` yields only successful results, and when
`continue_on_error=True` it logs each evaluator error and skips that case
without calling `on_error`.

## Asynchronous streaming runner

Use the async runner for network-bound evaluators, such as one that calls a
model API, when the service can take several concurrent calls:

```python
import asyncio

from agentic_v2_eval.runners.streaming import AsyncStreamingRunner

async def evaluate_remote(case: dict[str, str]) -> dict[str, str]:
    return {"id": case["id"], "score": "complete"}

async def main() -> None:
    runner = AsyncStreamingRunner(
        evaluator=evaluate_remote,
        max_concurrency=4,
    )
    async for result in runner.iter_results(
        [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    ):
        print(result)

asyncio.run(main())
```

The runner accepts a normal iterable or an async iterable, and it yields
results in completion order, which may differ from input order, so carry an
identifier in each result as the example does.

## Error behavior

- `continue_on_error=True` records or skips a failed case and continues.
- `continue_on_error=False` raises the first observed evaluator exception.
- Callbacks run in the same process as the evaluator, so keep them fast and avoid
  modifying shared state without synchronization.
- A process interruption can leave a partial result set, so persist results in an
  `on_result` callback when partial recovery matters.

## Reporting results

Reporters turn a list of result dictionaries into a file you can share:

```python
from agentic_v2_eval.reporters import MarkdownReporter

MarkdownReporter().generate(batch.results, "evaluation-report.md")
```

If an evaluator returns dataclasses such as `StandardScore` or `PatternScore`,
call `to_dict()` on each one before passing them to a reporter, because the
reporters expect plain dictionaries.

## CLI

The CLI scores JSON data that already exists and does not expose these runner
classes, so use it after a run rather than to drive one:

```powershell
agentic-v2-eval evaluate .\results.json --output .\scored.json
agentic-v2-eval report .\scored.json --format html --output .\report.html
```

See the [evaluation package
README](https://github.com/tafreeman/agentic-runtime-platform/blob/main/agentic-v2-eval/README.md)
for the input format and exit codes.
