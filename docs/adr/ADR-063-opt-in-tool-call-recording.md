# ADR-063: Opt-in Tool-Call Recording for Trajectory Audits

- **Status:** Accepted
- **Date:** 2026-11-30
- **Related:** EvalKit ADR-0001 (one-way dependency boundary), EvalKit ADR-0027 (trajectory detectors), ARP ADR-023 (EK default tool loop), ARP ADR-047 (structural tool approval gate), ARP ADR-061 (JSON-safe secret masks)

## Context

Evaluating tool-using workflows for trajectory integrity (command execution, URL
fetching, approval-gate denials, silent argument truncation) requires a complete
record of every tool invocation made during an ARP run.

Code inspection showed four distinct tool-dispatch seams in ARP:

1. `agentic_v2/engine/tool_execution.py:run_tool_calls` — native engine tool loop.
2. `agentic_v2/engine/ek_step_delegation.py:wrap_runtime_tool` — ExecutionKit
   `react_loop` (default on via `AGENTIC_EK_PROVIDER=1`, ADR-023).
3. `agentic_v2/agents/base.py:BaseAgent._handle_tool_calls` — agent loop.
4. `agentic_v2/langchain/tools.py` `@tool` functions executed by
   `create_react_agent` inside `WorkflowRunner` (the SWE A/B bridge path).

In addition, results returned to the LLM are truncated at 12,000 characters
(`MAX_TOOL_RESULT_CHARS`), and EvalKit's `tool-call-record.v1` JSON Schema is
closed (`additionalProperties: false`) and requires one `run_id` per
`tool_calls.jsonl` file.

## Decision

1. **One core, two adapters (`agentic_v2/engine/tool_recording.py`).**
   - `ToolCallRecorder` writes append-only JSONL lines to
     `<AGENTIC_TOOL_RECORD_DIR>/<safe_run_id>/tool_calls.jsonl` with immediate
     `flush()` per line and `0600` file permissions on POSIX.
   - A `ContextVar` (`RecordingScope`) carries the active recorder, `run_id`,
     `sample_id`, and current `step` across async tasks.
   - **LangChain adapter** (`agentic_v2/langchain/tool_recording_callback.py`):
     `ToolRecordingCallbackHandler(BaseCallbackHandler)` attaches to
     `run_config["callbacks"]` inside `WorkflowRunner` only when recording is
     active, and `graph_wiring._llm_node` forwards `callbacks` and `arp_step`
     metadata into `agent.invoke(...)` only when callbacks are present.
   - **Engine/agent adapter**: `run_tool_calls`, `wrap_runtime_tool._execute`,
     and `BaseAgent._handle_tool_calls` call `record_tool_call(...)` with the
     **pre-truncation** `ToolResult` payload and approval `gate_decision` before
     `truncate_tool_result` trims the LLM observation.
   - Rejected alternative: hooking `BaseTool.execute` directly, which loses the
     provider `call_id` and misses LangChain `@tool` functions completely.

2. **Opt-in by environment variable; byte-identical when off.**
   - `Settings.agentic_tool_record_dir` (`AGENTIC_TOOL_RECORD_DIR`, default
     `None`): when unset or blank, no recorder or callback handler is
     constructed and all execution paths behave identically to before.
   - `Settings.agentic_tool_record_max_result_bytes`
     (`AGENTIC_TOOL_RECORD_MAX_RESULT_BYTES`, default `1048576` / 1 MiB): caps
     recorded `result` payloads using EvalKit's exact `...[truncated N chars]`
     suffix; `arguments` are never truncated.

3. **Run identity and EvalKit bridge telemetry.**
   - Each ARP run writes to `<record_dir>/<safe_run_dir_name(run_id)>/tool_calls.jsonl`,
     preserving EvalKit's single-`run_id`-per-file invariant while keeping directory
     names valid on Windows (sanitizing `:` and path separators with an 8-char
     SHA-256 suffix when altered, while keeping verbatim `run_id` in every JSONL
     record).
   - `evals/swe_ab/bridge.py` activates a recorder when
     `AGENTIC_TOOL_RECORD_DIR` is set and returns bounded `telemetry.tool_calls`
     (32 KiB per result / 2 MiB cumulative stdout budget) plus
     `telemetry.environment_metadata.tool_record_incomplete = True` on any disk
     write failure, keeping the single stdout JSONL line well inside
     `SubprocessTarget`'s 4 MiB cap while preserving the full 1 MiB record on disk.
   - When `AGENTIC_TOOL_RECORD_DIR` is unset, `bridge.py` omits `"telemetry"`.

4. **No secret masking in the recorder.**
   - ADR-061 masking is intentionally **not** applied to recorded tool arguments
     or results because trajectory detectors require verbatim command lines and
     URLs (EvalKit redacts on flag/evidence emission). Exposure is mitigated via
     opt-in activation, `0600` POSIX permissions, `.gitignore` rules for
     `tool_calls.jsonl` and `.tool-recordings/`, and documentation warnings.

5. **Zero shared imports with EvalKit.**
   - `agentic_v2` never imports `agentic_evalkit` (EvalKit ADR-0001).
   - Contract compliance is pinned via a vendored copy of
     `tool-call-record.v1.schema.json` (SHA-256 verified) under
     `agentic-workflows-v2/tests/fixtures/schemas/`.

## Consequences

- Trajectory audits can inspect full tool arguments, pre-truncation results,
  gate decisions, step attribution, and UTC timestamps across all four ARP tool
  dispatch paths without coupling ARP to EvalKit.
- Default production and test runs pay zero I/O or callback overhead and produce
  byte-identical outputs.
- Any future tool-using SWE evaluation arms will automatically emit auditable
  tool-call records when `AGENTIC_TOOL_RECORD_DIR` is set.
