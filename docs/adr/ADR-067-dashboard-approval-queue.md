# ADR-067: Approve or Deny a Waiting Tool Call in the Dashboard

**Status:** Proposed

- **Date:** 2026-12-27
- **Related:** ADR-014 (event wire format), ADR-022 (tenant isolation),
  ADR-041 (approval timeout), ADR-047 (approval gate inside every tool),
  ADR-063 (tool-call recording), [KNOWN_LIMITATIONS 4.3](../KNOWN_LIMITATIONS.md)

## Context

The goal is to let a person approve or deny a high-impact tool call from the
dashboard, while the run waits for the answer.

Most of the parts already exist:

- Every gated tool calls `evaluate_tool_approval`, on both engines. It asks one
  process-wide `ApprovalProvider` and denies the call when there is no provider,
  no answer in time, or a denial.
- `approval_required` and `approval_decision` are in the event contract and the
  generated TypeScript.
- The dashboard has an `ApprovalGate` component, and `LiveSteps` can mark a step
  as "Needs approval". No page passes either of them live data.

What is missing is a provider that waits for a person, a route that carries the
answer, and a page that shows the question.

Six facts from the current code shape the design. The first two come from small
scripts run against main on 2026-12-27.

1. **The gate does not run on the server's event loop.** LangGraph runs a step on
   a worker thread, and its tools start a second event loop there. An
   `asyncio.Event` shared with a route would not be safe. The server loop kept
   running during the wait, and a context variable set by the run was visible to
   the provider.
2. **Each waiting LangGraph step holds a worker thread.** The default pool has
   the CPU count plus four threads, up to 32. On a 4-core machine, eight waiting
   steps filled it, and the next `asyncio.to_thread` call waited until one
   finished. Server routes use that pool, so enough waiting steps would block the
   route that approves them.
3. **The gate does not know which run is asking.** `ApprovalRequest` has no run
   ID, and the shared tool path sends no step name.
4. **`call_id` is not unique.** When a provider sends no ID, it is a hash of the
   tool name and arguments, so two identical calls share one.
5. **A LangGraph interrupt restarts the whole step.** The
   [LangGraph docs](https://docs.langchain.com/oss/python/langgraph/interrupts)
   say that the node runs again from the start on resume. Our agent loop is one
   node, so every earlier tool call in that step would run a second time.
6. **A run lives only in memory.** The server saves the run record at the end, so
   a restart already loses any run in progress.

## Decision (proposed)

**The waiting tool call holds its place in memory, and a decision from the
dashboard releases it.** The run is not saved to disk and restarted.

### The queue

- A new `ApprovalQueue` in `agentic_v2/server/` implements `ApprovalProvider`. It
  is off by default. `AGENTIC_APPROVAL_QUEUE=1` registers it when the server
  starts. The CLI and library use do not change.
- Each request gets its own random `approval_id`. The first valid decision wins,
  and a later one gets a 409.
- The wait uses a thread-safe `concurrent.futures.Future`. Events go back to the
  server's loop before they are broadcast.
- The queue holds at most `AGENTIC_APPROVAL_MAX_PENDING` requests. The default is
  half of the worker pool. When it is full, the call is denied with a message that
  says so.
- The approval routes never use the shared worker pool, so they still answer when
  many steps wait.

### What pause and resume mean

- The tool call waits, and steps that do not depend on it carry on.
- An approval runs the tool with the arguments that the person saw. A denial goes
  back to the model as a tool error, as it does today.
- Closing the browser changes nothing. The page loads the open requests again
  when it reconnects.
- With no answer inside `AGENTIC_APPROVAL_TIMEOUT_SECONDS` (30 minutes by
  default), the call is denied. The time spent waiting still counts toward a
  step's own timeout, as in ADR-041. The page shows the approval deadline.
- When the server stops, open requests are denied. The run is lost, as it is
  today.

### Routes

| Route | Result |
|---|---|
| `GET /api/runs/{run_id}/approvals` | Open requests: tool, step, arguments, deadline |
| `POST /api/runs/{run_id}/approvals/{approval_id}` with `{"decision": "approved"}` or `"denied"` | 200, 404 for an unknown run or another tenant's run, 409 when it is already decided or timed out |

Both routes use the same authentication and tenant check as the other run
routes. Each decision writes an audit record with the tool, the run, the decision
and the caller. OIDC names the person. A shared API key cannot, so the record
says that the key was used.

### What the person sees

- Events stay as they are and carry no arguments. The page asks the
  authenticated route for them.
- The route masks secrets it recognizes and marks any value that it had to cut
  short. The page then says that the full value is not shown, so nobody approves
  text they could not see without knowing it.
- The page shows the existing `ApprovalGate` above the steps, one request at a
  time, with a count when more wait.

### Contract changes

Only optional fields are added: `approval_id` and `expires_at` on
`approval_required`, and `approval_id` on `approval_decision`. "Needs approval" is
worked out from the events, so there is no new step status.

## Consequences

- Gated tools become usable in dashboard runs without custom code.
- Turning on the queue changes which tools a model is offered. A native step that
  names no tools does not get the gated ones today, because nothing could approve
  them. With a provider registered, it does. This is one reason that the queue is
  off by default.
- Anyone who can open a run can approve its tool calls, including the person who
  started it. The server has no roles, so a separate approver is not possible yet.
- With no API key and no OIDC, anyone who can reach the server can approve. The
  same person can already start runs. The server logs a warning at startup when
  the queue is on without authentication.
- Requests live in one process. With several server workers, a decision must reach
  the worker that holds the run. Runs already have this limit.

## Alternatives considered

- **Save the run and resume it after a restart.** Rejected for now. Both engines
  resume by whole step, so earlier tool calls in the step would repeat, including
  file writes and shell commands. It needs a replay of recorded results first,
  which could build on ADR-063. That would be its own ADR.
- **LangGraph `interrupt()`.** Rejected for the same reason. It would also cover
  only one engine.
- **Send the decision over the WebSocket.** Rejected. An HTTP route reuses the
  tenant check and the audit log, and it can return a clear 409.
- **Put the arguments in the event.** Rejected. Events are kept for replay and can
  go to Redis or SQLite, so file contents and request bodies would be stored
  there.
- **Turn the queue on by default.** Rejected. Runs that finish today with a denied
  call would wait up to 30 minutes instead.

## Delivery

One concern per pull request, each with tests that fail first. Steps 1 and
2 change no behavior, step 3 adds the opt-in queue, and the dashboard changes in
step 5.

| # | Pull request | Contains | Needs |
|---|---|---|---|
| 1 | `feat(governance): tell the approval gate which run and step is asking` | Run, step and tenant context for both engines, plus a unique `approval_id`. No behavior change. | none |
| 2 | `feat(contracts): identify each approval in its events` | The optional fields, with regenerated schemas and TypeScript. | none |
| 3 | `feat(server): hold gated tool calls for a decision` | `ApprovalQueue`, its two settings, the events, the limit, and denial on shutdown. | 1, 2 |
| 4 | `feat(server): add routes to list and decide approvals` | Both routes, the tenant check, masking and the audit record. | 3 |
| 5 | `feat(ui): approve or deny a waiting tool call` | `ApprovalGate` on the live page, reload after a reconnect, and the denied, timed-out and already-decided states. | 4 |
| 6 | `test(e2e): cover approve and deny in the dashboard` | A browser test with a fake model for both answers. Updates KNOWN_LIMITATIONS 4.3, the security guide and the configuration reference. | 5 |

No step adds a new check or dependency. The browser test joins the
Playwright suite, which already runs on pull requests that change the runtime or
the UI.

A list of approvals across all runs, separate approvers and saved runs are left
out. Each can follow later without changing these routes.
