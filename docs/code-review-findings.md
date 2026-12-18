# Codebase Review Findings Report

Source repository: `agentic-runtime-platform`

Review mode:
- 10 broad Sonnet review slices
- 30+ narrow Haiku verification-oriented slices
- 2 verification execution waves (targeted snippet execution + pytest)
- No repository files were modified

This document summarizes all findings collected from the review and verification process. Severity labels correspond to reviewer assessments and should be validated before implementation.

## 1. Executive Summary

The work surfaces a broad set of high-risk issues across governance/authorization ordering, process lifecycle, SSRF/security boundaries, secret handling, input validation, timeout semantics, and contract drift. CI and coverage gaps mask several of these findings locally.

Key themes:

1. Governance ordering is inconsistent (BaseTool vs non-BaseTool dispatch).
2. SSRF protections cover HTTP but not WebSocket MCP and some async providers.
3. Secret values can leak through run logs and unguarded provider configuration.
4. Timeout handling omits child-process reaping and cancellation propagation.
5. Validation gaps include TOCTOU path containment, open JSON/dict fields, and timeout truthiness bugs.
6. Test/CI gaps mask key failures (error classifier, tools coverage, root e2e).

## 2. Verified Critical / High Findings

### Engine

- `engine/step.py:344` — `if timeout:` treats `timeout_seconds=0` as "no timeout."
- `engine/step.py` — per-step timeout does not cancel inner task, leaving orphaned side-effect work.
- `engine/executor.py:353` — DAG branch never forwards `global_timeout_seconds`.
- `engine/executor.py:438` — `WorkflowExecutor.cancel()` does not propagate to locally created DAGExecutor.
- `engine/agent_resolver.py:557` — `_execute_llm_step` catches LLM failure and returns a *placeholder* dict treated as success.
- `engine/agent_resolver.py:569-571` — `parse_llm... or ...` can be `None`, causing `TypeError`.
- `engine/pipeline.py:360-384` — fail-fast cancels but does not await cancellation.
- `engine/pipeline.py:342-348` — `max_concurrency=0` becomes unbounded / negative hangs.
- `engine/context.py:608` — non-dict JSON in checkpoint causes AttributeError.
- `engine/context.py:623-633` — restore does not validate JSON mapping and mutation lacks fully consistent validation (masked key/typed revival issues).

### Smart model router

- `models/smart_router.py` — rate-limited first candidate can stall fallback completely.
- `models/smart_router.py` — exhausted tiers raise non-`RuntimeError` in live mode.
- `models/smart_router.py` — `AGENTIC_NO_LLM` mode yields `None` with unclear errors.
- `models/smart_router.py` — cross-tier preference policy may downgrade unexpectedly.
- `models/smart_router.py` — unregistered model costs default to `0.0`, bypassing `max_cost`.
- `models/smart_router.py` — `TIER_0` hard-excluded from cross-tier fallback.

### Tools / code execution

- `tools/core/errors.py:159-160` — `_return_code` parameter mismatches callers/tests passing `return_code`.
- `tools/core/errors.py` — argument is never used; exit-code context discarded.
- `tools/core/errors.py` — classification-ordering shadowing and parse-vs-invalid-input ambiguity.
- `tools/builtin/code_execution.py` timeout branch — spawned child process is never killed.
- `tools/builtin/code_execution.py` — timeout still orphaned and denylist-only (false safety).
- `tools/builtin/code_execution.py` — unbounded output buffering in parent; OS/network gaps.

### File operations

- `agentic_v2/tools/builtin/file_ops.py` — canonical path returned by `_validate_path` is discarded, creating TOCTOU window.
- `agentic_v2/tools/builtin/file_ops.py` — FileCopy/Move/Delete/DirectoryCreate/FileRead/FileWrite all operate on unvalidated/raw paths.
- `agentic_v2/tools/builtin/file_ops.py` — `FileReadTool` loads unbounded bytes.
- `agentic_v2/tools/builtin/file_ops.py` — `FileWriteTool` writes unbounded payloads and computes size post-write.

### Server / governance

- `agentic_v2/server/routes/runs.py:208` — resolved `env:SECRET` value is persisted in `model_used` and returned to callers (CRITICAL secret exfil).
- `agentic_v2/server/routes/runs.py:180-188` — unresolved defaults leak env-key tokens and fallback strings.
- `agentic_v2/server/routes/runs.py:147-173` — invalid on-disk step records fall back to raw dicts.
- `agentic_v2/server/auth.py:267+` — auth checks use string prefixes, permitting case/path variants and unintended public endpoints.
- `agentic_v2/server/auth.py:304-315` — any localhost origin on any port wins (origin bypass).
- `agentic_v2/server/auth.py:304-306` — missing Origin is unconditionally allowed.
- `agentic_v2/server/app.py:173` — `/metrics` is unauthenticated (or indirectly exposed with global auth bypass).
- `agentic_v2/server/app.py` + settings — partially configured OIDC changes effective auth boundary.
- `agentic_v2/server/routes/settings_routes.py:218+` — provider probe discards pinned IP → DNS rebinding SSRF window.
- `agentic_v2/server/routes/settings_routes.py:99-126` — base URL is not classified at save time.

### MCP

- `integrations/mcp/transports/websocket.py` + `types.py` — no SSRF/DNS guard; metadata/private targets accepted.
- `integrations/mcp/transports/stdio.py` — arbitrary command/args/env accepted and spawned with no allowlist.
- `integrations/mcp/runtime/manager.py:147,198,260-261` — memo key by name (not signature), force-new leak, substring auth detection.
- `integrations/mcp/transports/websocket.py/stdio` — no connect/spawn timeout.
- `integrations/mcp/adapters/tool_adapter.py` — dispatch mismatch with `BaseTool`; no approval gate direct; pending-request leakage; no input schema validation.

### Contracts

- `contracts/chat.py:224-229` — `ChatMediaEvent.url` only length-capped; `javascript:`/remote injection possible (CRITICAL).
- `contracts/chat.py:213,249-251` — unbounded delta/error message/category.
- `contracts/schemas.py:74,113` — `extra="ignore"` silently drops typos vs `extra="allow"` polluting output.
- `contracts/messages.py:181,218` — `Finding`/`ReviewReport` allow unknown keys and `Any`.
- `contracts/messages.py:367` — `StepResult` open schema.
- `contracts/events.py:76-77,92-93` — dual `output` and `outputs` with no precedence.

### Eval

- `adapters/llm_client.py` — `judge_seed` is accepted but silently dropped.
- `scoring/standard.py`, `scoring/pattern.py` — non-dict judge responses appended then crash in aggregation.
- `scorer.py` — missing criteria counted as zero.
- `quality.py` — exceptions swallowed and returns 0.0.
- `llm.py`, `quality.py` — label substring matching can score a wrong choice.

### UI

- `ProviderPanel.tsx:201-221` — raw secret only warns; UI should hard-block submit.
- `api/client.ts:79-85` — `fetchJSON` casts without runtime validation.
- `useNodeConfigUpdate.ts:66` — reconnect-on-cleanup + logs full configuration.
- missing `@dnd-kit` packages cause test/build failures outside runtime.

### Examples

- `sdk_task_orchestrator.py:151` — `bypassPermissions` with filesystem tools.
- `sdk_task_orchestrator.py:48,133` — hardcoded model; no per-role tiers.
- lazy import placement and missing error handling in example.

### CI / test coverage

- `.github/workflows/ci.yml:192` — `tools/` outside 80% gate.
- `.github/workflows/ci.yml:688` — mismatched `classify_error(return_code=...)` test deselected.
- `.github/workflows/ci.yml:43,517` — root `tests/e2e` ignored entirely.
- skip guards can turn missing packages into green runs.

## 3. Verification Summary

Executed and confirmed:
- Tools error classification keyword mismatch.
- Code execution child-process timeout leak.
- File ops TOCTOU and unbounded read/write surface.
- Contracts assertion checks (7 direct passes).
- MCP WebSocket SSRF exposure (5/5 dangerous hosts accepted).
- Engine context checkpoint non-dict crash.
- Server route/auth anti-patterns.
- Eval seed non-functional and parse/scoring defects.

Code execution remained non-destructive; no repo edits were created by verification.
## 4. Recommended Fix Order

1. Secret exfiltration (runs.py model_used).
2. ChatMediaEvent URL scheme/type validation.
3. Approval gating before validation.
4. WebSocket MCP SSRF transport guard + pinning.
5. Stdio arbitrary command/environment hardening.
6. Code execution timeout process teardown.
7. File ops canonical path use and bounded I/O.
8. Timeout semantics (zero vs missing timeout; forwarding).
9. Schema leakage (`Any`, `extra="allow"/ignore"`).
10. CI coverage and deselected tests.

## 5. Notes

No changes have been made to the repository. Verification tests and snippets were run without modifying tracked source, with the exception of reads and temporary scratchpad scripts.