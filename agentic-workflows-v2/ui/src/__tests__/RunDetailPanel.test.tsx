import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import RunDetailPanel from "../components/runs/RunDetailPanel";

const mockUseRunDetail = vi.fn();
const mockUseWorkflowDAG = vi.fn();
const mockGetWorkflowEditor = vi.fn();
const mockHealthCheck = vi.fn();
const dagProps: Array<Record<string, unknown>> = [];

vi.mock("../hooks/useRuns", () => ({
  useRunDetail: (...a: unknown[]) => mockUseRunDetail(...a),
  useRunEvaluationDetail: () => ({ isLoading: false, data: { evaluation: null } }),
}));
vi.mock("../hooks/useWorkflows", () => ({
  useWorkflowDAG: (...a: unknown[]) => mockUseWorkflowDAG(...a),
}));
vi.mock("../api/client", () => ({
  runWorkflow: vi.fn(),
  getWorkflowEditor: (...a: unknown[]) => mockGetWorkflowEditor(...a),
  healthCheck: () => mockHealthCheck(),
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
vi.mock("../components/runs/RunDetail", () => ({
  default: ({ selectedStep }: { selectedStep: string | null }) => (
    <div>Steps selected {selectedStep ?? "none"}</div>
  ),
}));

function step(name: string, status: string, extra: Record<string, unknown> = {}) {
  return {
    step_name: name,
    status,
    duration_ms: null,
    model_used: "m1",
    tokens_used: 5,
    tier: 1,
    input: {},
    output: {},
    error: null,
    metadata: null,
    ...extra,
  };
}

function makeRun(over: Record<string, unknown> = {}) {
  return {
    run_id: "run-1",
    workflow_name: "review_flow",
    status: "success",
    success_rate: 0.5,
    total_duration_ms: 1000,
    step_count: 3,
    failed_step_count: 1,
    inputs: {},
    steps: [
      step("write", "success"),
      step("review_code", "failed", { metadata: { model_inferred: true } }),
      step("fix_issues", "pending"),
    ],
    extra: {},
    ...over,
  };
}

const DAG = {
  nodes: [{ id: "write" }, { id: "review_code" }, { id: "fix_issues" }],
  edges: [
    { source: "write", target: "review_code" },
    { source: "review_code", target: "fix_issues" },
  ],
  inputs: [],
};

function setup(
  run: Record<string, unknown> | undefined,
  props: Partial<React.ComponentProps<typeof RunDetailPanel>> = {},
  dag: Record<string, unknown> = { data: DAG, isLoading: false, isError: false }
) {
  mockUseRunDetail.mockReturnValue({
    data: run,
    isLoading: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  });
  mockUseWorkflowDAG.mockReturnValue(dag);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <RunDetailPanel filename="f.json" {...props} />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("RunDetailPanel characterization", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    dagProps.length = 0;
    mockHealthCheck.mockResolvedValue({ status: "ok", version: "0.1.0" });
  });

  it("builds step states and edge counts from the recorded steps", () => {
    setup(makeRun());
    const props = dagProps.at(-1)!;
    const states = props.stepStates as Map<string, Record<string, unknown>>;
    expect(states.get("review_code")).toMatchObject({
      status: "failed",
      modelUsed: "m1",
      tokensUsed: 5,
      modelInferred: true,
    });
    expect(states.get("write")).toMatchObject({ durationMs: undefined, modelInferred: false });
    const counts = props.edgeCounts as Map<string, number>;
    // success source + started target counts; failed source or pending target does not.
    expect([...counts.entries()]).toEqual([["write->review_code", 1]]);
    expect([...(props.kickbackEdges as Set<string>)]).toEqual(["review_code->fix_issues"]);
  });

  it("renders summary metrics, normalising a 0..1 rate and flagging failures", () => {
    setup(makeRun());
    expect(screen.getByText("50%")).toBeInTheDocument();
    expect(screen.getByText("/1")).toBeInTheDocument();
    expect(screen.getByText("failed")).toHaveClass("sr-only");
  });

  it("treats a rate above 1 as an already-scaled percentage", () => {
    setup(makeRun({ success_rate: 92, failed_step_count: 0 }));
    expect(screen.getByText("92%")).toBeInTheDocument();
  });

  it("uses the aside layout by default, page layout on request, and closes", () => {
    const onClose = vi.fn();
    const { unmount } = setup(makeRun(), { onClose });
    expect(screen.getByTestId("run-detail-aside-layout")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close inspector" }));
    expect(onClose).toHaveBeenCalledTimes(1);
    unmount();
    setup(makeRun(), { layout: "page" });
    expect(screen.getByTestId("run-detail-page-layout")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Close inspector" })).toBeNull();
  });

  it("selects a step from the DAG and passes it to the step list", () => {
    setup(makeRun());
    expect(screen.getByText("Steps selected none")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Mock DAG" }));
    expect(screen.getByText("Steps selected review_code")).toBeInTheDocument();
  });

  it("renders routing provenance with pack and per-step resolution", () => {
    setup(
      makeRun({
        extra: {
          routing: {
            source: "pack",
            pack: { id: "p1", version: "2" },
            requested_model_override: "gpt-x",
            resolved_steps: [
              { step: "write", tier: null, provider: null, model: "m" },
              { step: "review_code", tier: 2, provider: "gh", model: "m2" },
            ],
          },
        },
      })
    );
    expect(screen.getByText("p1@2")).toBeInTheDocument();
    expect(screen.getByText("Direct override")).toBeInTheDocument();
    expect(screen.getByText("gpt-x")).toBeInTheDocument();
    expect(screen.getAllByText("—").length).toBeGreaterThanOrEqual(2);
  });

  it("falls back to built-in routing without a pack or override", () => {
    setup(makeRun({ extra: { routing: { source: "default", pack: null, resolved_steps: [] } } }));
    expect(screen.getByText("built-in routing")).toBeInTheDocument();
    expect(screen.queryByText("Direct override")).toBeNull();
    expect(screen.queryByText("Resolved model")).toBeNull();
  });

  it.each([
    [90, "text-el-success", "passed"],
    [60, "text-el-warning", "failed"],
    [30, "text-el-danger", "failed"],
  ])("tones a %s score evaluation", (score, toneClass, badge) => {
    setup(
      makeRun({
        extra: {
          evaluation: {
            weighted_score: score,
            grade: "G",
            passed: badge === "passed",
            criteria: [],
          },
        },
      })
    );
    expect(screen.getByText("G")).toHaveClass(toneClass);
    expect(screen.getByText("Score detail")).toBeInTheDocument();
  });

  it("shows loading, error and unavailable states for the DAG pane", () => {
    const a = setup(makeRun(), {}, { data: undefined, isLoading: true, isError: false });
    expect(screen.getByText("Loading graph…")).toBeInTheDocument();
    a.unmount();
    const b = setup(makeRun(), {}, {
      data: undefined,
      isLoading: false,
      isError: true,
      error: new Error("x"),
    });
    expect(screen.getByText("Couldn't load the workflow DAG.")).toBeInTheDocument();
    b.unmount();
    setup(makeRun(), {}, { data: undefined, isLoading: false, isError: false });
    expect(screen.getByText("Graph unavailable")).toBeInTheDocument();
  });

  it("lazily fetches the YAML on the yaml tab and handles failure and absence", async () => {
    mockGetWorkflowEditor.mockResolvedValueOnce({ source: "name: x\n" });
    setup(makeRun());
    expect(mockGetWorkflowEditor).not.toHaveBeenCalled();
    const spansTab = screen.getByRole("tab", { name: "Spans" });
    const yamlTab = screen.getByRole("tab", { name: "YAML" });
    const spansPanel = screen.getByRole("tabpanel");
    expect(spansPanel).toHaveAttribute("aria-labelledby", spansTab.id);
    expect(spansTab).toHaveAttribute("aria-controls", spansPanel.id);

    fireEvent.mouseDown(yamlTab, { button: 0 });
    await waitFor(() => expect(screen.getByText("name: x")).toBeInTheDocument());
    expect(mockGetWorkflowEditor).toHaveBeenCalledWith("review_flow");
    fireEvent.mouseDown(spansTab, { button: 0 });
    expect(screen.getByTestId("run-detail-aside-layout")).toBeInTheDocument();
  });

  it("reports an unavailable YAML source", async () => {
    mockGetWorkflowEditor.mockResolvedValueOnce({ source: "" });
    setup(makeRun());
    fireEvent.mouseDown(screen.getByRole("tab", { name: "YAML" }), { button: 0 });
    await waitFor(() =>
      expect(screen.getByText("Workflow YAML unavailable")).toBeInTheDocument()
    );
  });

  it("explains a failed YAML load", async () => {
    mockGetWorkflowEditor.mockRejectedValueOnce(new Error("nope"));
    setup(makeRun());
    fireEvent.mouseDown(screen.getByRole("tab", { name: "YAML" }), { button: 0 });
    await waitFor(() =>
      expect(screen.getByText("Couldn't load the workflow YAML.")).toBeInTheDocument()
    );
  });

  it("switches between Spans and YAML tabs with arrow keys", async () => {
    mockGetWorkflowEditor.mockResolvedValueOnce({ source: "name: x\n" });
    setup(makeRun());
    const spansTab = screen.getByRole("tab", { name: "Spans" });
    const yamlTab = screen.getByRole("tab", { name: "YAML" });

    act(() => {
      spansTab.focus();
    });
    fireEvent.keyDown(spansTab, { key: "ArrowRight" });
    await waitFor(() => expect(yamlTab).toHaveFocus());
    expect(yamlTab).toHaveAttribute("aria-selected", "true");
    await waitFor(() => expect(screen.getByText("name: x")).toBeInTheDocument());

    fireEvent.keyDown(yamlTab, { key: "ArrowLeft" });
    await waitFor(() => expect(spansTab).toHaveFocus());
    expect(spansTab).toHaveAttribute("aria-selected", "true");
  });
});
