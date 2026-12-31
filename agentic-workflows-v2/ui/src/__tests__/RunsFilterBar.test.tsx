import { createRef } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import RunsFilterBar, { type RunsFilterBarProps } from "../pages/runs/RunsFilterBar";

function makeProps(overrides: Partial<RunsFilterBarProps> = {}): RunsFilterBarProps {
  return {
    runs: [],
    counts: { all: 10, success: 6, failed: 4, running: 0, cancelled: 0 },
    hasScopedCounts: true,
    totalMatched: 10,
    filter: "all",
    onFilterChange: vi.fn(),
    workflowFilter: "all",
    onWorkflowFilterChange: vi.fn(),
    workflowNames: ["release-deploy"],
    dateRange: "all",
    onDateRangeChange: vi.fn(),
    liveTail: true,
    onLiveTailChange: vi.fn(),
    apiDown: false,
    query: "",
    onQueryChange: vi.fn(),
    filteredCount: 0,
    inputRef: createRef<HTMLInputElement>(),
    ...overrides,
  };
}

describe("RunsFilterBar", () => {
  it("hides the inline Clear search button when query is empty", () => {
    render(
      <MemoryRouter>
        <RunsFilterBar {...makeProps({ query: "" })} />
      </MemoryRouter>,
    );

    expect(screen.queryByRole("button", { name: "Clear search" })).not.toBeInTheDocument();
  });

  it("renders an accessible Clear search button when query is non-empty, clears only search, and focuses input", () => {
    const onClearQuery = vi.fn();
    const onClearFilters = vi.fn();
    const onFilterChange = vi.fn();
    const inputRef = createRef<HTMLInputElement>();

    render(
      <MemoryRouter>
        <RunsFilterBar
          {...makeProps({
            query: "timeout",
            filter: "failed",
            onClearQuery,
            onClearFilters,
            onFilterChange,
            inputRef,
          })}
        />
      </MemoryRouter>,
    );

    const clearBtn = screen.getByRole("button", { name: "Clear search" });
    fireEvent.click(clearBtn);

    expect(onClearQuery).toHaveBeenCalledTimes(1);
    expect(onClearFilters).not.toHaveBeenCalled();
    expect(onFilterChange).not.toHaveBeenCalled();
    expect(inputRef.current).toHaveFocus();
  });

  it("falls back to onQueryChange('') when onClearQuery is not provided", () => {
    const onQueryChange = vi.fn();
    const inputRef = createRef<HTMLInputElement>();

    render(
      <MemoryRouter>
        <RunsFilterBar
          {...makeProps({
            query: "abc",
            onQueryChange,
            inputRef,
          })}
        />
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Clear search" }));

    expect(onQueryChange).toHaveBeenCalledWith("");
    expect(inputRef.current).toHaveFocus();
  });
});
