import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { renderHook, act } from "@testing-library/react";
import { useNodeConfigUpdate } from "../hooks/useNodeConfigUpdate";

class MockWebSocket {
  static readonly instances: MockWebSocket[] = [];
  static readonly OPEN = 1;
  onopen: (() => void) | null = null;
  onclose: (() => void) | null = null;
  onerror: ((e: unknown) => void) | null = null;
  readyState = 0;
  readonly sent: string[] = [];

  constructor(readonly url: string) {
    MockWebSocket.instances.push(this);
  }

  send(data: string) {
    this.sent.push(data);
  }

  // Like a browser: close() returns immediately, onclose fires later and
  // only if a handler is still attached at that point.
  close() {
    this.readyState = 3;
    setTimeout(() => this.onclose?.(), 0);
  }
}

describe("useNodeConfigUpdate", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    MockWebSocket.instances.length = 0;
    vi.stubGlobal("WebSocket", MockWebSocket);
    vi.spyOn(console, "log").mockImplementation(() => {});
    vi.spyOn(console, "warn").mockImplementation(() => {});
    vi.spyOn(console, "error").mockImplementation(() => {});
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("does not reconnect after unmount", () => {
    const { unmount } = renderHook(() => useNodeConfigUpdate({ runId: "run-1" }));
    expect(MockWebSocket.instances).toHaveLength(1);

    unmount();
    act(() => {
      vi.advanceTimersByTime(10_000);
    });

    expect(MockWebSocket.instances).toHaveLength(1);
  });

  it("does not reopen the old run's socket when runId changes", () => {
    const { rerender } = renderHook(
      ({ runId }) => useNodeConfigUpdate({ runId }),
      { initialProps: { runId: "run-1" } },
    );

    rerender({ runId: "run-2" });
    act(() => {
      vi.advanceTimersByTime(10_000);
    });

    const urls = MockWebSocket.instances.map((s) => s.url);
    expect(urls).toHaveLength(2);
    expect(urls.filter((u) => u.endsWith("/run-1"))).toHaveLength(1);
    expect(urls.filter((u) => u.endsWith("/run-2"))).toHaveLength(1);
  });

  it("still reconnects after an unexpected close while mounted", () => {
    renderHook(() => useNodeConfigUpdate({ runId: "run-1" }));
    act(() => {
      MockWebSocket.instances[0]?.onclose?.();
      vi.advanceTimersByTime(3000);
    });
    expect(MockWebSocket.instances).toHaveLength(2);
  });

  it("does not log the node config (may hold a system prompt)", () => {
    const { result } = renderHook(() => useNodeConfigUpdate({ runId: "run-1" }));
    const ws = MockWebSocket.instances[0];
    if (!ws) throw new Error("socket not created");
    ws.readyState = MockWebSocket.OPEN;

    act(() => {
      result.current.updateNodeConfig("step-a", {
        system_prompt: "SECRET-PROMPT-TEXT",
        model: "m",
      });
    });

    expect(ws.sent).toHaveLength(1);
    const logged = JSON.stringify(
      [console.log, console.warn, console.error].flatMap(
        (fn) => vi.mocked(fn).mock.calls,
      ),
    );
    expect(logged).not.toContain("SECRET-PROMPT-TEXT");
    expect(logged).toContain("step-a");
  });
});
