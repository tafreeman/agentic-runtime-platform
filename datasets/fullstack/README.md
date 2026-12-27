# Fullstack generation problem set

These are five small feature specifications for the `fullstack_generation` workflow,
and each one tests a different thing a generated application has to get right. The
default dataset has one fullstack case, so this set gives the live evaluation gate more
evidence to go on.

| Case | Stack | What it tests |
| --- | --- | --- |
| `fullstack_todo_toggle_v1` | react, fastapi, sqlite | CRUD with a partial update and a boolean default |
| `fullstack_url_shortener_v1` | react, fastapi, postgres | Input validation, generated keys, a redirect and a 404 |
| `fullstack_inventory_stock_v1` | vue, fastapi, postgres | A server-side rule with a 409, and a non-React frontend |
| `fullstack_contact_form_v1` | react, express, postgres | A Node backend, validation errors shown in the UI, ordering |
| `fullstack_tagged_bookmarks_v1` | react, fastapi, postgres | A one-to-many relation, a filter query and a two-table migration |

The specifications stay small on purpose, because a bigger one made `generate_api`
spend its whole token budget on reasoning and return no code (see the note on the
default fullstack case).

## Running it

Run it mocked first, with no key. This scores the shared no-LLM golden in `../default`,
because the shape of the step graph does not depend on the specification:

```powershell
$env:AGENTIC_NO_LLM = "1"
python scripts/eval_gate.py --cases datasets/fullstack/golden_cases.json --threshold 0.80
```

Then run it live, against a real model. Each case runs three times and the median
counts:

```powershell
Remove-Item Env:AGENTIC_NO_LLM -ErrorAction SilentlyContinue
python scripts/eval_gate.py --cases datasets/fullstack/golden_cases.json --threshold 0.80 --live --adapter langchain
```

Add `--log-dir DIR` to save a JSON log of every run, with each step's input,
output, model and errors. The nightly job uploads them as `live-run-logs`.

`--adapter` picks the engine. `langchain` is the LangGraph engine the server
and dashboard use for named workflows, so use it to score what a user gets.
`native` (the default) is the DAG executor. On `langchain` the gate still
checks outputs and builds, but it doesn't report truncated answers or maxed
tool loops; those warnings come from the native engine's logs.

Both run in CI. `eval-golden-gate` runs the mocked set on every pull request, and the
nightly `eval-live-gate` runs the live set on `langchain` after the default one.

## What fails a live case

The structural score is the same as the default set's, and 0.80 is the
ceiling for this workflow (it has no `parse_code` step; see
`../default/README.md`). On top of that, a live case fails when an expected
step in the median run:

- succeeds but leaves a declared output empty, or
- generates a `.py` file that does not compile or a `.json` file that does
  not parse.

Other suffixes (`.tsx`, `.sql`, `.vue`) are not checked, because that needs a
toolchain the gate does not have. Denied tool calls, tool loops that hit
their limit and answers cut off at `max_tokens` are listed under each case
and in the job summary, pass or fail.
