import { createElement, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useBulkCancelRuns, useBulkDeleteRuns } from "../hooks/useRuns";

const mockBulkCancelRuns = vi.fn();
const mockBulkDeleteRuns = vi.fn();

vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>("../api/client");
  return {
    ...actual,
    bulkCancelRuns: (...args: unknown[]) => mockBulkCancelRuns(...args),
    bulkDeleteRuns: (...args: unknown[]) => mockBulkDeleteRuns(...args),
  };
});

describe("useBulkCancelRuns and useBulkDeleteRuns cache invalidation", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  function makeWrapper(queryClient: QueryClient) {
    return function Wrapper({ children }: { children: ReactNode }) {
      return createElement(QueryClientProvider, { client: queryClient }, children);
    };
  }

  it("invalidates both runs and runs-summary caches after bulk cancel", async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    mockBulkCancelRuns.mockResolvedValue({
      succeeded: [{ id: "run-1", status: "succeeded" }],
      skipped: [],
      failed: [],
      total: 1,
      succeeded_count: 1,
      skipped_count: 0,
      failed_count: 0,
    });

    const { result } = renderHook(() => useBulkCancelRuns(), {
      wrapper: makeWrapper(queryClient),
    });

    await result.current.mutateAsync(["run-1"]);

    await waitFor(() => {
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["runs"] });
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["runs-summary"] });
    });
  });

  it("invalidates both runs and runs-summary caches after bulk delete", async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    mockBulkDeleteRuns.mockResolvedValue({
      succeeded: [{ id: "run-1.json", status: "succeeded" }],
      skipped: [],
      failed: [],
      total: 1,
      succeeded_count: 1,
      skipped_count: 0,
      failed_count: 0,
    });

    const { result } = renderHook(() => useBulkDeleteRuns(), {
      wrapper: makeWrapper(queryClient),
    });

    await result.current.mutateAsync(["run-1.json"]);

    await waitFor(() => {
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["runs"] });
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["runs-summary"] });
    });
  });
});
