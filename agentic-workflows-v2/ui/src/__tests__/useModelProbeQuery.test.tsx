import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ModelProbeResponse } from "../api/types";
import {
  MODEL_CONTEXT_QUERY_KEYS,
  MODEL_PROBE_QUERY_KEY,
  invalidateModelContext,
  useModelContextRescan,
  useModelProbeQuery,
} from "../hooks/useModelProbeQuery";

const mockProbeModels = vi.fn();
const mockHealthCheck = vi.fn();

vi.mock("../api/client", async () => {
  const actual = await vi.importActual("../api/client");
  return {
    ...actual,
    probeModels: (...args: unknown[]) => mockProbeModels(...args),
    healthCheck: () => mockHealthCheck(),
  };
});

const PROBE_RESPONSE: ModelProbeResponse = {
  available_providers: ["anthropic"],
  unavailable_providers: [],
  tier_defaults: { "1": "anthropic:claude-haiku-4-5" },
  no_llm_mode: false,
  models: [
    {
      id: "anthropic:claude-haiku-4-5",
      provider: "anthropic",
      tier: 1,
      available: true,
      price_label: "paid",
    },
  ],
};

function ProbeConsumer({
  label,
  enabled,
}: Readonly<{ label: string; enabled?: boolean }>) {
  const query = useModelProbeQuery(enabled === undefined ? undefined : { enabled });
  return (
    <div data-testid={label}>
      {query.data ? query.data.models.map((m) => m.id).join(",") : "empty"}
    </div>
  );
}

describe("useModelProbeQuery", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockHealthCheck.mockResolvedValue({ status: "ok", version: "test" });
    mockProbeModels.mockResolvedValue(PROBE_RESPONSE);
  });

  it("fetches on mount by default and reuses cached probe across remounts within staleTime", async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    const { rerender } = render(
      <QueryClientProvider client={queryClient}>
        <ProbeConsumer label="packs" />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("packs")).toHaveTextContent(
        "anthropic:claude-haiku-4-5",
      );
    });
    expect(mockProbeModels).toHaveBeenCalledTimes(1);

    // Switch to another route/consumer within the 60s staleTime window.
    rerender(
      <QueryClientProvider client={queryClient}>
        <ProbeConsumer label="playground" />
      </QueryClientProvider>,
    );

    expect(screen.getByTestId("playground")).toHaveTextContent(
      "anthropic:claude-haiku-4-5",
    );
    expect(mockProbeModels).toHaveBeenCalledTimes(1);
  });

  it("supports { enabled: false } for lazy consumers", async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <ProbeConsumer label="collapsed" enabled={false} />
      </QueryClientProvider>,
    );

    await waitFor(() => expect(mockHealthCheck).toHaveBeenCalledTimes(1));
    expect(mockProbeModels).not.toHaveBeenCalled();
    expect(screen.getByTestId("collapsed")).toHaveTextContent("empty");
  });

  it("does not trigger probe requests when apiDown is true", async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    mockHealthCheck.mockRejectedValue(new TypeError("Failed to fetch"));
    // Seed the shared health cache in error state so apiDown is true on mount.
    await queryClient
      .fetchQuery({
        queryKey: ["backend-health"],
        queryFn: () => mockHealthCheck(),
      })
      .catch(() => undefined);

    render(
      <QueryClientProvider client={queryClient}>
        <ProbeConsumer label="offline" />
      </QueryClientProvider>,
    );

    // Flush microtasks and verify probeModels was not called while apiDown is true.
    await Promise.resolve();
    expect(mockProbeModels).not.toHaveBeenCalled();
    expect(screen.getByTestId("offline")).toHaveTextContent("empty");
  });

  it("invalidates all dependent model context query keys", async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const spy = vi.spyOn(queryClient, "invalidateQueries");

    await invalidateModelContext(queryClient);

    expect(spy).toHaveBeenCalledTimes(MODEL_CONTEXT_QUERY_KEYS.length);
    for (const queryKey of [
      MODEL_PROBE_QUERY_KEY,
      ["tier-settings"],
      ["model-packs"],
      ["provider-settings"],
      ["hardware-override"],
      ["model-recommendations"],
    ]) {
      expect(spy).toHaveBeenCalledWith({ queryKey });
    }
  });
});

function RescanConsumer({
  extraBusy,
}: Readonly<{ extraBusy?: boolean }>) {
  const { busy, rescan } = useModelContextRescan(extraBusy);
  return (
    <button type="button" onClick={rescan} data-busy={String(busy)}>
      rescan
    </button>
  );
}

describe("useModelContextRescan", () => {
  it("reflects extraBusy and invalidates all model-context queries when rescan is called", async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const spy = vi.spyOn(queryClient, "invalidateQueries");

    const { rerender } = render(
      <QueryClientProvider client={queryClient}>
        <RescanConsumer extraBusy={false} />
      </QueryClientProvider>,
    );

    const button = screen.getByRole("button", { name: "rescan" });
    expect(button).toHaveAttribute("data-busy", "false");

    rerender(
      <QueryClientProvider client={queryClient}>
        <RescanConsumer extraBusy={true} />
      </QueryClientProvider>,
    );
    expect(button).toHaveAttribute("data-busy", "true");

    fireEvent.click(button);
    await waitFor(() => {
      expect(spy).toHaveBeenCalledTimes(MODEL_CONTEXT_QUERY_KEYS.length);
    });
    for (const queryKey of MODEL_CONTEXT_QUERY_KEYS) {
      expect(spy).toHaveBeenCalledWith({ queryKey });
    }
  });
});

