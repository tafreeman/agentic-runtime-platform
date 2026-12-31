import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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

function selectTab(tab: HTMLElement) {
  fireEvent.mouseDown(tab, { button: 0 });
}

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
    selectTab(within(stepBody).getByRole("tab", { name: /Input/i }));
    expect(screen.getByTestId("step-diff-lines-analyze_diff")).toHaveTextContent(
      '- "mode": "fast"'
    );
    expect(screen.getByTestId("step-diff-lines-analyze_diff")).toHaveTextContent(
      '+ "mode": "deep"'
    );

    // Switch to Error tab.
    selectTab(within(stepBody).getByRole("tab", { name: /Error/i }));
    expect(screen.getByTestId("step-diff-lines-analyze_diff")).toHaveTextContent(
      "+ Rate limit exceeded"
    );

    // Switch to Split view via the single drawer-level toolbar control (no duplicate per-step toggle).
    expect(within(stepBody).queryByRole("button", { name: "Split" })).not.toBeInTheDocument();
    const toolbar = screen.getByTestId("trace-diff-toolbar");
    fireEvent.click(within(toolbar).getByRole("button", { name: "Split" }));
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

  it("preserves manually expanded steps and active payload tab on A/B swap while inverting deltas", () => {
    mockLoadedPair();
    const { rerender } = render(
      <RunTraceDiffDrawer
        runA="run_a.json"
        runB="run_b.json"
        onSwap={vi.fn()}
        onClose={vi.fn()}
      />
    );

    // analyze_diff is auto-expanded; manually expand fetch_context as well.
    expect(screen.getByTestId("step-diff-body-analyze_diff")).toBeInTheDocument();
    expect(screen.queryByTestId("step-diff-body-fetch_context")).not.toBeInTheDocument();
    const fetchHeader = within(screen.getByTestId("trace-diff-step-fetch_context")).getByRole("button");
    fireEvent.click(fetchHeader);
    expect(screen.getByTestId("step-diff-body-fetch_context")).toBeInTheDocument();

    // Switch analyze_diff to Input tab.
    const analyzeBody = screen.getByTestId("step-diff-body-analyze_diff");
    const inputTab = within(analyzeBody).getByRole("tab", { name: /Input/i });
    selectTab(inputTab);
    expect(inputTab).toHaveAttribute("aria-selected", "true");

    // Swap runA and runB.
    rerender(
      <RunTraceDiffDrawer
        runA="run_b.json"
        runB="run_a.json"
        onSwap={vi.fn()}
        onClose={vi.fn()}
      />
    );

    // Both steps stay expanded and Input tab remains selected.
    expect(screen.getByTestId("step-diff-body-fetch_context")).toBeInTheDocument();
    expect(screen.getByTestId("step-diff-body-analyze_diff")).toBeInTheDocument();
    expect(
      within(screen.getByTestId("step-diff-body-analyze_diff")).getByRole("tab", {
        name: /Input/i,
      })
    ).toHaveAttribute("aria-selected", "true");

    // Deltas invert cleanly.
    const summary = screen.getByTestId("trace-diff-summary");
    expect(summary).toHaveTextContent("5.1s → 3.8s");
    expect(summary).toHaveTextContent("(-1.3s)");
    expect(summary).toHaveTextContent("5,100 → 3,120");
    expect(summary).toHaveTextContent("(-1,980)");
  });

  it("resets expanded steps and payload tabs when switching to a different run pair", () => {
    const runC: RunDetail = {
      ...RUN_A,
      run_id: "run_c3d4e5",
      steps: [
        RUN_A.steps[0]!,
        {
          ...RUN_A.steps[1]!,
          // Output identical to RUN_A, only error differs.
          error: "Timeout waiting for model",
        },
        RUN_A.steps[2]!,
      ],
    };

    mockUseRunDetail.mockImplementation((filename: string) => ({
      data: filename === "run_a.json" ? RUN_A : filename === "run_b.json" ? RUN_B : runC,
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    }));

    const { rerender } = render(
      <RunTraceDiffDrawer
        runA="run_a.json"
        runB="run_b.json"
        onSwap={vi.fn()}
        onClose={vi.fn()}
      />
    );

    // Expand fetch_context and switch analyze_diff to Input tab.
    fireEvent.click(
      within(screen.getByTestId("trace-diff-step-fetch_context")).getByRole("button")
    );
    selectTab(
      within(screen.getByTestId("step-diff-body-analyze_diff")).getByRole("tab", {
        name: /Input/i,
      })
    );
    expect(screen.getByTestId("step-diff-body-fetch_context")).toBeInTheDocument();

    // Switch to a different run pair (run_a vs run_c).
    rerender(
      <RunTraceDiffDrawer
        runA="run_a.json"
        runB="run_c.json"
        onSwap={vi.fn()}
        onClose={vi.fn()}
      />
    );

    // fetch_context collapses back, analyze_diff is auto-expanded and activeTab resets to Error (first changed tab).
    expect(screen.queryByTestId("step-diff-body-fetch_context")).not.toBeInTheDocument();
    const newBody = screen.getByTestId("step-diff-body-analyze_diff");
    expect(within(newBody).getByRole("tab", { name: /Error/i })).toHaveAttribute(
      "aria-selected",
      "true"
    );
    expect(within(newBody).getByRole("tab", { name: /Input/i })).toHaveAttribute(
      "aria-selected",
      "false"
    );
  });

  it("renders an identical-payload summary banner by default and reveals full JSON on toggle", () => {
    mockLoadedPair();
    render(
      <RunTraceDiffDrawer
        runA="run_a.json"
        runB="run_b.json"
        onSwap={vi.fn()}
        onClose={vi.fn()}
      />
    );

    // Expand unchanged fetch_context step.
    fireEvent.click(
      within(screen.getByTestId("trace-diff-step-fetch_context")).getByRole("button")
    );

    const banner = screen.getByTestId("step-diff-identical-fetch_context");
    expect(banner).toHaveTextContent("Output is identical in both runs (3 lines)");
    expect(screen.queryByTestId("step-diff-lines-fetch_context")).not.toBeInTheDocument();

    fireEvent.click(within(banner).getByRole("button", { name: "Show full payload" }));
    expect(screen.queryByTestId("step-diff-identical-fetch_context")).not.toBeInTheDocument();
    expect(screen.getByTestId("step-diff-lines-fetch_context")).toHaveTextContent('"files": 3');
  });

  it("renders 1-based line numbers and collapsible folded hunks in unified and split views", () => {
    const baseObj: Record<string, string> = {};
    const nextObj: Record<string, string> = {};
    for (let i = 1; i <= 20; i += 1) {
      const key = `field_${String(i).padStart(2, "0")}`;
      baseObj[key] = `value_${i}`;
      nextObj[key] = i === 18 ? "CHANGED_VALUE" : `value_${i}`;
    }

    const largeA: RunDetail = {
      ...RUN_A,
      steps: [{ ...RUN_A.steps[1]!, output: baseObj }],
    };
    const largeB: RunDetail = {
      ...RUN_B,
      steps: [{ ...RUN_B.steps[1]!, output: nextObj }],
    };

    mockUseRunDetail.mockImplementation((filename: string) => ({
      data: filename === "run_a.json" ? largeA : largeB,
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    }));

    render(
      <RunTraceDiffDrawer
        runA="run_a.json"
        runB="run_b.json"
        onSwap={vi.fn()}
        onClose={vi.fn()}
      />
    );

    const unified = screen.getByTestId("step-diff-lines-analyze_diff");
    expect(unified).toHaveTextContent("Show 15 unchanged lines");
    expect(unified).toHaveTextContent('19- "field_18": "value_18",');
    expect(unified).toHaveTextContent('19+ "field_18": "CHANGED_VALUE",');
    expect(unified).not.toHaveTextContent('"field_01"');

    // Expand the folded hunk inline.
    fireEvent.click(within(unified).getByRole("button", { name: /Show 15 unchanged lines/i }));
    expect(unified).toHaveTextContent('"field_01": "value_1",');

    // Switch to Split view — also folds unchanged context and supports expansion.
    fireEvent.click(screen.getByRole("button", { name: "Split" }));
    const split = screen.getByTestId("step-diff-split-analyze_diff");
    // Already expanded fold stays expanded; check line content in split view.
    expect(split).toHaveTextContent('"field_01": "value_1",');
    expect(split).toHaveTextContent('"field_18": "CHANGED_VALUE",');
  });

  it("formats collapsed step status transitions with statusMeta labels and colors non-zero token deltas", () => {
    mockLoadedPair();
    render(
      <RunTraceDiffDrawer
        runA="run_a.json"
        runB="run_b.json"
        onSwap={vi.fn()}
        onClose={vi.fn()}
      />
    );

    const stepCard = screen.getByTestId("trace-diff-step-analyze_diff");
    const headerBtn = within(stepCard).getByRole("button", { name: /analyze_diff/i });

    // Sentence-case labels from statusMeta().label with tone classes.
    const successSpan = within(headerBtn).getByText("Success");
    const failedSpan = within(headerBtn).getByText("Failed");
    expect(successSpan.className).toContain("text-el-success");
    expect(failedSpan.className).toContain("text-el-danger");

    // Non-zero positive token delta uses danger tone (not muted).
    const tokSpan = within(headerBtn).getByText("(+1,750 tok)");
    expect(tokSpan.className).toContain("text-el-danger");
    expect(tokSpan.className).not.toContain("text-el-muted");
  });

  it("renders clickable /runs/:filename links and workflow mismatch warning when workflows differ", () => {
    const differentWorkflowB: RunDetail = {
      ...RUN_B,
      workflow_name: "code_review_pipeline_v2",
    };

    mockUseRunDetail.mockImplementation((filename: string) => ({
      data: filename === "run_a.json" ? RUN_A : differentWorkflowB,
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    }));

    const { rerender } = render(
      <RunTraceDiffDrawer
        runA="run_a.json"
        runB="run_b.json"
        onSwap={vi.fn()}
        onClose={vi.fn()}
      />
    );

    const linkA = screen.getByRole("link", { name: /A: run_8a4f2c/i });
    const linkB = screen.getByRole("link", { name: /B: run_9b1e7d/i });
    expect(linkA).toHaveAttribute("href", "/runs/run_a.json");
    expect(linkB).toHaveAttribute("href", "/runs/run_b.json");

    const warning = screen.getByTestId("workflow-mismatch-warning");
    expect(warning).toHaveTextContent(
      "Workflows differ: code_review_pipeline vs code_review_pipeline_v2"
    );

    // Matching workflows hide the warning banner.
    mockLoadedPair();
    rerender(
      <RunTraceDiffDrawer
        runA="run_a.json"
        runB="run_b.json"
        onSwap={vi.fn()}
        onClose={vi.fn()}
      />
    );
    expect(screen.queryByTestId("workflow-mismatch-warning")).not.toBeInTheDocument();
  });

  it("supports Expand all, Collapse all, and Next/Prev diff navigation controls", () => {
    mockLoadedPair();
    render(
      <RunTraceDiffDrawer
        runA="run_a.json"
        runB="run_b.json"
        onSwap={vi.fn()}
        onClose={vi.fn()}
      />
    );

    const toolbar = screen.getByTestId("trace-diff-toolbar");
    expect(within(toolbar).getByTestId("trace-diff-changed-counter")).toHaveTextContent(
      "1 of 3 changed"
    );

    // Expand all expands all 4 aligned steps.
    fireEvent.click(within(toolbar).getByRole("button", { name: "Expand all" }));
    expect(screen.getByTestId("step-diff-body-fetch_context")).toBeInTheDocument();
    expect(screen.getByTestId("step-diff-body-analyze_diff")).toBeInTheDocument();
    expect(screen.getByTestId("step-diff-body-legacy_cleanup")).toBeInTheDocument();
    expect(screen.getByTestId("step-diff-body-post_summary")).toBeInTheDocument();

    // Collapse all collapses every step.
    fireEvent.click(within(toolbar).getByRole("button", { name: "Collapse all" }));
    expect(screen.queryByTestId("step-diff-body-fetch_context")).not.toBeInTheDocument();
    expect(screen.queryByTestId("step-diff-body-analyze_diff")).not.toBeInTheDocument();

    // Next diff advances counter and expands the target changed step (legacy_cleanup).
    fireEvent.click(within(toolbar).getByRole("button", { name: /Next diff/i }));
    expect(within(toolbar).getByTestId("trace-diff-changed-counter")).toHaveTextContent(
      "2 of 3 changed"
    );
    expect(screen.getByTestId("step-diff-body-legacy_cleanup")).toBeInTheDocument();

    // Prev diff moves back to 1 of 3 and expands analyze_diff.
    fireEvent.click(within(toolbar).getByRole("button", { name: /Prev diff/i }));
    expect(within(toolbar).getByTestId("trace-diff-changed-counter")).toHaveTextContent(
      "1 of 3 changed"
    );
    expect(screen.getByTestId("step-diff-body-analyze_diff")).toBeInTheDocument();
  });

  it("exposes Radix tab ARIA semantics, roving tabIndex, and Arrow/Home/End keyboard navigation", async () => {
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
    const tablist = within(stepBody).getByRole("tablist", { name: "analyze_diff payload diff" });
    expect(tablist).toBeInTheDocument();

    const outputTab = within(stepBody).getByRole("tab", { name: /Output/i });
    const inputTab = within(stepBody).getByRole("tab", { name: /Input/i });
    const errorTab = within(stepBody).getByRole("tab", { name: /Error/i });

    // Every tab declares aria-controls pointing to a real panel element.
    for (const tab of [outputTab, inputTab, errorTab]) {
      const controlsId = tab.getAttribute("aria-controls");
      expect(controlsId).toBeTruthy();
      expect(document.getElementById(controlsId!)).not.toBeNull();
    }

    // Active tabpanel is linked via aria-labelledby and aria-controls.
    const initialPanel = within(stepBody).getByRole("tabpanel");
    expect(initialPanel).toHaveAttribute("id", outputTab.getAttribute("aria-controls"));
    expect(initialPanel).toHaveAttribute("aria-labelledby", outputTab.getAttribute("id"));

    // Keyboard navigation: focus active tab, then ArrowRight -> Input, End -> Error, ArrowLeft -> Input, Home -> Output.
    act(() => {
      outputTab.focus();
    });
    await waitFor(() => {
      expect(outputTab).toHaveFocus();
      expect(outputTab).toHaveAttribute("tabindex", "0");
      expect(inputTab).toHaveAttribute("tabindex", "-1");
      expect(errorTab).toHaveAttribute("tabindex", "-1");
    });

    fireEvent.keyDown(outputTab, { key: "ArrowRight" });
    await waitFor(() => {
      expect(inputTab).toHaveFocus();
      expect(inputTab).toHaveAttribute("aria-selected", "true");
      expect(inputTab).toHaveAttribute("tabindex", "0");
      expect(outputTab).toHaveAttribute("tabindex", "-1");
    });
    expect(within(stepBody).getByRole("tabpanel")).toHaveAttribute(
      "id",
      inputTab.getAttribute("aria-controls")
    );
    expect(screen.getByTestId("step-diff-lines-analyze_diff")).toHaveTextContent(
      '+ "mode": "deep"'
    );

    fireEvent.keyDown(inputTab, { key: "End" });
    await waitFor(() => {
      expect(errorTab).toHaveFocus();
      expect(errorTab).toHaveAttribute("aria-selected", "true");
      expect(errorTab).toHaveAttribute("tabindex", "0");
      expect(inputTab).toHaveAttribute("tabindex", "-1");
    });
    expect(screen.getByTestId("step-diff-lines-analyze_diff")).toHaveTextContent(
      "+ Rate limit exceeded"
    );

    fireEvent.keyDown(errorTab, { key: "ArrowLeft" });
    await waitFor(() => {
      expect(inputTab).toHaveFocus();
      expect(inputTab).toHaveAttribute("aria-selected", "true");
    });

    fireEvent.keyDown(inputTab, { key: "Home" });
    await waitFor(() => {
      expect(outputTab).toHaveFocus();
      expect(outputTab).toHaveAttribute("aria-selected", "true");
    });
    expect(screen.getByTestId("step-diff-lines-analyze_diff")).toHaveTextContent(
      '+ "severity": "medium",'
    );

    // Expanding a second step generates distinct, non-colliding tab and panel IDs.
    fireEvent.click(
      within(screen.getByTestId("trace-diff-step-fetch_context")).getByRole("button")
    );
    const fetchBody = screen.getByTestId("step-diff-body-fetch_context");
    const fetchOutputTab = within(fetchBody).getByRole("tab", { name: /Output/i });
    expect(fetchOutputTab.getAttribute("id")).not.toBe(outputTab.getAttribute("id"));
    expect(fetchOutputTab.getAttribute("aria-controls")).not.toBe(
      outputTab.getAttribute("aria-controls")
    );
  });

  it("uses bg-el-surface-sunken on recessed diff panes, identical banner, and empty error notice", () => {
    mockLoadedPair();
    render(
      <RunTraceDiffDrawer
        runA="run_a.json"
        runB="run_b.json"
        onSwap={vi.fn()}
        onClose={vi.fn()}
      />
    );

    // Unified diff region on analyze_diff uses bg-el-surface-sunken.
    const unified = screen.getByTestId("step-diff-lines-analyze_diff");
    expect(unified.className).toContain("bg-el-surface-sunken");
    expect(unified.className).not.toContain("bg-el-sunken");

    // Split diff region uses bg-el-surface-sunken.
    const toolbar = screen.getByTestId("trace-diff-toolbar");
    fireEvent.click(within(toolbar).getByRole("button", { name: "Split" }));
    const split = screen.getByTestId("step-diff-split-analyze_diff");
    expect(split.className).toContain("bg-el-surface-sunken");
    expect(split.className).not.toContain("bg-el-sunken");

    // Expand fetch_context to check identical payload banner and empty error notice.
    fireEvent.click(
      within(screen.getByTestId("trace-diff-step-fetch_context")).getByRole("button")
    );
    const identicalBanner = screen.getByTestId("step-diff-identical-fetch_context");
    expect(identicalBanner.className).toContain("bg-el-surface-sunken");
    expect(identicalBanner.className).not.toContain("bg-el-sunken");

    const fetchBody = screen.getByTestId("step-diff-body-fetch_context");
    selectTab(within(fetchBody).getByRole("tab", { name: /Error/i }));
    const emptyError = within(fetchBody).getByText(
      "No errors recorded for this step in either run."
    );
    expect(emptyError.className).toContain("bg-el-surface-sunken");
    expect(emptyError.className).not.toContain("bg-el-sunken");
  });

  it("aligns initial changed counter and active card highlight to a non-first fork point and moves highlight on navigation and header clicks", () => {
    const forkedRunB: RunDetail = {
      ...RUN_B,
      steps: [
        {
          ...RUN_B.steps[0]!,
          // Make fetch_context also changed so analyze_diff (fork point) is 2nd of 4 changed steps.
          output: { files: 5 },
        },
        ...RUN_B.steps.slice(1),
      ],
    };

    mockUseRunDetail.mockImplementation((filename: string) => ({
      data: filename === "run_a.json" ? RUN_A : forkedRunB,
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    }));

    const scrollSpy = vi.fn();
    Element.prototype.scrollIntoView = scrollSpy;

    render(
      <RunTraceDiffDrawer
        runA="run_a.json"
        runB="run_b.json"
        onSwap={vi.fn()}
        onClose={vi.fn()}
      />
    );

    const toolbar = screen.getByTestId("trace-diff-toolbar");
    expect(within(toolbar).getByTestId("trace-diff-changed-counter")).toHaveTextContent(
      "2 of 4 changed"
    );

    const fetchCard = screen.getByTestId("trace-diff-step-fetch_context");
    const forkCard = screen.getByTestId("trace-diff-step-analyze_diff");
    const legacyCard = screen.getByTestId("trace-diff-step-legacy_cleanup");

    // Fork point card is highlighted with semantic selection border and left accent bar.
    expect(forkCard).toHaveAttribute("data-active-diff", "true");
    expect(forkCard.className).toContain("border-el-select");
    expect(forkCard.className).toContain("border-l-4");
    expect(fetchCard).not.toHaveAttribute("data-active-diff");
    expect(legacyCard).not.toHaveAttribute("data-active-diff");

    // Clicking Next diff advances to 3 of 4, moves active highlight, and scrolls into view.
    fireEvent.click(within(toolbar).getByRole("button", { name: /Next diff/i }));
    expect(within(toolbar).getByTestId("trace-diff-changed-counter")).toHaveTextContent(
      "3 of 4 changed"
    );
    expect(legacyCard).toHaveAttribute("data-active-diff", "true");
    expect(forkCard).not.toHaveAttribute("data-active-diff");
    expect(scrollSpy).toHaveBeenCalled();

    // Clicking Prev diff moves back to 2 of 4 (fork point).
    fireEvent.click(within(toolbar).getByRole("button", { name: /Prev diff/i }));
    expect(within(toolbar).getByTestId("trace-diff-changed-counter")).toHaveTextContent(
      "2 of 4 changed"
    );
    expect(forkCard).toHaveAttribute("data-active-diff", "true");

    // Clicking a changed step card header updates activeChangedIdx and highlight to that card.
    fireEvent.click(within(fetchCard).getByRole("button", { name: /fetch_context/i }));
    expect(within(toolbar).getByTestId("trace-diff-changed-counter")).toHaveTextContent(
      "1 of 4 changed"
    );
    expect(fetchCard).toHaveAttribute("data-active-diff", "true");
    expect(forkCard).not.toHaveAttribute("data-active-diff");

    // Toggling Changed steps only preserves the valid index and highlight.
    fireEvent.click(screen.getByLabelText("Changed steps only"));
    expect(within(toolbar).getByTestId("trace-diff-changed-counter")).toHaveTextContent(
      "1 of 4 changed"
    );
    expect(screen.getByTestId("trace-diff-step-fetch_context")).toHaveAttribute(
      "data-active-diff",
      "true"
    );
  });

  it("persists Split layout across all expanded steps and survives step collapse and re-expand", () => {
    mockLoadedPair();
    render(
      <RunTraceDiffDrawer
        runA="run_a.json"
        runB="run_b.json"
        onSwap={vi.fn()}
        onClose={vi.fn()}
      />
    );

    const toolbar = screen.getByTestId("trace-diff-toolbar");
    const layoutGroup = within(toolbar).getByTestId("trace-diff-layout-toggle");
    const splitBtn = within(layoutGroup).getByRole("button", { name: "Split" });
    const unifiedBtn = within(layoutGroup).getByRole("button", { name: "Unified" });

    expect(unifiedBtn).toHaveAttribute("aria-pressed", "true");
    expect(splitBtn).toHaveAttribute("aria-pressed", "false");

    // Select Split in the drawer toolbar.
    fireEvent.click(splitBtn);
    expect(splitBtn).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByTestId("step-diff-split-analyze_diff")).toBeInTheDocument();

    // Expand another changed step (legacy_cleanup) — it opens directly in Split view with no per-step toggle.
    fireEvent.click(
      within(screen.getByTestId("trace-diff-step-legacy_cleanup")).getByRole("button", {
        name: /legacy_cleanup/i,
      })
    );
    expect(screen.getByTestId("step-diff-split-legacy_cleanup")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Split" })).toHaveLength(1);

    // Collapse and re-expand analyze_diff — Split layout persists.
    const analyzeHeader = within(screen.getByTestId("trace-diff-step-analyze_diff")).getByRole(
      "button",
      { name: /analyze_diff/i }
    );
    fireEvent.click(analyzeHeader);
    expect(screen.queryByTestId("step-diff-body-analyze_diff")).not.toBeInTheDocument();

    fireEvent.click(analyzeHeader);
    expect(screen.getByTestId("step-diff-split-analyze_diff")).toBeInTheDocument();
    expect(splitBtn).toHaveAttribute("aria-pressed", "true");
  });
});
