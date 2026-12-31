import { act, renderHook } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useRunsFilters } from "../pages/runs/useRunsFilters";

function createWrapper(initialEntries: string[]) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <MemoryRouter initialEntries={initialEntries}>{children}</MemoryRouter>;
  };
}

function useFiltersWithLocation() {
  const filters = useRunsFilters(undefined, ["release-deploy", "code_review"]);
  const location = useLocation();
  return { filters, location };
}

describe("useRunsFilters", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("initializes cleanly with no query parameters and omits defaults on write", () => {
    const { result } = renderHook(() => useFiltersWithLocation(), {
      wrapper: createWrapper(["/runs"]),
    });

    expect(result.current.filters.filter).toBe("all");
    expect(result.current.filters.workflowFilter).toBe("all");
    expect(result.current.filters.dateRange).toBe("all");
    expect(result.current.filters.query).toBe("");
    expect(result.current.filters.debouncedQuery).toBe("");
    expect(result.current.location.search).toBe("");

    act(() => {
      result.current.filters.setFilter("failed");
    });
    act(() => {
      result.current.filters.setWorkflowFilter("release-deploy");
    });
    act(() => {
      result.current.filters.setDateRange("7d");
    });

    const params = new URLSearchParams(result.current.location.search);
    expect(params.get("status")).toBe("failed");
    expect(params.get("workflow")).toBe("release-deploy");
    expect(params.get("range")).toBe("7d");

    act(() => {
      result.current.filters.setFilter("all");
    });
    act(() => {
      result.current.filters.setWorkflowFilter("all");
    });
    act(() => {
      result.current.filters.setDateRange("all");
    });

    expect(result.current.location.search).toBe("");
  });

  it("sanitizes unknown or invalid URL parameter values back to defaults", () => {
    const { result } = renderHook(() => useFiltersWithLocation(), {
      wrapper: createWrapper(["/runs?status=bogus&range=99y&workflow=all&q=%20%20"]),
    });

    expect(result.current.filters.filter).toBe("all");
    expect(result.current.filters.dateRange).toBe("all");
    expect(result.current.filters.workflowFilter).toBe("all");
    expect(result.current.filters.query).toBe("");
    expect(result.current.filters.debouncedQuery).toBe("");
    expect(result.current.filters.hasActiveFilters).toBe(false);
  });

  it("initializes bookmarked filters immediately including debouncedQuery and workflowNames", () => {
    const { result } = renderHook(
      () => {
        const filters = useRunsFilters(undefined, undefined);
        const location = useLocation();
        return { filters, location };
      },
      {
        wrapper: createWrapper([
          "/runs?status=failed&workflow=custom-bookmarked&range=24h&q=timeout",
        ]),
      },
    );

    expect(result.current.filters.filter).toBe("failed");
    expect(result.current.filters.workflowFilter).toBe("custom-bookmarked");
    expect(result.current.filters.dateRange).toBe("24h");
    expect(result.current.filters.query).toBe("timeout");
    expect(result.current.filters.debouncedQuery).toBe("timeout");
    expect(result.current.filters.workflowNames).toContain("custom-bookmarked");
  });

  it("syncs debounced search text with replace: true and preserves unrelated query params", () => {
    vi.useFakeTimers();

    const { result } = renderHook(() => useFiltersWithLocation(), {
      wrapper: createWrapper(["/runs?tab=triage"]),
    });

    const initialKey = result.current.location.key;

    act(() => {
      result.current.filters.setQuery("time");
    });
    expect(result.current.filters.query).toBe("time");
    expect(result.current.filters.debouncedQuery).toBe("");
    expect(result.current.location.search).toBe("?tab=triage");

    act(() => {
      vi.advanceTimersByTime(200);
    });

    expect(result.current.filters.debouncedQuery).toBe("time");
    const params = new URLSearchParams(result.current.location.search);
    expect(params.get("q")).toBe("time");
    expect(params.get("tab")).toBe("triage");
    // replace: true still updates location search without losing unrelated params.
    expect(result.current.location.key).not.toBe(initialKey);

    act(() => {
      result.current.filters.clearQuery();
    });

    expect(result.current.filters.query).toBe("");
    expect(result.current.filters.debouncedQuery).toBe("");
    expect(result.current.location.search).toBe("?tab=triage");
  });

  it("preserves unrelated query parameters when clearing all filters", () => {
    const { result } = renderHook(() => useFiltersWithLocation(), {
      wrapper: createWrapper([
        "/runs?status=failed&workflow=release-deploy&range=7d&q=err&utm_source=slack",
      ]),
    });

    act(() => {
      result.current.filters.clearFilters();
    });

    expect(result.current.filters.filter).toBe("all");
    expect(result.current.filters.workflowFilter).toBe("all");
    expect(result.current.filters.dateRange).toBe("all");
    expect(result.current.filters.query).toBe("");
    expect(result.current.filters.debouncedQuery).toBe("");
    expect(result.current.location.search).toBe("?utm_source=slack");
  });
});
