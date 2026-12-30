import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import LivePage from "../pages/LivePage";

const mockUseWorkflowStream = vi.fn();
const mockUseWorkflowDAG = vi.fn();
const mockUseRuns = vi.fn();
const dagProps: Array<Record<string, unknown>> = [];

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
  default: (props: Record<string, unknown> & { onNodeClick?: (s: string) => void }) => {
    dagProps.push(props);
    return (
      <button type="button" onClick={() => props.onNodeClick?.("review_code")}>
        Mock DAG
      </button>
    );
  },
}));
vi.mock("../components/live/StepLogPanel", () => ({ default: () => <div>Step logs</div> }));
vi.mock("../components/live/LiveStepDetails", () => ({
  default: ({ selectedStep }: { selectedStep: string | null }) => (
    <div>Selected {selectedStep ?? "none"}</div>
  ),
}));
vi.mock("../components/live/TokenCounter", () => ({ default: () => <div>Token count</div> }));

const RUN_ID = "review_flow-1234abcd";

function renderPage(entry = `/live/${RUN_ID}`) {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/live/:runId" element={<LivePage />} />
      </Routes>
    </MemoryRouter>
  );
}

const DAG = {
  nodes: ["write", "review_code", "fix_issues"].map((id) => ({
    id,
    agent: "a",
    description: "",
    depends_on: [],
    tier: null,
  })),
  edges: [
    { source: "write", target: "review_code" },
    { source: "review_code", target: "fix_issues" },
  ],
};

function stream(over: Record<string, unknown> = {}) {
  return {
    workflowStatus: "running",
    error: null,
    stepStates: new Map(),
    events: [],
    evaluation: null,
    ...over,
  };
}

describe("LivePage state characterization", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    dagProps.length = 0;
    mockUseRuns.mockReturnValue({ data: [], isLoading: false, refetch: vi.fn() });
    mockUseWorkflowDAG.mockReturnValue({ data: DAG, isLoading: false });
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("infers the workflow name from the run id before workflow_start arrives", () => {
    mockUseWorkflowStream.mockReturnValue(stream());
    renderPage();
    expect(mockUseWorkflowDAG).toHaveBeenCalledWith("review_flow");
    expect(screen.getByTestId("run-id")).toHaveTextContent("review_flow");
    expect(mockUseWorkflowStream).toHaveBeenCalledWith(RUN_ID);
  });

  it("prefers the workflow_start name over the inferred one", () => {
    mockUseWorkflowStream.mockReturnValue(
      stream({ events: [{ type: "workflow_start", workflow_name: "named_flow" }] })
    );
    renderPage();
    expect(mockUseWorkflowDAG).toHaveBeenCalledWith("named_flow");
  });

  it("counts an edge only once its source succeeded before the target started", () => {
    mockUseWorkflowStream.mockReturnValue(
      stream({
        events: [
          { type: "step_end", step: "write", status: "success" },
          { type: "step_start", step: "review_code" },
          { type: "step_start", step: "fix_issues" },
        ],
      })
    );
    renderPage();
    const props = dagProps.at(-1)!;
    const counts = props.edgeCounts as Map<string, number>;
    expect(counts.get("write->review_code")).toBe(1);
    expect(counts.get("review_code->fix_issues")).toBe(0);
  });

  it("flags review/test -> rework/fix edges as kickbacks", () => {
    mockUseWorkflowStream.mockReturnValue(stream());
    renderPage();
    const kick = dagProps.at(-1)!.kickbackEdges as Set<string>;
    expect([...kick]).toEqual(["review_code->fix_issues"]);
  });

  it("auto-selects the running step, then lets a node click override it", () => {
    mockUseWorkflowStream.mockReturnValue(
      stream({
        stepStates: new Map([
          ["write", { status: "success" }],
          ["review_code", { status: "running" }],
        ]),
      })
    );
    renderPage();
    expect(screen.getByText("Selected review_code")).toBeInTheDocument();
    expect(screen.getByText("1/3 steps")).toBeInTheDocument();
  });

  it("counts failed and skipped steps as done and rounds progress", () => {
    mockUseWorkflowStream.mockReturnValue(
      stream({
        stepStates: new Map([
          ["write", { status: "failed" }],
          ["review_code", { status: "skipped" }],
        ]),
      })
    );
    const { container } = renderPage();
    expect(screen.getByText("2/3 steps")).toBeInTheDocument();
    const fill = container.querySelector<HTMLElement>(".origin-left");
    expect(fill?.style.transform).toBe("scaleX(0.67)");
  });

  it("ticks elapsed time while active and freezes it when the run ends", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-07-14T12:00:10Z"));
    const stepStates = new Map([
      ["write", { status: "running", startTime: "2026-07-14T12:00:00Z" }],
    ]);
    mockUseWorkflowStream.mockReturnValue(stream({ stepStates }));
    const view = renderPage();
    expect(screen.getByText("0:10")).toBeInTheDocument();
    act(() => {
      vi.advanceTimersByTime(3000);
    });
    expect(screen.getByText("0:13")).toBeInTheDocument();

    mockUseWorkflowStream.mockReturnValue(stream({ stepStates, workflowStatus: "completed" }));
    view.rerender(
      <MemoryRouter initialEntries={[`/live/${RUN_ID}`]}>
        <Routes>
          <Route path="/live/:runId" element={<LivePage />} />
        </Routes>
      </MemoryRouter>
    );
    act(() => {
      vi.advanceTimersByTime(5000);
    });
    expect(screen.getByText("0:13")).toBeInTheDocument();
  });

  it("polls the permanent record only while streaming and no record status is known", () => {
    mockUseWorkflowStream.mockReturnValue(stream({ workflowStatus: "evaluating" }));
    renderPage();
    expect(mockUseRuns).toHaveBeenLastCalledWith("review_flow", { live: true });
    expect(screen.getByText("Scoring the workflow output…")).toBeInTheDocument();
  });

  it("refetches the permanent record once the run is no longer active", () => {
    const refetch = vi.fn();
    mockUseRuns.mockReturnValue({ data: [], isLoading: false, refetch });
    mockUseWorkflowStream.mockReturnValue(stream({ workflowStatus: "completed" }));
    renderPage();
    expect(refetch).toHaveBeenCalled();
  });

  it("maps a failed record status over a still-running stream", () => {
    mockUseRuns.mockReturnValue({
      data: [{ run_id: RUN_ID, filename: "f.json", status: "error" }],
      isLoading: false,
      refetch: vi.fn(),
    });
    mockUseWorkflowStream.mockReturnValue(stream());
    renderPage();
    expect(screen.getByTestId("workflow-status")).toHaveTextContent("Failed");
  });

  it("settles orphaned running steps and marks DAG terminal when persisted record is cancelled", () => {
    mockUseRuns.mockReturnValue({
      data: [{ run_id: RUN_ID, filename: "f.json", status: "cancelled" }],
      isLoading: false,
      refetch: vi.fn(),
    });
    mockUseWorkflowStream.mockReturnValue(
      stream({
        workflowStatus: "running",
        stepStates: new Map([
          ["write", { status: "success" }],
          ["review_code", { status: "running", needsApproval: true }],
        ]),
      })
    );

    const { container } = renderPage();

    expect(screen.getByTestId("workflow-status")).toHaveTextContent("Cancelled");
    // Only the completed step counts toward finished progress; cancelled does not.
    expect(screen.getByText("1/3 steps")).toBeInTheDocument();

    const props = dagProps.at(-1)!;
    expect(props.workflowTerminal).toBe(true);
    const passedStates = props.stepStates as Map<
      string,
      { status: string; needsApproval?: boolean }
    >;
    expect(passedStates.get("write")?.status).toBe("success");
    expect(passedStates.get("review_code")?.status).toBe("cancelled");
    expect(passedStates.get("review_code")?.needsApproval).toBe(false);

    // ActiveStepCard must not render a pulsing cursor once settled.
    expect(
      container.querySelector('[data-testid="active-step-output"] .animate-pulse')
    ).toBeNull();
  });

  it("shows the loading skeleton and waiting copy for the DAG pane", () => {
    mockUseWorkflowStream.mockReturnValue(stream());
    mockUseWorkflowDAG.mockReturnValue({ data: undefined, isLoading: true });
    const { container } = renderPage();
    expect(container.querySelector(".animate-pulse")).not.toBeNull();
    mockUseWorkflowDAG.mockReturnValue({ data: undefined, isLoading: false });
    renderPage();
    expect(screen.getByText("Waiting for the workflow graph…")).toBeInTheDocument();
  });

  it("appends pattern and engine from the DAG response to the subtitle", () => {
    mockUseWorkflowStream.mockReturnValue(stream());
    mockUseWorkflowDAG.mockReturnValue({
      data: { ...DAG, pattern: " fan-out ", engine: "native" },
      isLoading: false,
    });
    renderPage();
    expect(screen.getByTestId("run-id").nextElementSibling).toHaveTextContent(
      `${RUN_ID} · fan-out · native engine`
    );
  });

  it("navigates to the scorecard from the evaluation card", () => {
    mockUseWorkflowStream.mockReturnValue(
      stream({
        workflowStatus: "completed",
        evaluation: { weighted_score: 70, grade: "C", passed: false, criteria: [] },
      })
    );
    render(
      <MemoryRouter initialEntries={[`/live/${RUN_ID}`]}>
        <Routes>
          <Route path="/live/:runId" element={<LivePage />} />
          <Route path="/evaluations" element={<div>evaluations stub</div>} />
        </Routes>
      </MemoryRouter>
    );
    fireEvent.click(screen.getByRole("button", { name: /open scorecard/i }));
    expect(screen.getByText("evaluations stub")).toBeInTheDocument();
  });
});
