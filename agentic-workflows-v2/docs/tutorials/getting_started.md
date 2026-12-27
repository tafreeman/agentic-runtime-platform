# First native DAG

Install the runtime and execute a two-step workflow in Python without any provider
credentials. From the repository root, install the shared root package first, because
the runtime depends on it:

```powershell
python -m pip install -e .
python -m pip install -e .\agentic-workflows-v2
```

Check that the CLI responds and finds the shipped workflows:

```powershell
agentic version
agentic list workflows
```

The following program runs entirely in process and does not call a model. It builds a
DAG, a graph of steps ordered by their dependencies, in which the second step converts
the first step's text to upper case:

```python
import asyncio

from agentic_v2 import DAG, DAGExecutor, ExecutionContext, step


async def main() -> None:
    @step("produce")
    async def produce(ctx: ExecutionContext) -> dict:
        return {"text": "hello"}

    @step("shout", depends_on=["produce"])
    async def shout(ctx: ExecutionContext) -> dict:
        text = await ctx.get("text")
        return {"text": str(text).upper()}

    produce_step = produce.with_output(text="text")
    shout_step = (
        shout.with_input(text="text").with_output(text="shout_text")
    )

    dag = DAG(name="hello_dag").add(produce_step).add(shout_step)
    context = ExecutionContext(workflow_id="hello_dag")

    result = await DAGExecutor().execute(dag, ctx=context)
    print(result.overall_status)
    print(result.final_output["shout_text"])


asyncio.run(main())
```

Expected final value:

```text
HELLO
```

`depends_on` controls scheduling, so `shout` waits for `produce` to finish.
`with_input()` reads a context key and `with_output()` maps a returned key back into
the shared execution context.

Next:

- [Build a workflow](building_workflow.md)
- [Create an agent](creating_agent.md)
- Browse the runnable [examples](../../examples/README.md)
