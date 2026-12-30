import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook, act } from "@testing-library/react";
import { useWorkflowStream } from "../hooks/useWorkflowStream";

const { mockToastError } = vi.hoisted(() => ({ mockToastError: vi.fn() }));
vi.mock("sonner", () => ({ toast: { error: mockToastError } }));

// Mock WebSocket
class MockWebSocket {
  static readonly instances: MockWebSocket[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((evt: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: (() => void) | null = null;
  readyState = 0;

  constructor(_url: string) {
    MockWebSocket.instances.push(this);
    // Simulate async open
    setTimeout(() => {
      this.readyState = 1;
      this.onopen?.();
    }, 0);
  }

  close() {
    this.readyState = 3;
  }

  // Helper to simulate server sending a message
  simulateMessage(data: Record<string, unknown>) {
    this.onmessage?.({ data: JSON.stringify(data) });
  }
}

describe("useWorkflowStream", () => {
  beforeEach(() => {
    MockWebSocket.instances.length = 0;
    mockToastError.mockReset();
    vi.stubGlobal("WebSocket", MockWebSocket);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("starts in connecting state", () => {
    const { result } = renderHook(() => useWorkflowStream("run-1"));
    expect(result.current.workflowStatus).toBe("connecting");
    expect(result.current.events).toEqual([]);
    expect(result.current.stepStates.size).toBe(0);
  });

  it("transitions to running on workflow_start event", () => {
    const { result } = renderHook(() => useWorkflowStream("run-1"));

    act(() => {
      MockWebSocket.instances[0]?.simulateMessage({
        type: "workflow_start",
        run_id: "run-1",
        workflow_name: "test",
        timestamp: "2025-01-01T00:00:00Z",
      });
    });

    expect(result.current.workflowStatus).toBe("running");
    expect(result.current.events).toHaveLength(1);
  });

  it("deduplicates exact events replayed after a reconnect", () => {
    const { result } = renderHook(() => useWorkflowStream("run-1"));
    const replayed = {
      type: "workflow_end",
      run_id: "run-1",
      status: "success",
      timestamp: "2025-01-01T00:00:03Z",
    };

    act(() => {
      MockWebSocket.instances[0]!.simulateMessage(replayed);
      MockWebSocket.instances[0]!.simulateMessage(replayed);
    });

    expect(result.current.events).toHaveLength(1);
    expect(result.current.workflowStatus).toBe("completed");
  });

  it("tracks step states through start -> end", () => {
    const { result } = renderHook(() => useWorkflowStream("run-1"));

    act(() => {
      const ws = MockWebSocket.instances[0]!;
      ws.simulateMessage({
        type: "step_start",
        run_id: "run-1",
        step: "analyze",
        input: { code: "def f(): pass" },
        timestamp: "2025-01-01T00:00:01Z",
      });
    });

    expect(result.current.stepStates.get("analyze")?.status).toBe("running");
    expect(result.current.stepStates.get("analyze")?.input).toEqual({
      code: "def f(): pass",
    });

    act(() => {
      MockWebSocket.instances[0]!.simulateMessage({
        type: "step_end",
        run_id: "run-1",
        step: "analyze",
        status: "success",
        duration_ms: 1500,
        model_used: "gpt-4o",
        tokens_used: 500,
        timestamp: "2025-01-01T00:00:02Z",
      });
    });

    expect(result.current.stepStates.get("analyze")?.status).toBe("success");
    expect(result.current.stepStates.get("analyze")?.durationMs).toBe(1500);
    expect(result.current.stepStates.get("analyze")?.modelUsed).toBe("gpt-4o");
  });

  it("does not connect when runId is null", () => {
    renderHook(() => useWorkflowStream(null));
    expect(MockWebSocket.instances).toHaveLength(0);
  });

  it("captures evaluation results from evaluation_complete event", () => {
    const { result } = renderHook(() => useWorkflowStream("run-1"));

    act(() => {
      MockWebSocket.instances[0]!.simulateMessage({
        type: "evaluation_complete",
        run_id: "run-1",
        rubric: "workflow_default",
        weighted_score: 82.5,
        overall_score: 79.4,
        grade: "B",
        passed: true,
        pass_threshold: 70,
        criteria: [],
        judge_skipped: true,
        judge_skip_reason: "no judge configured",
        expected_text_present: false,
        timestamp: "2025-01-01T00:00:03Z",
      });
    });

    expect(result.current.evaluation?.weighted_score).toBe(82.5);
    expect(result.current.evaluation?.judge_skipped).toBe(true);
    expect(result.current.evaluation?.expected_text_present).toBe(false);
    expect(result.current.workflowStatus).toBe("completed");
  });

  it("marks failed workflow_end events as failed", () => {
    const { result } = renderHook(() => useWorkflowStream("run-1"));

    act(() => {
      MockWebSocket.instances[0]!.simulateMessage({
        type: "workflow_end",
        run_id: "run-1",
        status: "failed",
        timestamp: "2025-01-01T00:00:03Z",
      });
    });

    expect(result.current.workflowStatus).toBe("failed");
  });

  it("marks cancelled workflow_end events as cancelled and preserves status on socket close", () => {
    const { result } = renderHook(() => useWorkflowStream("run-1"));

    act(() => {
      MockWebSocket.instances[0]!.simulateMessage({
        type: "step_end",
        run_id: "run-1",
        step: "analyze",
        status: "cancelled",
        timestamp: "2025-01-01T00:00:02Z",
      });
      MockWebSocket.instances[0]!.simulateMessage({
        type: "workflow_end",
        run_id: "run-1",
        status: "cancelled",
        timestamp: "2025-01-01T00:00:03Z",
      });
    });

    expect(result.current.stepStates.get("analyze")?.status).toBe("cancelled");
    expect(result.current.workflowStatus).toBe("cancelled");
  });

  it("reconciles in-flight running steps to cancelled and clears needsApproval on workflow_end(cancelled)", () => {
    const { result } = renderHook(() => useWorkflowStream("run-1"));

    act(() => {
      const ws = MockWebSocket.instances[0]!;
      ws.simulateMessage({
        type: "workflow_start",
        run_id: "run-1",
        workflow_name: "test",
        timestamp: "2025-01-01T00:00:00Z",
      });
      ws.simulateMessage({
        type: "step_start",
        run_id: "run-1",
        step: "plan",
        timestamp: "2025-01-01T00:00:01Z",
      });
      ws.simulateMessage({
        type: "step_end",
        run_id: "run-1",
        step: "plan",
        status: "success",
        duration_ms: 400,
        timestamp: "2025-01-01T00:00:02Z",
      });
      ws.simulateMessage({
        type: "step_start",
        run_id: "run-1",
        step: "review",
        timestamp: "2025-01-01T00:00:02Z",
      });
      ws.simulateMessage({
        type: "approval_required",
        run_id: "run-1",
        approval_id: "apr-1",
        call_id: "call-1",
        tool_name: "shell_exec",
        agent_or_step: "review",
        timestamp: "2025-01-01T00:00:03Z",
      });
    });

    expect(result.current.stepStates.get("review")?.status).toBe("running");
    expect(result.current.stepStates.get("review")?.needsApproval).toBe(true);

    // Deliver workflow_end(cancelled) directly without a prior step_end for "review".
    act(() => {
      MockWebSocket.instances[0]!.simulateMessage({
        type: "workflow_end",
        run_id: "run-1",
        status: "cancelled",
        timestamp: "2025-01-01T00:00:04Z",
      });
    });

    expect(result.current.workflowStatus).toBe("cancelled");
    expect(result.current.stepStates.get("plan")?.status).toBe("success");
    expect(result.current.stepStates.get("review")?.status).toBe("cancelled");
    expect(result.current.stepStates.get("review")?.needsApproval).toBe(false);
    expect(result.current.pendingApprovals).toEqual([]);
  });

  it("tags a server error event as kind 'server'", () => {
    const { result } = renderHook(() => useWorkflowStream("run-1"));

    act(() => {
      MockWebSocket.instances[0]!.simulateMessage({
        type: "error",
        run_id: "run-1",
        error: "boom",
        timestamp: "2025-01-01T00:00:03Z",
      });
    });

    expect(result.current.workflowStatus).toBe("error");
    expect(result.current.error).toBe("boom");
    expect(result.current.errorKind).toBe("server");
  });

  it("tags exhausted reconnects as a connection loss and can reconnect without losing data", () => {
    // Sockets that never open: every close counts against the retry budget.
    class DeadSocket {
      static readonly instances: DeadSocket[] = [];
      onopen: (() => void) | null = null;
      onmessage: ((evt: { data: string }) => void) | null = null;
      onclose: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(_url: string) {
        DeadSocket.instances.push(this);
      }
      close() {}
    }
    vi.stubGlobal("WebSocket", DeadSocket);
    vi.useFakeTimers();
    try {
      const { result } = renderHook(() => useWorkflowStream("run-1"));
      act(() => {
        DeadSocket.instances[0]!.onmessage?.({
          data: JSON.stringify({
            type: "workflow_start",
            run_id: "run-1",
            workflow_name: "test",
            timestamp: "2025-01-01T00:00:00Z",
          }),
        });
      });

      // Every socket closes: 5 backoff retries (1s…16s), then give up.
      for (let attempt = 0; attempt <= 5; attempt++) {
        act(() => {
          DeadSocket.instances.at(-1)!.onclose?.();
          vi.advanceTimersByTime(20_000);
        });
      }

      expect(result.current.errorKind).toBe("connection");
      expect(result.current.workflowStatus).toBe("error");
      const socketsBefore = DeadSocket.instances.length;

      act(() => {
        result.current.reconnect?.();
      });

      // A fresh socket opens, the error clears, the in-flight status
      // returns, and the events already received stay on screen.
      expect(DeadSocket.instances.length).toBe(socketsBefore + 1);
      expect(result.current.error).toBeNull();
      expect(result.current.errorKind).toBeNull();
      expect(result.current.workflowStatus).toBe("running");
      expect(result.current.events).toHaveLength(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("reports reconnecting status and attempt count during backoff, then clears on reconnect without duplicating events", () => {
    class FlakySocket {
      static readonly instances: FlakySocket[] = [];
      onopen: (() => void) | null = null;
      onmessage: ((evt: { data: string }) => void) | null = null;
      onclose: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(_url: string) {
        FlakySocket.instances.push(this);
      }
      close() {}
    }
    vi.stubGlobal("WebSocket", FlakySocket);
    vi.useFakeTimers();
    try {
      const { result } = renderHook(() => useWorkflowStream("run-1"));
      const startEvent = {
        type: "workflow_start",
        run_id: "run-1",
        workflow_name: "test",
        timestamp: "2025-01-01T00:00:00Z",
      };
      const stepEvent = {
        type: "step_start",
        run_id: "run-1",
        step: "analyze",
        timestamp: "2025-01-01T00:00:01Z",
      };

      act(() => {
        FlakySocket.instances[0]!.onopen?.();
        FlakySocket.instances[0]!.onmessage?.({ data: JSON.stringify(startEvent) });
        FlakySocket.instances[0]!.onmessage?.({ data: JSON.stringify(stepEvent) });
      });

      expect(result.current.reconnecting).toBe(false);
      expect(result.current.reconnectAttempt).toBe(0);
      expect(result.current.events).toHaveLength(2);

      // First disconnect -> immediately reports attempt 1 of 5 (1s backoff)
      act(() => {
        FlakySocket.instances[0]!.onclose?.();
      });
      expect(result.current.reconnecting).toBe(true);
      expect(result.current.reconnectAttempt).toBe(1);
      expect(result.current.maxReconnectAttempts).toBe(5);
      expect(result.current.workflowStatus).toBe("running");

      // Advance 1s to trigger attempt 1 socket creation, then fail it -> attempt 2 (2s backoff)
      act(() => {
        vi.advanceTimersByTime(1000);
      });
      expect(FlakySocket.instances).toHaveLength(2);

      act(() => {
        FlakySocket.instances[1]!.onclose?.();
      });
      expect(result.current.reconnecting).toBe(true);
      expect(result.current.reconnectAttempt).toBe(2);

      // Advance 2s to trigger attempt 2 socket creation, then open successfully
      act(() => {
        vi.advanceTimersByTime(2000);
      });
      expect(FlakySocket.instances).toHaveLength(3);

      act(() => {
        FlakySocket.instances[2]!.onopen?.();
      });
      expect(result.current.reconnecting).toBe(false);
      expect(result.current.reconnectAttempt).toBe(0);

      // Server replays buffered events plus a new step_end -> no duplicates
      act(() => {
        FlakySocket.instances[2]!.onmessage?.({ data: JSON.stringify(startEvent) });
        FlakySocket.instances[2]!.onmessage?.({ data: JSON.stringify(stepEvent) });
        FlakySocket.instances[2]!.onmessage?.({
          data: JSON.stringify({
            type: "step_end",
            run_id: "run-1",
            step: "analyze",
            status: "success",
            timestamp: "2025-01-01T00:00:02Z",
          }),
        });
      });

      expect(result.current.events).toHaveLength(3);
      expect(result.current.stepStates.get("analyze")?.status).toBe("success");
    } finally {
      vi.useRealTimers();
    }
  });

  it("does not enter reconnecting state or overwrite terminal status when a finished run closes its socket", () => {
    class ClosingSocket {
      static readonly instances: ClosingSocket[] = [];
      onopen: (() => void) | null = null;
      onmessage: ((evt: { data: string }) => void) | null = null;
      onclose: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(_url: string) {
        ClosingSocket.instances.push(this);
      }
      close() {}
    }
    vi.stubGlobal("WebSocket", ClosingSocket);
    vi.useFakeTimers();
    try {
      const { result } = renderHook(() => useWorkflowStream("run-1"));

      act(() => {
        ClosingSocket.instances[0]!.onmessage?.({
          data: JSON.stringify({
            type: "workflow_end",
            run_id: "run-1",
            status: "success",
            timestamp: "2025-01-01T00:00:03Z",
          }),
        });
        // Immediate socket close right after terminal event
        ClosingSocket.instances[0]!.onclose?.();
      });

      expect(result.current.workflowStatus).toBe("completed");
      expect(result.current.reconnecting).toBe(false);
      expect(result.current.reconnectAttempt).toBe(0);
      expect(result.current.error).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it("cancels any pending retry timer when unmounted", () => {
    class PendingSocket {
      static readonly instances: PendingSocket[] = [];
      onopen: (() => void) | null = null;
      onmessage: ((evt: { data: string }) => void) | null = null;
      onclose: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(_url: string) {
        PendingSocket.instances.push(this);
      }
      close() {}
    }
    vi.stubGlobal("WebSocket", PendingSocket);
    vi.useFakeTimers();
    try {
      const { unmount } = renderHook(() => useWorkflowStream("run-1"));
      expect(PendingSocket.instances).toHaveLength(1);

      // Schedule a retry timer (1s)
      act(() => {
        PendingSocket.instances[0]!.onclose?.();
      });

      // Unmount before the timer fires -> close() must cancel the timer
      unmount();

      act(() => {
        vi.advanceTimersByTime(60_000);
      });

      expect(PendingSocket.instances).toHaveLength(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("fetches pending approvals on mount, tracks needsApproval, and submits decisions", async () => {
    const pendingItem = {
      approval_id: "apr-1",
      run_id: "run-1",
      tool_name: "file_write",
      call_id: "call-1",
      step_name: "apply_patch",
      arguments: { path: "src/app.py", content: "token=[REDACTED]" },
      arguments_truncated: true,
      truncated_keys: ["content"],
      created_at: "2025-01-01T00:00:01Z",
      expires_at: "2099-01-01T00:30:00Z",
    };

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/runs/run-1/approvals") && (!init || !init.method || init.method === "GET")) {
        return new Response(
          JSON.stringify({ run_id: "run-1", approvals: [pendingItem] }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/api/runs/run-1/approvals/apr-1") && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            approval_id: "apr-1",
            run_id: "run-1",
            tool_name: "file_write",
            step_name: "apply_patch",
            decision: "approved",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response("Not Found", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const { result } = renderHook(() => useWorkflowStream("run-1"));

    // Simulate step start and let mount fetch settle
    await act(async () => {
      MockWebSocket.instances[0]!.simulateMessage({
        type: "step_start",
        run_id: "run-1",
        step: "apply_patch",
        timestamp: "2025-01-01T00:00:01Z",
      });
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(result.current.pendingApprovals).toHaveLength(1);
    expect(result.current.pendingApprovals?.[0]?.approval_id).toBe("apr-1");
    expect(result.current.stepStates.get("apply_patch")?.needsApproval).toBe(true);

    // Approve the tool call
    await act(async () => {
      await result.current.decideApproval?.("apr-1", "approved");
    });

    expect(result.current.pendingApprovals).toHaveLength(0);
    expect(result.current.stepStates.get("apply_patch")?.needsApproval).toBe(false);
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/runs/run-1/approvals/apr-1"),
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ decision: "approved" }),
      })
    );
  });

  it("handles approval_decision denied and 409 conflict by refreshing approvals", async () => {
    let getCalls = 0;
    let postAttempted = false;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/runs/run-1/approvals")) {
        getCalls += 1;
        const approvals = !postAttempted
          ? [
              {
                approval_id: "apr-stale",
                run_id: "run-1",
                tool_name: "shell_exec",
                call_id: "call-2",
                step_name: "run_cmd",
                arguments: { command: "rm -rf /tmp/x" },
                arguments_truncated: false,
                truncated_keys: [],
                created_at: "2025-01-01T00:00:01Z",
                expires_at: null,
              },
            ]
          : [];
        return new Response(
          JSON.stringify({ run_id: "run-1", approvals }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      }
      if (url.endsWith("/api/runs/run-1/approvals/apr-stale") && init?.method === "POST") {
        postAttempted = true;
        return new Response(
          JSON.stringify({ detail: "Approval already decided or timed out" }),
          { status: 409, headers: { "Content-Type": "application/json" } }
        );
      }
      return new Response("Not Found", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const { result } = renderHook(() => useWorkflowStream("run-1"));

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(result.current.pendingApprovals).toHaveLength(1);

    const getCallsBefore = getCalls;
    await act(async () => {
      await result.current.decideApproval?.("apr-stale", "denied");
      await Promise.resolve();
    });

    // 409 triggers a refresh which clears the stale item without error state or toast
    expect(result.current.pendingApprovals).toHaveLength(0);
    expect(result.current.approvalError).toBeNull();
    expect(mockToastError).not.toHaveBeenCalled();
    expect(getCalls).toBeGreaterThan(getCallsBefore);

    // approval_decision event with denied sets resolvedApproval
    act(() => {
      MockWebSocket.instances[0]!.simulateMessage({
        type: "approval_decision",
        run_id: "run-1",
        approval_id: "apr-3",
        call_id: "call-3",
        tool_name: "shell_exec",
        agent_or_step: "run_cmd",
        decision: "denied",
        timestamp: "2025-01-01T00:00:05Z",
      });
    });

    expect(result.current.resolvedApproval).toMatchObject({
      approvalId: "apr-3",
      toolName: "shell_exec",
      stepName: "run_cmd",
      state: "denied",
    });
  });

  it("tracks submittingApproval tuple with decision kind while in flight", async () => {
    const pendingItem = {
      approval_id: "apr-deny-1",
      run_id: "run-1",
      tool_name: "shell_exec",
      call_id: "call-deny-1",
      step_name: "run_cmd",
      arguments: { command: "rm -rf /tmp/x" },
      arguments_truncated: false,
      truncated_keys: [],
      created_at: "2025-01-01T00:00:01Z",
      expires_at: null,
    };

    let resolvePost!: (res: Response) => void;
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/runs/run-1/approvals")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ run_id: "run-1", approvals: [pendingItem] }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          )
        );
      }
      if (url.endsWith("/api/runs/run-1/approvals/apr-deny-1") && init?.method === "POST") {
        return new Promise<Response>((resolve) => {
          resolvePost = resolve;
        });
      }
      return Promise.resolve(new Response("Not Found", { status: 404 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const { result } = renderHook(() => useWorkflowStream("run-1"));

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    let pendingPromise!: Promise<void>;
    act(() => {
      pendingPromise = result.current.decideApproval!("apr-deny-1", "denied");
    });

    expect(result.current.submittingApproval).toEqual({
      id: "apr-deny-1",
      decision: "denied",
    });

    await act(async () => {
      resolvePost(
        new Response(
          JSON.stringify({
            approval_id: "apr-deny-1",
            run_id: "run-1",
            tool_name: "shell_exec",
            step_name: "run_cmd",
            decision: "denied",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );
      await pendingPromise;
    });

    expect(result.current.submittingApproval).toBeNull();
    expect(result.current.resolvedApproval).toMatchObject({
      approvalId: "apr-deny-1",
      state: "denied",
    });
  });

  it.each([
    {
      label: "HTTP 500",
      decision: "denied" as const,
      makeFailure: () =>
        Promise.resolve(
          new Response(JSON.stringify({ detail: "backend exploded" }), {
            status: 500,
            headers: { "Content-Type": "application/json" },
          })
        ),
    },
    {
      label: "HTTP 403",
      decision: "approved" as const,
      makeFailure: () =>
        Promise.resolve(
          new Response(JSON.stringify({ detail: "forbidden" }), {
            status: 403,
            headers: { "Content-Type": "application/json" },
          })
        ),
    },
    {
      label: "network error",
      decision: "denied" as const,
      makeFailure: () => Promise.reject(new TypeError("Failed to fetch")),
    },
  ])(
    "stores approvalError, fires toastFailure, and refreshes approvals on $label",
    async ({ decision, makeFailure }) => {
      const pendingItem = {
        approval_id: "apr-err",
        run_id: "run-1",
        tool_name: "file_write",
        call_id: "call-err",
        step_name: "apply_patch",
        arguments: { path: "a.py" },
        arguments_truncated: false,
        truncated_keys: [],
        created_at: "2025-01-01T00:00:01Z",
        expires_at: null,
      };
      let getCalls = 0;
      const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/api/runs/run-1/approvals")) {
          getCalls += 1;
          return Promise.resolve(
            new Response(
              JSON.stringify({ run_id: "run-1", approvals: [pendingItem] }),
              { status: 200, headers: { "Content-Type": "application/json" } }
            )
          );
        }
        if (url.endsWith("/api/runs/run-1/approvals/apr-err") && init?.method === "POST") {
          return makeFailure();
        }
        return Promise.resolve(new Response("Not Found", { status: 404 }));
      });
      vi.stubGlobal("fetch", fetchMock);

      const { result } = renderHook(() => useWorkflowStream("run-1"));
      await act(async () => {
        await Promise.resolve();
        await Promise.resolve();
      });

      const getCallsBefore = getCalls;
      await act(async () => {
        await result.current.decideApproval!("apr-err", decision);
      });

      expect(result.current.submittingApproval).toBeNull();
      expect(result.current.approvalError).toMatchObject({
        approvalId: "apr-err",
        decision,
      });
      expect(result.current.approvalError?.error).toBeInstanceOf(Error);
      expect(mockToastError).toHaveBeenCalledTimes(1);
      expect(getCalls).toBeGreaterThan(getCallsBefore);
      expect(result.current.pendingApprovals).toHaveLength(1);
    }
  );

  it("clears approvalError when retrying, when approval_decision resolves it, or when runId changes", async () => {
    const pendingItem = {
      approval_id: "apr-clear",
      run_id: "run-1",
      tool_name: "file_write",
      call_id: "call-clear",
      step_name: "apply_patch",
      arguments: {},
      arguments_truncated: false,
      truncated_keys: [],
      created_at: "2025-01-01T00:00:01Z",
      expires_at: null,
    };

    let postCount = 0;
    let resolveRetry!: (res: Response) => void;
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/approvals")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ run_id: "run-1", approvals: [pendingItem] }),
            { status: 200, headers: { "Content-Type": "application/json" } }
          )
        );
      }
      if (url.endsWith("/approvals/apr-clear") && init?.method === "POST") {
        postCount += 1;
        if (postCount === 1) {
          return Promise.resolve(
            new Response(JSON.stringify({ detail: "server error" }), {
              status: 500,
              headers: { "Content-Type": "application/json" },
            })
          );
        }
        return new Promise<Response>((resolve) => {
          resolveRetry = resolve;
        });
      }
      return Promise.resolve(new Response("Not Found", { status: 404 }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const { result, rerender } = renderHook(
      ({ id }: { id: string | null }) => useWorkflowStream(id),
      { initialProps: { id: "run-1" as string | null } }
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    // 1. First failure populates approvalError
    await act(async () => {
      await result.current.decideApproval!("apr-clear", "denied");
    });
    expect(result.current.approvalError?.approvalId).toBe("apr-clear");

    // 2. Starting a retry immediately clears approvalError while in flight
    let retryPromise!: Promise<void>;
    act(() => {
      retryPromise = result.current.decideApproval!("apr-clear", "denied");
    });
    expect(result.current.approvalError).toBeNull();
    expect(result.current.submittingApproval).toEqual({
      id: "apr-clear",
      decision: "denied",
    });

    // Fail the retry too so we can test resolution clearing
    await act(async () => {
      resolveRetry(
        new Response(JSON.stringify({ detail: "still failing" }), {
          status: 500,
          headers: { "Content-Type": "application/json" },
        })
      );
      await retryPromise;
    });
    expect(result.current.approvalError?.approvalId).toBe("apr-clear");

    // 3. approval_decision event clears approvalError
    act(() => {
      MockWebSocket.instances[0]!.simulateMessage({
        type: "approval_decision",
        run_id: "run-1",
        approval_id: "apr-clear",
        call_id: "call-clear",
        tool_name: "file_write",
        agent_or_step: "apply_patch",
        decision: "denied",
        timestamp: "2025-01-01T00:00:05Z",
      });
    });
    expect(result.current.approvalError).toBeNull();

    // 4. Trigger another error, then switch runId -> approvalError clears
    postCount = 0;
    await act(async () => {
      await result.current.decideApproval!("apr-clear", "approved");
    });
    expect(result.current.approvalError?.approvalId).toBe("apr-clear");

    await act(async () => {
      rerender({ id: "run-2" });
      await Promise.resolve();
    });
    expect(result.current.approvalError).toBeNull();
    expect(result.current.submittingApproval).toBeNull();
  });
});
