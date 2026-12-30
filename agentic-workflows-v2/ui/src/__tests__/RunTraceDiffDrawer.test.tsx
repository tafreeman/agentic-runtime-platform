import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import RunTraceDiffDrawer from "../components/runs/RunTraceDiffDrawer";
import type { RunDetail } from "../api/types";

const mockUseRunDetail = vi.fn();

vi.mock("../hooks/useRuns", () => ({
  useRunDetail: (...args: unknown[]) => mockUseRunDetail(...args),
}));

const RUN_A: RunDetail = {
  run_id: "run_8a4f2c",
  workflow_name: "code_review_pipeline",
  status: "success",
  success_rate: 1,
  total_duration_ms: 3800,
  step_count: 3,
  failed_step_count: 0,
  start_time: "2026-01-01T00:00:00Z",
  end_time: "2026-01-01T00:00:03Z",
  steps: [
    {
      step_name: "fetch_context",
      status: "success",
      model_used: "gpt-4o-mini",
      tier: 1,
      duration_ms: 420,
      tokens_used: 600,
      input: { repo: "runtime" },
      output: { files: 3 },
      error: null,
    },
    {
      step_name: "analyze_diff",
      status: "success",
      model_used: "gpt-4o-mini",
      tier: 1,
      duration_ms: 1900,
      tokens_used: 2400,
      input: { mode: "fast" },
      output: { severity: "low", confidence_score: 0.72 },
      error: null,
    },
    {
      step_name: "legacy_cleanup",
      status: "success",
      model_used: "gpt-4o-mini",
      tier: 1,
      duration_ms: 300,
      tokens_used: 120,
      input: {},
      output: { cleaned: true },
      error: null,
    },
  ],
  extra: {},
};

const RUN_B: RunDetail = {
  run_id: "run_9b1e7d",
  workflow_name: "code_review_pipeline",
  status: "failed",
  success_rate: 0.67,
  total_duration_ms: 5100,
  step_count: 3,
  failed_step_count: 1,
  start_time: "2026-01-01T00:01:00Z",
  end_time: "2026-01-01T00:01:05Z",
  steps: [
    {
      step_name: "fetch_context",
      status: "success",
      model_used: "gpt-4o-mini",
      tier: 1,
      duration_ms: 415,
      tokens_used: 600,
      input: { repo: "runtime" },
      output: { files: 3 },
      error: null,
    },
    {
      step_name: "analyze_diff",
      status: "failed",
      model_used: "claude-3-5-sonnet",
      tier: 2,
      duration_ms: 3200,
      tokens_used: 4150,
      input: { mode: "deep" },
      output: { severity: "medium", confidence_score: 0.94 },
      error: "Rate limit exceeded",
    },
    {
      step_name: "post_summary",
      status: "success",
      model_used: "claude-3-5-sonnet",
      tier: 2,
      duration_ms: 500,
      tokens_used: 350,
      input: {},
      output: { posted: true },
      error: null,
    },
  ],
  extra: {
    forked_from_run: "run_8a4f2c",
    forked_from_step: "analyze_diff",
  },
};

function mockLoadedPair() {
  mockUseRunDetail.mockImplementation((filename: string) => ({
    data: filename === "run_a.json" ? RUN_A : RUN_B,
    isLoading: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  }));
}

describe("RunTraceDiffDrawer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("loads both runs in parallel via useRunDetail and shows summary + aligned steps", () => {
    mockLoadedPair();
    const onSwap = vi.fn();
    const onClose = vi.fn();

    render(
      <RunTraceDiffDrawer
        runA="run_a.json"
        runB="run_b.json"
        onSwap={onSwap}
        onClose={onClose}
      />
    );

    expect(mockUseRunDetail).toHaveBeenCalledWith("run_a.json");
    expect(mockUseRunDetail).toHaveBeenCalledWith("run_b.json");

    expect(screen.getByTestId("trace-diff-subtitle")).toHaveTextContent(
      "A: run_8a4f2c (parent) vs B: run_9b1e7d (fork at analyze_diff)"
    );

    const summary = screen.getByTestId("trace-diff-summary");
    expect(summary).toHaveTextContent("3.8s → 5.1s");
    expect(summary).toHaveTextContent("(+1.3s)");
    expect(summary).toHaveTextContent("3,120 → 5,100");
    expect(summary).toHaveTextContent("(+1,980)");
    expect(summary).toHaveTextContent("3 → 3");
    expect(summary).toHaveTextContent("Failed: 0 → 1");

    // All 4 aligned steps appear (fetch_context, analyze_diff, legacy_cleanup only in A, post_summary only in B).
    expect(screen.getByTestId("trace-diff-step-fetch_context")).toBeInTheDocument();
    expect(screen.getByTestId("trace-diff-step-analyze_diff")).toBeInTheDocument();
    expect(screen.getByTestId("trace-diff-step-legacy_cleanup")).toHaveTextContent("Only in A");
    expect(screen.getByTestId("trace-diff-step-post_summary")).toHaveTextContent("Only in B");
  });

  it("auto-expands the fork point step and switches between Output, Input, Error, and Split views", () => {
    mockLoadedPair();

    render(
      <RunTraceDiffDrawer
        runA="run_a.json"
        runB="run_b.json"
        onSwap={vi.fn()}
        onClose={vi.fn()}
      />
    );

    const stepBody = screen.getByTestId("step-diff-body-analyze_diff");
    expect(stepBody).toHaveTextContent("gpt-4o-mini (T1) → claude-3-5-sonnet (T2)");
    expect(stepBody).toHaveTextContent("1.9s → 3.2s");
    expect(stepBody).toHaveTextContent("2,400 → 4,150");

    // Default Output tab shows line-by-line JSON diff.
    const diffLines = screen.getByTestId("step-diff-lines-analyze_diff");
    expect(diffLines).toHaveTextContent('- "severity": "low",');
    expect(diffLines).toHaveTextContent('+ "severity": "medium",');

    // Switch to Input tab.
    fireEvent.click(within(stepBody).getByRole("tab", { name: /Input/i }));
    expect(screen.getByTestId("step-diff-lines-analyze_diff")).toHaveTextContent(
      '- "mode": "fast"'
    );
    expect(screen.getByTestId("step-diff-lines-analyze_diff")).toHaveTextContent(
      '+ "mode": "deep"'
    );

    // Switch to Error tab.
    fireEvent.click(within(stepBody).getByRole("tab", { name: /Error/i }));
    expect(screen.getByTestId("step-diff-lines-analyze_diff")).toHaveTextContent(
      "+ Rate limit exceeded"
    );

    // Switch to Split view.
    fireEvent.click(within(stepBody).getByRole("button", { name: "Split" }));
    expect(screen.getByTestId("step-diff-split-analyze_diff")).toHaveTextContent(
      "Run A (baseline)"
    );
    expect(screen.getByTestId("step-diff-split-analyze_diff")).toHaveTextContent(
      "Run B (candidate)"
    );
  });

  it("hides unchanged steps when Changed steps only is toggled and wires Swap A/B and Close", () => {
    mockLoadedPair();
    const onSwap = vi.fn();
    const onClose = vi.fn();

    render(
      <RunTraceDiffDrawer
        runA="run_a.json"
        runB="run_b.json"
        onSwap={onSwap}
        onClose={onClose}
      />
    );

    expect(screen.getByTestId("trace-diff-step-fetch_context")).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText("Changed steps only"));
    expect(screen.queryByTestId("trace-diff-step-fetch_context")).not.toBeInTheDocument();
    expect(screen.getByTestId("trace-diff-step-analyze_diff")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Swap A\/B/i }));
    expect(onSwap).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Close trace diff" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("renders loading and error states with retry", () => {
    const refetchA = vi.fn();
    mockUseRunDetail.mockImplementation((filename: string) =>
      filename === "run_a.json"
        ? { data: undefined, isLoading: true, isError: false, error: null, refetch: refetchA }
        : { data: undefined, isLoading: false, isError: false, error: null, refetch: vi.fn() }
    );

    const { rerender } = render(
      <RunTraceDiffDrawer runA="run_a.json" runB="run_b.json" onSwap={vi.fn()} onClose={vi.fn()} />
    );
    expect(screen.getByText(/Loading runs for comparison/i)).toBeInTheDocument();

    mockUseRunDetail.mockImplementation((filename: string) =>
      filename === "run_a.json"
        ? {
            data: undefined,
            isLoading: false,
            isError: true,
            error: new Error("run missing"),
            refetch: refetchA,
          }
        : { data: RUN_B, isLoading: false, isError: false, error: null, refetch: vi.fn() }
    );

    rerender(
      <RunTraceDiffDrawer runA="run_a.json" runB="run_b.json" onSwap={vi.fn()} onClose={vi.fn()} />
    );
    expect(screen.getByRole("alert")).toHaveTextContent(/run missing/i);
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(refetchA).toHaveBeenCalledTimes(1);
  });
});
