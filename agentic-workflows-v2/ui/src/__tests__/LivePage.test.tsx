import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import LivePage from "../pages/LivePage";

const mockUseWorkflowStream = vi.fn();
const mockUseWorkflowDAG = vi.fn();
const mockUseRuns = vi.fn();
const mockCancelRun = vi.fn();

const { mockToastError } = vi.hoisted(() => ({ mockToastError: vi.fn() }));
vi.mock("sonner", () => ({ toast: { error: mockToastError } }));

vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>("../api/client");
  return {
    ...actual,
    cancelRun: (...args: unknown[]) => mockCancelRun(...args),
  };
});

vi.mock("../hooks/useWorkflowStream", () => ({
  useWorkflowStream: (...args: unknown[]) => mockUseWorkflowStream(...args),
}));

vi.mock("../hooks/useWorkflows", () => ({
  useWorkflowDAG: (...args: unknown[]) => mockUseWorkflowDAG(...args),
}));

vi.mock("../hooks/useRuns", () => ({
  useRuns: (...args: unknown[]) => mockUseRuns(...args),
}));

vi.mock("../components/dag/WorkflowDAG", () => ({
  default: ({
    onNodeClick,
  }: {
    onNodeClick?: (stepName: string) => void;
  }) => (
    <button type="button" onClick={() => onNodeClick?.("review")}>
      Mock DAG
    </button>
  ),
}));

vi.mock("../components/live/StepLogPanel", () => ({
  default: ({ selectedStep }: { selectedStep?: string | null }) => (
    <div data-testid="mock-step-log-panel" data-selected-step={selectedStep ?? ""}>
      Step logs
    </div>
  ),
}));

vi.mock("../components/live/LiveStepDetails", () => ({
  default: ({
    selectedStep,
  }: {
    selectedStep: string | null;
  }) => <div>Selected {selectedStep ?? "none"}</div>,
}));

vi.mock("../components/live/TokenCounter", () => ({
  default: () => <div>Token count</div>,
}));

function EvaluationsProbe() {
  const location = useLocation();
  return <div data-testid="evaluations-probe">{`${location.pathname}${location.search}`}</div>;
}

function renderPage(initialEntry = "/live/review_flow-1234abcd") {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/live/:runId" element={<LivePage />} />
        <Route path="/runs" element={<div>runs page stub</div>} />
        <Route path="/evaluations" element={<EvaluationsProbe />} />
        <Route path="/workflows" element={<div>workflows page stub</div>} />
      </Routes>
    </MemoryRouter>
  );
}

describe("LivePage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseRuns.mockReturnValue({ data: [], isLoading: false });
  });

  it("renders the connecting state before DAG data arrives", () => {
    mockUseWorkflowStream.mockReturnValue({
      stepStates: new Map(),
      events: [],
      workflowStatus: "connecting",
      evaluation: null,
      error: null,
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();

    expect(screen.getByText("review_flow")).toBeInTheDocument();
    // Plain-language placeholder in the DAG area (no "$" prompt costume).
    expect(screen.getByText("Connecting to the run…")).toBeInTheDocument();
    // The shared status marker renders the workflowStatus in sentence case.
    expect(within(screen.getByTestId("workflow-status")).getByText("Connecting")).toBeInTheDocument();
  });

  it("shows unknown elapsed/steps as no data instead of 0:00 and 0/0", () => {
    mockUseWorkflowStream.mockReturnValue({
      stepStates: new Map(),
      events: [],
      workflowStatus: "connecting",
      evaluation: null,
      error: null,
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();

    expect(screen.queryByText("0:00")).not.toBeInTheDocument();
    expect(screen.queryByText("/0")).not.toBeInTheDocument();
    // Elapsed + steps tiles (TokenCounter is mocked here).
    expect(screen.getAllByText("no data")).toHaveLength(2);
  });

  it("animates the step progress fill with transform, not width", () => {
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "running",
      error: null,
      stepStates: new Map([
        ["a", { status: "success" }],
        ["b", { status: "running" }],
      ]),
      events: [],
      evaluation: null,
    });
    mockUseWorkflowDAG.mockReturnValue({
      data: {
        nodes: [
          { id: "a", agent: "x", description: "", depends_on: [], tier: null },
          { id: "b", agent: "y", description: "", depends_on: ["a"], tier: null },
        ],
        edges: [{ source: "a", target: "b" }],
      },
    });

    const { container } = renderPage();

    expect(screen.getByText("1/2 steps")).toBeInTheDocument();
    const fill = container.querySelector<HTMLElement>(".origin-left.bg-el-accent");
    expect(fill).not.toBeNull();
    expect(fill?.style.transform).toBe("scaleX(0.5)");
    expect(fill?.style.width).toBe("");
    expect(fill?.className).toContain("transition-transform");
    expect(fill?.className).not.toMatch(/transition-(all|\[width\])/);
  });

  it("renders live execution details, error banner, and expandable evaluation", () => {
    mockUseRuns.mockReturnValue({
      data: [
        {
          run_id: "review_flow-1234abcd",
          filename: "20260714_review_flow-1234abcd_success.json",
          status: "success",
        },
      ],
      isLoading: false,
    });
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "completed",
      error: "stream dropped once",
      stepStates: new Map([
        [
          "review",
          {
            status: "running",
            durationMs: 1200,
          },
        ],
      ]),
      events: [
        {
          type: "workflow_start",
          workflow_name: "review_flow",
        },
      ],
      evaluation: {
        weighted_score: 88.2,
        grade: "B+",
        passed: true,
        criteria: [
          {
            criterion: "Correctness",
            score: 9,
            max_score: 10,
            weight: 1,
          },
        ],
      },
    });
    mockUseWorkflowDAG.mockReturnValue({
      data: {
        nodes: [
          { id: "review", agent: "reviewer", description: "", depends_on: [], tier: null },
        ],
        edges: [],
      },
    });

    renderPage();

    expect(screen.getByText("Mock DAG")).toBeInTheDocument();
    // A server error is explained in human terms; the raw text only sits
    // behind an explicit "Show details" disclosure.
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("The run stopped with a server error.");
    expect(alert).toHaveTextContent(/check the api server log/i);
    expect(within(alert).getByText("Show details")).toBeInTheDocument();
    expect(within(alert).getByText("stream dropped once").closest("details")).not.toBeNull();
    expect(screen.getByText("0/1 steps")).toBeInTheDocument();
    expect(screen.getByText("Token count")).toBeInTheDocument();
    // Status marker renders workflowStatus = "completed" in sentence case.
    expect(screen.getByTestId("workflow-status")).toHaveTextContent("Completed");
    expect(screen.getByRole("link", { name: "Open run record →" })).toHaveAttribute(
      "href",
      "/runs/20260714_review_flow-1234abcd_success.json",
    );
    expect(screen.getByText("88.2")).toBeInTheDocument();
    expect(screen.getByText("B+")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /1 criteria/i }));
    expect(screen.getByText("Correctness")).toBeInTheDocument();
    // 9/10 → a 90% criterion bar drawn with scaleX on a full-width fill.
    const criterionFill = screen
      .getByText("Correctness")
      .closest("div")
      ?.parentElement?.querySelector<HTMLElement>(".origin-left");
    expect(criterionFill?.style.transform).toBe("scaleX(0.9)");

    fireEvent.click(screen.getByRole("button", { name: "Mock DAG" }));
    expect(screen.getByText("Selected review")).toBeInTheDocument();
  });

  it("labels a judge-skipped evaluation honestly on the live card", () => {
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "completed",
      error: null,
      stepStates: new Map(),
      events: [],
      evaluation: {
        weighted_score: 56.4,
        grade: "F",
        passed: false,
        criteria: [],
        judge_skipped: true,
        judge_skip_reason: "no judge configured",
        expected_text_present: false,
      },
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();

    expect(screen.getByText(/judge skipped/)).toBeInTheDocument();
    expect(screen.queryByText("llm-as-judge")).toBeNull();
    expect(screen.getByText(/score is shape-only/)).toBeInTheDocument();
  });

  describe("/live/latest alias", () => {
    it("shows the idle card and mounts no stream when nothing is running", () => {
      mockUseRuns.mockReturnValue({
        data: [
          { filename: "done.json", run_id: "done-1", status: "success" },
          { filename: "failed.json", run_id: "failed-1", status: "failed" },
        ],
        isLoading: false,
      });

      renderPage("/live/latest");

      expect(
        screen.getByText(/no active run — start one from a workflow/i)
      ).toBeInTheDocument();
      expect(screen.getByTestId("live-idle-workflows-link")).toHaveAttribute(
        "href",
        "/workflows"
      );
      // The stream hook must never open a socket for the literal "latest"
      // id — the server would accept it and hold it open forever.
      expect(mockUseWorkflowStream).not.toHaveBeenCalled();
    });

    it("redirects (replace) to the newest running run instead of streaming 'latest'", () => {
      mockUseWorkflowStream.mockReturnValue({
        stepStates: new Map(),
        events: [],
        workflowStatus: "connecting",
        evaluation: null,
        error: null,
      });
      mockUseWorkflowDAG.mockReturnValue({ data: undefined });
      mockUseRuns.mockReturnValue({
        data: [
          // Newest-first list: the first running entry wins even when a
          // finished run sits above it.
          { filename: "done.json", run_id: "done-1", status: "success" },
          {
            filename: "active.json",
            run_id: "review_flow-9",
            status: "running",
          },
        ],
        isLoading: false,
      });

      renderPage("/live/latest");

      expect(screen.getByTestId("run-id")).toHaveAttribute(
        "data-run-id",
        "review_flow-9"
      );
      expect(mockUseWorkflowStream).toHaveBeenCalledWith("review_flow-9");
      expect(mockUseWorkflowStream).not.toHaveBeenCalledWith("latest");
    });

    it("shows a resolving state while the runs list loads", () => {
      mockUseRuns.mockReturnValue({ data: undefined, isLoading: true });

      renderPage("/live/latest");

      expect(screen.getByText(/resolving the latest run/i)).toBeInTheDocument();
      expect(mockUseWorkflowStream).not.toHaveBeenCalled();
    });

    it("renders InlineError with a working Retry button when useRuns() fails", () => {
      const refetch = vi.fn();
      mockUseRuns.mockReturnValue({
        data: undefined,
        isLoading: false,
        isError: true,
        error: new Error("API 500: database unavailable"),
        refetch,
      });

      renderPage("/live/latest");

      const alert = screen.getByRole("alert");
      expect(alert).toHaveTextContent("Couldn't load runs.");
      expect(alert).toHaveTextContent(/database unavailable/i);
      expect(screen.queryByText(/no active run/i)).not.toBeInTheDocument();

      fireEvent.click(within(alert).getByRole("button", { name: "Retry" }));
      expect(refetch).toHaveBeenCalledTimes(1);
      expect(mockUseWorkflowStream).not.toHaveBeenCalled();
    });
  });

  it("renders InlineError with a working Retry button when useWorkflowDAG fails", () => {
    const refetchDag = vi.fn();
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "running",
      error: null,
      stepStates: new Map(),
      events: [],
      evaluation: null,
    });
    mockUseWorkflowDAG.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new Error("API 500: graph service failed"),
      refetch: refetchDag,
    });

    renderPage();

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Couldn't load the workflow graph.");
    expect(alert).toHaveTextContent(/graph service failed/i);
    expect(
      screen.queryByText("Waiting for the workflow graph…")
    ).not.toBeInTheDocument();

    fireEvent.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(refetchDag).toHaveBeenCalledTimes(1);
  });

  it("shows a non-blocking warning banner while reconnecting and clears when connected", () => {
    mockUseWorkflowDAG.mockReturnValue({ data: undefined, isLoading: false });
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "running",
      error: null,
      reconnecting: true,
      reconnectAttempt: 2,
      maxReconnectAttempts: 5,
      stepStates: new Map(),
      events: [],
      evaluation: null,
    });

    const view = renderPage();

    const banner = screen.getByTestId("stream-reconnecting-banner");
    expect(banner).toHaveAttribute("role", "status");
    expect(banner).toHaveTextContent(/reconnecting.*attempt 2 of 5/i);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "running",
      error: null,
      reconnecting: false,
      reconnectAttempt: 0,
      maxReconnectAttempts: 5,
      stepStates: new Map(),
      events: [],
      evaluation: null,
    });

    view.rerender(
      <MemoryRouter initialEntries={["/live/review_flow-1234abcd"]}>
        <Routes>
          <Route path="/live/:runId" element={<LivePage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(
      screen.queryByTestId("stream-reconnecting-banner")
    ).not.toBeInTheDocument();
  });

  it("bounds ActiveStepCard output height with vertical scrolling for large JSON payloads", () => {
    const largeOutput = Object.fromEntries(
      Array.from({ length: 120 }, (_, i) => [
        `field_${i}`,
        `value_${i}_${"x".repeat(40)}`,
      ])
    );
    mockUseWorkflowDAG.mockReturnValue({ data: undefined, isLoading: false });
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "running",
      error: null,
      stepStates: new Map([
        ["review", { status: "running", output: largeOutput }],
      ]),
      events: [],
      evaluation: null,
    });

    renderPage();

    const outputBox = screen.getByTestId("active-step-output");
    expect(outputBox).toHaveAttribute("role", "region");
    expect(outputBox).toHaveAttribute("tabindex", "0");
    expect(outputBox).toHaveAccessibleName("Active step output");
    expect(outputBox.className).toContain("focus-ring-inset");
    expect(outputBox.className).toContain("max-h-[320px]");
    expect(outputBox.className).toContain("overflow-y-auto");
    expect(outputBox).toHaveTextContent("field_0");
    expect(outputBox).toHaveTextContent("field_119");
  });

  it("renders failed workflow status directly", () => {
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "failed",
      error: null,
      stepStates: new Map(),
      events: [
        {
          type: "workflow_start",
          workflow_name: "review_flow",
        },
      ],
      evaluation: null,
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();

    expect(screen.getByTestId("workflow-status")).toHaveTextContent("Failed");
  });

  it("reconciles a missed terminal socket event from the permanent run record", () => {
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "running",
      error: null,
      stepStates: new Map(),
      events: [
        {
          type: "workflow_start",
          workflow_name: "review_flow",
        },
      ],
      evaluation: null,
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });
    mockUseRuns.mockReturnValue({
      data: [
        {
          run_id: "review_flow-1234abcd",
          filename: "20260714_review_flow-1234abcd_success.json",
          status: "success",
        },
      ],
      isLoading: false,
    });

    renderPage();

    expect(screen.getByTestId("workflow-status")).toHaveTextContent("Completed");
    expect(mockUseRuns).toHaveBeenLastCalledWith("review_flow", { live: false });
  });

  it("explains a lost connection, keeps the data, and offers Reconnect", () => {
    const reconnect = vi.fn();
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "error",
      error: "connection lost — the live stream stopped responding",
      errorKind: "connection",
      reconnect,
      stepStates: new Map([["review", { status: "success" }]]),
      events: [],
      evaluation: null,
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Lost the live connection to this run.");
    expect(alert).toHaveTextContent(/last update received and may be out of date/);
    expect(alert).toHaveTextContent(/keeps going on the server/);
    // Never the raw socket text.
    expect(alert).not.toHaveTextContent(/connection lost —/);

    fireEvent.click(within(alert).getByRole("button", { name: "Reconnect" }));
    expect(reconnect).toHaveBeenCalledTimes(1);
  });

  it("separates a scoring failure from the run's own (still valid) results", () => {
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "error",
      error: "Evaluation failed: judge required but none configured",
      errorKind: "server",
      stepStates: new Map(),
      events: [],
      evaluation: null,
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Scoring failed after the run finished.");
    expect(alert).toHaveTextContent(/still valid/);
    expect(within(alert).queryByRole("button", { name: "Reconnect" })).toBeNull();
    expect(within(alert).getByText("judge required but none configured")).toBeInTheDocument();
  });

  it("gates Stop run behind AlertDialog, disables it as Stopping… in flight, and invokes cancelRun after confirmation", async () => {
    let resolveCancel!: (value: { run_id: string; status: string }) => void;
    mockCancelRun.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveCancel = resolve;
        })
    );
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "running",
      error: null,
      stepStates: new Map([["review", { status: "running" }]]),
      events: [{ type: "workflow_start", workflow_name: "review_flow" }],
      evaluation: null,
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();

    const stopBtn = screen.getByTestId("stop-run-button");
    expect(stopBtn).toBeEnabled();
    expect(stopBtn).toHaveTextContent("Stop run");

    // Clicking Stop run opens the confirmation AlertDialog without calling cancelRun yet.
    fireEvent.click(stopBtn);
    expect(mockCancelRun).not.toHaveBeenCalled();

    const dialog = screen.getByRole("alertdialog");
    expect(dialog).toHaveTextContent("Stop this run?");
    expect(dialog).toHaveTextContent("review_flow");
    expect(dialog).toHaveTextContent("review_flow-1234abcd");

    // Confirming invokes cancelRun and transitions the trigger button to Stopping…
    fireEvent.click(screen.getByTestId("confirm-stop-run-button"));

    expect(mockCancelRun).toHaveBeenCalledWith("review_flow-1234abcd");
    expect(stopBtn).toBeDisabled();
    expect(stopBtn).toHaveTextContent("Stopping…");

    resolveCancel({ run_id: "review_flow-1234abcd", status: "cancelling" });
    await waitFor(() => {
      expect(mockCancelRun).toHaveBeenCalledTimes(1);
    });
  });

  it("does not invoke cancelRun when the Stop run AlertDialog is dismissed", () => {
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "running",
      error: null,
      stepStates: new Map([["review", { status: "running" }]]),
      events: [{ type: "workflow_start", workflow_name: "review_flow" }],
      evaluation: null,
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();

    fireEvent.click(screen.getByTestId("stop-run-button"));
    const dialog = screen.getByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Keep running" }));

    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(mockCancelRun).not.toHaveBeenCalled();
  });

  it("keeps Stop run visible on connection-loss error and submits cancelRun after confirmation", async () => {
    const refetch = vi.fn();
    mockCancelRun.mockResolvedValueOnce({
      run_id: "review_flow-1234abcd",
      status: "cancelled",
    });
    mockUseRuns.mockReturnValue({ data: [], isLoading: false, refetch });
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "error",
      error: "connection lost — the live stream stopped responding",
      errorKind: "connection",
      reconnect: vi.fn(),
      stepStates: new Map([["review", { status: "running" }]]),
      events: [{ type: "workflow_start", workflow_name: "review_flow" }],
      evaluation: null,
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();

    const stopBtn = screen.getByTestId("stop-run-button");
    expect(stopBtn).toBeEnabled();

    fireEvent.click(stopBtn);
    expect(mockCancelRun).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId("confirm-stop-run-button"));
    await waitFor(() => {
      expect(mockCancelRun).toHaveBeenCalledWith("review_flow-1234abcd");
    });
    expect(refetch).toHaveBeenCalled();
  });

  it("hides Stop run on connection-loss error once a persisted terminal run record resolves", () => {
    mockUseRuns.mockReturnValue({
      data: [
        {
          run_id: "review_flow-1234abcd",
          filename: "20260714_review_flow-1234abcd_cancelled.json",
          status: "cancelled",
        },
      ],
      isLoading: false,
    });
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "error",
      error: "connection lost — the live stream stopped responding",
      errorKind: "connection",
      stepStates: new Map([["review", { status: "running" }]]),
      events: [{ type: "workflow_start", workflow_name: "review_flow" }],
      evaluation: null,
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();

    expect(screen.queryByTestId("stop-run-button")).toBeNull();
    expect(screen.getByTestId("workflow-status")).toHaveTextContent("Cancelled");
  });

  it("handles 409 conflict cleanly without showing an error alert when run already finished", async () => {
    mockCancelRun.mockRejectedValueOnce(
      new Error('API 409: {"detail":"already finished"}')
    );
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "running",
      error: null,
      stepStates: new Map([["review", { status: "running" }]]),
      events: [{ type: "workflow_start", workflow_name: "review_flow" }],
      evaluation: null,
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();

    const stopBtn = screen.getByTestId("stop-run-button");
    fireEvent.click(stopBtn);
    fireEvent.click(screen.getByTestId("confirm-stop-run-button"));

    await waitFor(() => {
      expect(stopBtn).toBeEnabled();
    });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(mockToastError).not.toHaveBeenCalled();
  });

  it("says so when the stop request fails", async () => {
    mockCancelRun.mockRejectedValueOnce(new Error("API 500: boom"));
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "running",
      error: null,
      stepStates: new Map([["review", { status: "running" }]]),
      events: [{ type: "workflow_start", workflow_name: "review_flow" }],
      evaluation: null,
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();
    fireEvent.click(screen.getByTestId("stop-run-button"));
    fireEvent.click(screen.getByTestId("confirm-stop-run-button"));

    await waitFor(() =>
      expect(mockToastError).toHaveBeenCalledWith(
        expect.stringContaining("Couldn't stop the run.")
      )
    );
    expect(screen.getByTestId("stop-run-button")).toBeEnabled();
  });

  it("hides Stop run button and renders Cancelled status badge + run link when cancelled", () => {
    mockUseRuns.mockReturnValue({
      data: [
        {
          run_id: "review_flow-1234abcd",
          filename: "20260714_review_flow-1234abcd_cancelled.json",
          status: "cancelled",
        },
      ],
      isLoading: false,
    });
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "cancelled",
      error: null,
      stepStates: new Map([
        ["plan", { status: "success", durationMs: 500 }],
        ["review", { status: "cancelled", durationMs: 1200 }],
      ]),
      events: [{ type: "workflow_start", workflow_name: "review_flow" }],
      evaluation: null,
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();

    expect(screen.queryByTestId("stop-run-button")).toBeNull();
    expect(screen.getByTestId("workflow-status")).toHaveTextContent("Cancelled");
    expect(screen.getByRole("link", { name: "Open run record →" })).toHaveAttribute(
      "href",
      "/runs/20260714_review_flow-1234abcd_cancelled.json"
    );
  });

  it("hides Stop run button on completed, failed, and error terminal states", () => {
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });
    for (const status of ["completed", "failed", "error"] as const) {
      mockUseWorkflowStream.mockReturnValue({
        workflowStatus: status,
        error: null,
        stepStates: new Map(),
        events: [],
        evaluation: null,
      });
      const { unmount } = renderPage();
      expect(screen.queryByTestId("stop-run-button")).toBeNull();
      unmount();
    }
  });

  it("renders ApprovalGate above the run header with masked arguments, pending badge, and truncation warning", () => {
    const decideApproval = vi.fn();
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "running",
      error: null,
      stepStates: new Map([
        ["apply_patch", { status: "running", needsApproval: true }],
      ]),
      events: [{ type: "workflow_start", workflow_name: "code_review" }],
      evaluation: null,
      pendingApprovals: [
        {
          approval_id: "apr-1",
          run_id: "review_flow-1234abcd",
          tool_name: "file_write",
          call_id: "call-1",
          step_name: "apply_patch",
          arguments: { path: "src/app.py", content: "secret=[REDACTED]" },
          arguments_truncated: true,
          truncated_keys: ["content"],
          created_at: "2026-01-01T00:00:00Z",
          expires_at: "2099-01-01T00:30:00Z",
        },
        {
          approval_id: "apr-2",
          run_id: "review_flow-1234abcd",
          tool_name: "shell_exec",
          call_id: "call-2",
          step_name: "apply_patch",
          arguments: { command: "pytest" },
          arguments_truncated: false,
          truncated_keys: [],
          created_at: "2026-01-01T00:00:01Z",
          expires_at: "2099-01-01T00:30:00Z",
        },
      ],
      resolvedApproval: null,
      submittingApproval: null,
      approvalError: null,
      decideApproval,
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();

    const gate = screen.getByTestId("approval-gate");
    expect(gate).toBeInTheDocument();
    expect(gate).toHaveAttribute("data-state", "waiting");
    expect(within(gate).getByText("file_write")).toBeInTheDocument();
    expect(within(gate).getByTestId("approval-badge")).toHaveTextContent(
      /1 of 2 pending/
    );
    expect(within(gate).getByTestId("approval-arguments")).toHaveTextContent(
      "secret=[REDACTED]"
    );
    expect(
      within(gate).getByTestId("approval-truncation-warning")
    ).toHaveTextContent(/content/);
    expect(screen.getByText("Needs approval")).toBeInTheDocument();

    fireEvent.click(within(gate).getByTestId("approval-approve-btn"));
    expect(decideApproval).toHaveBeenCalledWith("apr-1", "approved");

    fireEvent.click(within(gate).getByTestId("approval-deny-btn"));
    expect(decideApproval).toHaveBeenCalledWith("apr-1", "denied");
  });

  it("maps submittingApproval decision to denying or approving state on ApprovalGate", () => {
    const pendingApproval = {
      approval_id: "apr-1",
      run_id: "review_flow-1234abcd",
      tool_name: "shell_exec",
      call_id: "call-1",
      step_name: "apply_patch",
      arguments: { command: "rm -rf /tmp/x" },
      arguments_truncated: false,
      truncated_keys: [],
      created_at: "2026-01-01T00:00:00Z",
      expires_at: null,
    };
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "running",
      error: null,
      stepStates: new Map([
        ["apply_patch", { status: "running", needsApproval: true }],
      ]),
      events: [],
      evaluation: null,
      pendingApprovals: [pendingApproval],
      resolvedApproval: null,
      submittingApproval: { id: "apr-1", decision: "denied" },
      approvalError: null,
      decideApproval: vi.fn(),
    });

    const { rerender } = renderPage();
    const gate = screen.getByTestId("approval-gate");
    expect(gate).toHaveAttribute("data-state", "denying");
    expect(within(gate).getByTestId("approval-deny-btn")).toHaveTextContent("Denying…");
    expect(within(gate).getByTestId("approval-deny-btn")).toBeDisabled();
    expect(within(gate).getByTestId("approval-approve-btn")).toHaveTextContent("Approve tool call");
    expect(within(gate).getByTestId("approval-approve-btn")).toBeDisabled();
    expect(within(gate).getByRole("status")).toHaveTextContent("Denying shell_exec");

    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "running",
      error: null,
      stepStates: new Map([
        ["apply_patch", { status: "running", needsApproval: true }],
      ]),
      events: [],
      evaluation: null,
      pendingApprovals: [pendingApproval],
      resolvedApproval: null,
      submittingApproval: { id: "apr-1", decision: "approved" },
      approvalError: null,
      decideApproval: vi.fn(),
    });

    rerender(
      <MemoryRouter initialEntries={["/live/review_flow-1234abcd"]}>
        <Routes>
          <Route path="/live/:runId" element={<LivePage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(screen.getByTestId("approval-gate")).toHaveAttribute("data-state", "approving");
    expect(within(gate).getByTestId("approval-approve-btn")).toHaveTextContent("Approving…");
    expect(within(gate).getByTestId("approval-deny-btn")).toHaveTextContent("Deny");
    expect(within(gate).getByRole("status")).toHaveTextContent("Approving shell_exec");
  });

  it("renders InlineError inside ApprovalGate and retries the exact failed decision", () => {
    const decideApproval = vi.fn();
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "running",
      error: null,
      stepStates: new Map([
        ["apply_patch", { status: "running", needsApproval: true }],
      ]),
      events: [],
      evaluation: null,
      pendingApprovals: [
        {
          approval_id: "apr-1",
          run_id: "review_flow-1234abcd",
          tool_name: "file_write",
          call_id: "call-1",
          step_name: "apply_patch",
          arguments: { path: "src/app.py" },
          arguments_truncated: false,
          truncated_keys: [],
          created_at: "2026-01-01T00:00:00Z",
          expires_at: null,
        },
      ],
      resolvedApproval: null,
      submittingApproval: null,
      approvalError: {
        approvalId: "apr-1",
        decision: "denied",
        error: new Error("API 500: approval service unavailable"),
      },
      decideApproval,
    });

    renderPage();

    const gate = screen.getByTestId("approval-gate");
    const errBanner = within(gate).getByTestId("approval-error");
    expect(errBanner).toHaveTextContent("Couldn't deny tool call.");
    expect(errBanner).toHaveTextContent(/approval service unavailable/i);
    expect(within(gate).getByTestId("approval-deny-btn")).toBeEnabled();
    expect(within(gate).getByTestId("approval-approve-btn")).toBeEnabled();

    fireEvent.click(within(errBanner).getByRole("button", { name: "Retry" }));
    expect(decideApproval).toHaveBeenCalledWith("apr-1", "denied");
  });

  it("does not display approvalError belonging to a different approval", () => {
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "running",
      error: null,
      stepStates: new Map(),
      events: [],
      evaluation: null,
      pendingApprovals: [
        {
          approval_id: "apr-2",
          run_id: "review_flow-1234abcd",
          tool_name: "file_write",
          call_id: "call-2",
          step_name: "apply_patch",
          arguments: {},
          arguments_truncated: false,
          truncated_keys: [],
          created_at: "2026-01-01T00:00:00Z",
          expires_at: null,
        },
      ],
      resolvedApproval: null,
      submittingApproval: null,
      approvalError: {
        approvalId: "apr-1",
        decision: "denied",
        error: new Error("API 500: stale error"),
      },
      decideApproval: vi.fn(),
    });

    renderPage();
    expect(screen.queryByTestId("approval-error")).toBeNull();
  });

  it("renders collapsed resolved approval state after a denial", () => {
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "running",
      error: null,
      stepStates: new Map([["apply_patch", { status: "running", needsApproval: false }]]),
      events: [],
      evaluation: null,
      pendingApprovals: [],
      resolvedApproval: { toolName: "shell_exec", state: "denied" },
      submittingApproval: null,
      approvalError: null,
      decideApproval: vi.fn(),
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();

    const gate = screen.getByTestId("approval-gate");
    expect(gate).toHaveAttribute("data-state", "denied");
    expect(gate).toHaveTextContent(/Denied/);
    expect(gate).toHaveTextContent(/shell_exec/);
    expect(gate).toHaveTextContent(/did not run/);
  });

  it("passes selectedStep to StepLogPanel and updates it when a DAG node is clicked", () => {
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "failed",
      error: null,
      stepStates: new Map([
        ["review", { status: "success", durationMs: 1200 }],
        ["fix", { status: "failed", durationMs: 40 }],
      ]),
      events: [{ type: "workflow_start", workflow_name: "review_flow" }],
      evaluation: null,
    });
    mockUseWorkflowDAG.mockReturnValue({
      data: {
        nodes: [
          { id: "review", agent: "reviewer", description: "", depends_on: [], tier: null },
          { id: "fix", agent: "fixer", description: "", depends_on: ["review"], tier: null },
        ],
        edges: [{ source: "review", target: "fix" }],
      },
    });

    renderPage();

    const logPanel = screen.getByTestId("mock-step-log-panel");
    expect(logPanel).toHaveAttribute("data-selected-step", "");

    fireEvent.click(screen.getByRole("button", { name: "Mock DAG" }));
    expect(logPanel).toHaveAttribute("data-selected-step", "review");
  });

  it("navigates back to /runs when opened in a fresh tab with no history", () => {
    window.history.replaceState(null, "");
    mockUseWorkflowStream.mockReturnValue({
      stepStates: new Map(),
      events: [],
      workflowStatus: "running",
      evaluation: null,
      error: null,
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();

    fireEvent.click(screen.getByRole("button", { name: /go back/i }));
    expect(screen.getByText("runs page stub")).toBeInTheDocument();
  });

  it("passes permanentRun filename in ?run= when clicking Open scorecard", () => {
    mockUseRuns.mockReturnValue({
      data: [
        {
          run_id: "review_flow-1234abcd",
          filename: "20260714_review_flow-1234abcd_success.json",
          status: "success",
        },
      ],
      isLoading: false,
    });
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "completed",
      error: null,
      stepStates: new Map(),
      events: [],
      evaluation: {
        weighted_score: 90,
        grade: "A",
        passed: true,
        criteria: [],
      },
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage();

    fireEvent.click(screen.getByRole("button", { name: /open scorecard/i }));
    expect(screen.getByTestId("evaluations-probe")).toHaveTextContent(
      "/evaluations?run=20260714_review_flow-1234abcd_success.json",
    );
  });

  it("falls back to runId in ?run= when permanentRun is not yet recorded", () => {
    mockUseRuns.mockReturnValue({ data: [], isLoading: false });
    mockUseWorkflowStream.mockReturnValue({
      workflowStatus: "completed",
      error: null,
      stepStates: new Map(),
      events: [],
      evaluation: {
        weighted_score: 90,
        grade: "A",
        passed: true,
        criteria: [],
      },
    });
    mockUseWorkflowDAG.mockReturnValue({ data: undefined });

    renderPage("/live/review_flow-1234abcd");

    fireEvent.click(screen.getByRole("button", { name: /open scorecard/i }));
    expect(screen.getByTestId("evaluations-probe")).toHaveTextContent(
      "/evaluations?run=review_flow-1234abcd",
    );
  });
});
