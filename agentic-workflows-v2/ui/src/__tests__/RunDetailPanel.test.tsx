import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import RunDetailPanel from "../components/runs/RunDetailPanel";

const mockUseRunDetail = vi.fn();
const mockUseWorkflowDAG = vi.fn();
const mockGetWorkflowEditor = vi.fn();
const mockHealthCheck = vi.fn();
const mockGetRunResumePlan = vi.fn();
const mockResumeRun = vi.fn();
const mockGetRunCheckpoints = vi.fn();
const mockForkRun = vi.fn();
const mockExportRunTrace = vi.fn();
const mockTriggerBlobDownload = vi.fn();
const dagProps: Array<Record<string, unknown>> = [];

vi.mock("../hooks/useRuns", () => ({
  useRunDetail: (...a: unknown[]) => mockUseRunDetail(...a),
  useRunEvaluationDetail: () => ({ isLoading: false, data: { evaluation: null } }),
}));
vi.mock("../hooks/useWorkflows", () => ({
  useWorkflowDAG: (...a: unknown[]) => mockUseWorkflowDAG(...a),
  useEvaluationDatasets: () => ({
    data: {
      repository: [],
      local: [
        {
          id: "datasets/default/code_review_regressions.json",
          name: "code_review_regressions",
          source: "local",
          description: "Local dataset",
          sample_count: 12,
          writable: true,
        },
      ],
      eval_sets: [],
    },
    isLoading: false,
  }),
  useCreateLocalDataset: () => ({
    isPending: false,
    isError: false,
    error: null,
    mutateAsync: vi.fn(),
    reset: vi.fn(),
  }),
  useAppendLocalDatasetSample: () => ({
    isPending: false,
    isError: false,
    error: null,
    mutateAsync: vi.fn(),
    reset: vi.fn(),
  }),
}));
vi.mock("../api/client", () => ({
  runWorkflow: vi.fn(),
  getWorkflowEditor: (...a: unknown[]) => mockGetWorkflowEditor(...a),
  healthCheck: () => mockHealthCheck(),
  getRunResumePlan: (...a: unknown[]) => mockGetRunResumePlan(...a),
  resumeRun: (...a: unknown[]) => mockResumeRun(...a),
  getRunCheckpoints: (...a: unknown[]) => mockGetRunCheckpoints(...a),
  forkRun: (...a: unknown[]) => mockForkRun(...a),
  exportRunTrace: (...a: unknown[]) => mockExportRunTrace(...a),
  triggerBlobDownload: (...a: unknown[]) => mockTriggerBlobDownload(...a),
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
  default: ({
    steps,
    selectedStep,
    onForkFromStep,
    onResumeFromStep,
    primaryResumeStep,
    resumeAvailable,
    resumeDisabledReason,
    stepForkability,
  }: {
    steps?: Array<{ step_name: string; status?: string }>;
    selectedStep: string | null;
    onForkFromStep?: (stepName: string) => void;
    onResumeFromStep?: (stepName: string) => void;
    primaryResumeStep?: string | null;
    resumeAvailable?: boolean;
    resumeDisabledReason?: string | null;
    stepForkability?: ReadonlyMap<
      string,
      { forkable: boolean; reason?: string | null; source?: string }
    >;
  }) => (
    <div>
      <div>Steps selected {selectedStep ?? "none"}</div>
      {onForkFromStep &&
        (steps ?? []).map((step) => {
          const info = stepForkability?.get(step.step_name);
          const canFork = info ? info.forkable : true;
          return (
            <button
              key={`fork-${step.step_name}`}
              type="button"
              disabled={!canFork}
              aria-label={`Fork from ${step.step_name}`}
              title={
                canFork
                  ? `Fork from ${step.step_name}`
                  : (info?.reason ?? `Step ${step.step_name} is not forkable`)
              }
              onClick={() => onForkFromStep(step.step_name)}
            >
              Fork
            </button>
          );
        })}
      {onResumeFromStep &&
        (steps ?? [])
          .filter((step) => step.status === "failed")
          .map((step) => {
            const isPrimary =
              !primaryResumeStep || step.step_name === primaryResumeStep;
            const info = stepForkability?.get(step.step_name);
            const canResume = isPrimary
              ? Boolean(resumeAvailable)
              : info
                ? info.forkable
                : true;
            const title = isPrimary
              ? canResume
                ? `Re-run from ${step.step_name}`
                : (resumeDisabledReason ?? "Checkpoint unavailable")
              : canResume
                ? `Re-run from ${step.step_name}`
                : (info?.reason ?? `Step ${step.step_name} is not forkable`);
            return (
              <button
                key={`resume-${step.step_name}`}
                type="button"
                disabled={!canResume}
                aria-label={`Step re-run from ${step.step_name}`}
                title={title}
                onClick={() => onResumeFromStep(step.step_name)}
              >
                Re-run from {step.step_name}
              </button>
            );
          })}
    </div>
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
      <MemoryRouter initialEntries={["/runs/f.json"]}>
        <Routes>
          <Route path="/runs/:filename" element={<RunDetailPanel filename="f.json" {...props} />} />
          <Route path="/live/:runId" element={<div>Live resumed route</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("RunDetailPanel characterization", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    dagProps.length = 0;
    mockHealthCheck.mockResolvedValue({ status: "ok", version: "0.1.0" });
    mockGetRunResumePlan.mockResolvedValue({
      run_id: "run-1",
      workflow_name: "review_flow",
      available: false,
      reason: "No active checkpoint is available for this run.",
      adapter: null,
      failed_step: "review_code",
      failure_reason: null,
      failed_model: null,
      suggested_model_override: null,
      reused_artifacts: [],
      downstream_steps: [],
      tier_routes: [],
    });
    mockGetRunCheckpoints.mockResolvedValue({
      run_id: "run-1",
      workflow_name: "review_flow",
      status: "success",
      has_live_checkpoint: false,
      default_source: "run_log",
      changed_files: [],
      changed_files_notice: null,
      steps: [
        {
          step_name: "write",
          status: "success",
          tier: 1,
          duration_ms: 100,
          model_used: "m1",
          forkable: true,
          non_forkable_reason: null,
          source: "run_log",
          checkpoint_id: null,
          reused_artifacts: [],
          downstream_steps: [
            { step_name: "write", tier: 1 },
            { step_name: "review_code", tier: 2 },
          ],
          inputs_snapshot: { topic: "auth" },
        },
        {
          step_name: "review_code",
          status: "failed",
          tier: 2,
          duration_ms: 200,
          model_used: "m1",
          forkable: true,
          non_forkable_reason: null,
          source: "run_log",
          checkpoint_id: null,
          reused_artifacts: ["write.draft"],
          downstream_steps: [
            { step_name: "review_code", tier: 2 },
            { step_name: "fix_issues", tier: 2 },
          ],
          inputs_snapshot: { draft: "hello" },
        },
      ],
      tier_routes: [
        {
          tier: 2,
          model: "anthropic:claude-sonnet",
          fallback_models: ["openai:gpt-4o"],
          note: null,
        },
      ],
    });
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

  it("opens ReRunSheet from the action bar, applies fallback model fix, and navigates to /live/{run_id}", async () => {
    mockGetRunResumePlan.mockResolvedValueOnce({
      run_id: "run-1",
      workflow_name: "review_flow",
      available: true,
      reason: null,
      adapter: "langchain",
      failed_step: "review_code",
      failure_reason: "ModelTimeoutError: anthropic:claude-sonnet exceeded 30000ms",
      failed_model: "anthropic:claude-sonnet",
      suggested_model_override: "openai:gpt-4o",
      reused_artifacts: ["write_output"],
      downstream_steps: [
        { step_name: "review_code", tier: 2 },
        { step_name: "fix_issues", tier: 1 },
      ],
      tier_routes: [
        { tier: 2, model: "anthropic:claude-sonnet", note: "fallback enabled" },
      ],
    });
    mockResumeRun.mockResolvedValueOnce({
      run_id: "review_flow-resumed99",
      parent_run_id: "run-1",
      status: "pending",
    });

    setup(makeRun({ status: "failed" }));

    const trigger = await screen.findByRole("button", {
      name: /Re-run from review_code/i,
    });
    await waitFor(() => expect(trigger).toBeEnabled());

    fireEvent.click(trigger);

    expect(
      await screen.findByRole("heading", { name: /Fix & re-run from review_code/i })
    ).toBeInTheDocument();
    expect(screen.getByText("write_output")).toBeInTheDocument();
    expect(screen.getByText(/Use routed fallback model/i)).toBeInTheDocument();

    const confirmBtn = screen.getByRole("button", { name: "Re-run 2 steps" });
    fireEvent.click(confirmBtn);

    await waitFor(() =>
      expect(mockResumeRun).toHaveBeenCalledWith("run-1", {
        model_override: "openai:gpt-4o",
      })
    );
    expect(await screen.findByText("Live resumed route")).toBeInTheDocument();
  });

  it("shows an inline error inside ReRunSheet when resume dispatch fails", async () => {
    mockGetRunResumePlan.mockResolvedValueOnce({
      run_id: "run-1",
      workflow_name: "review_flow",
      available: true,
      reason: null,
      adapter: "langchain",
      failed_step: "review_code",
      failure_reason: null,
      failed_model: null,
      suggested_model_override: null,
      reused_artifacts: ["write_output"],
      downstream_steps: [{ step_name: "review_code", tier: 2 }],
      tier_routes: [],
    });
    mockResumeRun.mockRejectedValueOnce(new Error("API 409: Checkpoint expired"));

    setup(makeRun({ status: "failed" }));

    const trigger = await screen.findByRole("button", {
      name: /Re-run from review_code/i,
    });
    await waitFor(() => expect(trigger).toBeEnabled());
    fireEvent.click(trigger);

    fireEvent.click(screen.getByRole("button", { name: "Re-run 1 step" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "API 409: Checkpoint expired"
    );
  });

  it("disables failed-step resume with an inline explanation when no checkpoint exists while keeping full replay enabled", async () => {
    mockGetRunResumePlan.mockResolvedValueOnce({
      run_id: "run-1",
      workflow_name: "review_flow",
      available: false,
      reason: "No active checkpoint is available for this run.",
      adapter: null,
      failed_step: "review_code",
      failure_reason: null,
      failed_model: null,
      suggested_model_override: null,
      reused_artifacts: [],
      downstream_steps: [],
      tier_routes: [],
    });

    setup(makeRun({ status: "failed" }));

    // Without an active checkpoint, Fork from step is the primary CTA.
    expect(
      screen.getByRole("button", { name: /Fork from step/i })
    ).toBeEnabled();
    await waitFor(() =>
      expect(
        screen.getByText("No active checkpoint is available for this run.")
      ).toBeInTheDocument()
    );

    // Secondary menu shows disabled resume item and enabled replay item.
    const moreBtn = screen.getByRole("button", { name: /More actions/i });
    fireEvent.pointerDown(moreBtn, { button: 0, ctrlKey: false });

    const resumeItem = await screen.findByRole("menuitem", {
      name: /Re-run from review_code/i,
    });
    expect(resumeItem).toHaveAttribute("aria-disabled", "true");
    const replayItem = screen.getByRole("menuitem", {
      name: /Replay with same inputs/i,
    });
    expect(replayItem).not.toHaveAttribute("aria-disabled", "true");
  });

  it("consolidates the action bar into one primary CTA and one More actions menu on a failed run with a checkpoint", async () => {
    mockGetRunResumePlan.mockResolvedValueOnce({
      run_id: "run-1",
      workflow_name: "review_flow",
      available: true,
      reason: null,
      adapter: "langchain",
      failed_step: "review_code",
      failure_reason: null,
      failed_model: null,
      suggested_model_override: null,
      reused_artifacts: ["write_output"],
      downstream_steps: [{ step_name: "review_code", tier: 2 }],
      tier_routes: [],
    });

    setup(makeRun({ status: "failed" }));

    expect(
      await screen.findByRole("button", { name: /^Re-run from review_code$/i })
    ).toBeEnabled();
    // Fork and Replay are housed in the secondary menu, not competing in the bar.
    expect(screen.queryByRole("button", { name: /Fork from step/i })).toBeNull();
    expect(
      screen.queryByRole("button", { name: /Replay with same inputs/i })
    ).toBeNull();

    const moreBtn = screen.getByRole("button", { name: /More actions/i });
    fireEvent.pointerDown(moreBtn, { button: 0, ctrlKey: false });

    expect(
      await screen.findByRole("menuitem", { name: /Fork from step/i })
    ).toHaveTextContent(/optional overrides/i);
    expect(
      screen.getByRole("menuitem", { name: /Replay with same inputs/i })
    ).toHaveTextContent(/original captured inputs/i);
  });

  it("routes per-step Re-run on a non-primary failed step into the guarded fork sheet with failure reason and model override", async () => {
    const multiFailRun = makeRun({
      status: "failed",
      failed_step_count: 2,
      steps: [
        step("write", "success"),
        step("review_code", "failed"),
        step("deploy", "failed", {
          error: "Deploy timed out",
          model_used: "openai:gpt-5",
          tier: 3,
        }),
        step("notify", "pending", { tier: 2 }),
      ],
    });
    mockGetRunResumePlan.mockResolvedValueOnce({
      run_id: "run-1",
      workflow_name: "review_flow",
      available: true,
      reason: null,
      adapter: "langchain",
      failed_step: "review_code",
      failure_reason: "Review error",
      failed_model: "m1",
      suggested_model_override: null,
      reused_artifacts: ["write.draft"],
      downstream_steps: [
        { step_name: "review_code", tier: 2 },
        { step_name: "deploy", tier: 3 },
      ],
      tier_routes: [],
    });
    mockGetRunCheckpoints.mockResolvedValue({
      run_id: "run-1",
      workflow_name: "review_flow",
      status: "failed",
      has_live_checkpoint: true,
      default_source: "live_checkpoint",
      changed_files: ["src/auth/token_validator.py"],
      changed_files_notice: null,
      steps: [
        {
          step_name: "write",
          status: "success",
          tier: 1,
          duration_ms: 100,
          model_used: "m1",
          forkable: true,
          non_forkable_reason: null,
          source: "live_checkpoint",
          checkpoint_id: "cp-1",
          reused_artifacts: [],
          downstream_steps: [{ step_name: "write", tier: 1 }],
          inputs_snapshot: {},
        },
        {
          step_name: "review_code",
          status: "failed",
          tier: 2,
          duration_ms: 200,
          model_used: "m1",
          forkable: true,
          non_forkable_reason: null,
          source: "live_checkpoint",
          checkpoint_id: "cp-2",
          reused_artifacts: ["write.draft"],
          downstream_steps: [
            { step_name: "review_code", tier: 2 },
            { step_name: "deploy", tier: 3 },
            { step_name: "notify", tier: 2 },
          ],
          inputs_snapshot: {},
        },
        {
          step_name: "deploy",
          status: "failed",
          tier: 3,
          duration_ms: 300,
          model_used: "openai:gpt-5",
          forkable: true,
          non_forkable_reason: null,
          source: "live_checkpoint",
          checkpoint_id: "cp-3",
          reused_artifacts: ["write.draft", "review_code.notes"],
          downstream_steps: [
            { step_name: "deploy", tier: 3 },
            { step_name: "notify", tier: 2 },
          ],
          inputs_snapshot: {},
        },
      ],
      tier_routes: [
        {
          tier: 2,
          model: "openai:gpt-5",
          fallback_models: ["anthropic:claude-sonnet-4-5"],
          note: null,
        },
        {
          tier: 3,
          model: "openai:gpt-5",
          fallback_models: ["anthropic:claude-sonnet-4-5"],
          note: null,
        },
      ],
    });
    mockForkRun.mockResolvedValueOnce({
      run_id: "review_flow-deploy-retry",
      forked_from_run: "run-1",
      forked_from_step: "deploy",
      rehydrated_from: "live_checkpoint",
      status: "running",
      changed_files: [],
      changed_files_notice: null,
    });

    setup(multiFailRun);

    const deployResumeBtn = await screen.findByRole("button", {
      name: "Step re-run from deploy",
    });
    await waitFor(() => expect(deployResumeBtn).toBeEnabled());

    fireEvent.click(deployResumeBtn);

    expect(
      await screen.findByRole("heading", { name: /Fork from deploy/i })
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Step failed on/i)
    ).toHaveTextContent("Step failed on openai:gpt-5: Deploy timed out.");
    expect(screen.getByTestId("fork-source-badge")).toHaveTextContent(
      "Live checkpoint"
    );
    expect(screen.getByTestId("changed-files-banner")).toHaveTextContent(
      "src/auth/token_validator.py"
    );
    expect(screen.getByText("review_code.notes")).toBeInTheDocument();

    // Selecting a model override updates tier routes and is sent in forkRun payload.
    fireEvent.change(screen.getByLabelText("Model override"), {
      target: { value: "anthropic:claude-sonnet-4-5" },
    });
    expect(
      screen.getAllByText("anthropic:claude-sonnet-4-5").length
    ).toBeGreaterThanOrEqual(2);

    const confirmBtn = screen.getByRole("button", {
      name: "Fork & run 2 steps",
    });
    expect(confirmBtn).toBeEnabled();
    fireEvent.click(confirmBtn);

    await waitFor(() =>
      expect(mockForkRun).toHaveBeenCalledWith("run-1", {
        from_step: "deploy",
        input_overrides: undefined,
        model_override: "anthropic:claude-sonnet-4-5",
        use_live_checkpoint: true,
      })
    );
    expect(mockResumeRun).not.toHaveBeenCalled();
    expect(await screen.findByText("Live resumed route")).toBeInTheDocument();
  });

  it("guards non-primary failed-step recovery while checkpoints are loading and after error retry", async () => {
    const multiFailRun = makeRun({
      status: "failed",
      failed_step_count: 2,
      steps: [
        step("write", "success"),
        step("review_code", "failed"),
        step("deploy", "failed", {
          error: "Rate limit exceeded",
          model_used: "openai:gpt-5",
          tier: 3,
        }),
        step("notify", "pending", { tier: 2 }),
      ],
    });
    mockGetRunResumePlan.mockResolvedValue({
      run_id: "run-1",
      workflow_name: "review_flow",
      available: true,
      reason: null,
      adapter: "langchain",
      failed_step: "review_code",
      failure_reason: "Review error",
      failed_model: "m1",
      suggested_model_override: null,
      reused_artifacts: ["write.draft"],
      downstream_steps: [{ step_name: "review_code", tier: 2 }],
      tier_routes: [],
    });

    let rejectCheckpoints!: (err: Error) => void;
    const pendingCheckpoints = new Promise((_, reject) => {
      rejectCheckpoints = reject;
    });
    mockGetRunCheckpoints.mockImplementation(() => pendingCheckpoints);

    setup(multiFailRun);

    const deployResumeBtn = await screen.findByRole("button", {
      name: "Step re-run from deploy",
    });
    fireEvent.click(deployResumeBtn);

    // While loading: shows loading indicator, disables confirm, no 1-step fallback.
    expect(
      await screen.findByRole("heading", { name: /Fork from deploy/i })
    ).toBeInTheDocument();
    expect(screen.getByTestId("checkpoints-loading")).toHaveTextContent(
      /Loading checkpoint details/i
    );
    const loadingConfirmBtn = screen.getByRole("button", {
      name: /^Fork & run$/i,
    });
    expect(loadingConfirmBtn).toBeDisabled();
    expect(screen.queryByRole("button", { name: /1 step/i })).toBeNull();

    // When checkpoints fail: shows retryable InlineError and keeps confirm disabled.
    await act(async () => {
      rejectCheckpoints(new Error("API 503: checkpoint store unreachable"));
      await pendingCheckpoints.catch(() => undefined);
    });

    const errBanner = await screen.findByTestId("checkpoints-error");
    expect(errBanner).toHaveTextContent(/Couldn't load checkpoint details/i);
    expect(screen.getByRole("button", { name: /^Fork & run$/i })).toBeDisabled();

    // Retrying recovers the true 2-step downstream dispatch list.
    mockGetRunCheckpoints.mockResolvedValue({
      run_id: "run-1",
      workflow_name: "review_flow",
      status: "failed",
      has_live_checkpoint: true,
      default_source: "live_checkpoint",
      changed_files: [],
      changed_files_notice: null,
      steps: [
        {
          step_name: "deploy",
          status: "failed",
          tier: 3,
          duration_ms: 300,
          model_used: "openai:gpt-5",
          forkable: true,
          non_forkable_reason: null,
          source: "live_checkpoint",
          checkpoint_id: "cp-3",
          reused_artifacts: ["write.draft"],
          downstream_steps: [
            { step_name: "deploy", tier: 3 },
            { step_name: "notify", tier: 2 },
          ],
          inputs_snapshot: {},
        },
      ],
      tier_routes: [],
    });

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    await waitFor(() =>
      expect(screen.queryByTestId("checkpoints-error")).toBeNull()
    );
    expect(
      screen.getByRole("button", { name: "Fork & run 2 steps" })
    ).toBeEnabled();
  });

  it("disables per-step Re-run on a non-primary failed step when its checkpoint marks forkable false", async () => {
    const multiFailRun = makeRun({
      status: "failed",
      failed_step_count: 2,
      steps: [
        step("write", "success"),
        step("review_code", "failed"),
        step("deploy", "failed", { error: "Deploy failed", tier: 3 }),
      ],
    });
    mockGetRunResumePlan.mockResolvedValueOnce({
      run_id: "run-1",
      workflow_name: "review_flow",
      available: true,
      reason: null,
      adapter: "langchain",
      failed_step: "review_code",
      failure_reason: "Review error",
      failed_model: "m1",
      suggested_model_override: null,
      reused_artifacts: ["write.draft"],
      downstream_steps: [{ step_name: "review_code", tier: 2 }],
      tier_routes: [],
    });
    mockGetRunCheckpoints.mockResolvedValueOnce({
      run_id: "run-1",
      workflow_name: "review_flow",
      status: "failed",
      has_live_checkpoint: true,
      default_source: "live_checkpoint",
      changed_files: [],
      changed_files_notice: null,
      steps: [
        {
          step_name: "review_code",
          status: "failed",
          tier: 2,
          duration_ms: 200,
          model_used: "m1",
          forkable: true,
          non_forkable_reason: null,
          source: "live_checkpoint",
          checkpoint_id: "cp-2",
          reused_artifacts: ["write.draft"],
          downstream_steps: [{ step_name: "review_code", tier: 2 }],
          inputs_snapshot: {},
        },
        {
          step_name: "deploy",
          status: "failed",
          tier: 3,
          duration_ms: 300,
          model_used: "m2",
          forkable: false,
          non_forkable_reason: "Upstream step 'review_code' did not complete.",
          source: "run_log",
          checkpoint_id: null,
          reused_artifacts: [],
          downstream_steps: [{ step_name: "deploy", tier: 3 }],
          inputs_snapshot: {},
        },
      ],
      tier_routes: [],
    });

    setup(multiFailRun);

    const primaryResumeBtn = await screen.findByRole("button", {
      name: "Step re-run from review_code",
    });
    const deployResumeBtn = screen.getByRole("button", {
      name: "Step re-run from deploy",
    });
    await waitFor(() => expect(primaryResumeBtn).toBeEnabled());
    await waitFor(() => expect(deployResumeBtn).toBeDisabled());
    expect(deployResumeBtn).toHaveAttribute(
      "title",
      "Upstream step 'review_code' did not complete."
    );
  });

  it("shows loading state and disables fork submit while checkpoints are pending, then backfills inputs_snapshot", async () => {
    let resolveCheckpoints!: (val: unknown) => void;
    const pendingCheckpoints = new Promise((resolve) => {
      resolveCheckpoints = resolve;
    });
    mockGetRunCheckpoints.mockImplementation(() => pendingCheckpoints);

    setup(makeRun({ status: "failed" }));

    fireEvent.click(screen.getByRole("button", { name: /Fork from step/i }));

    expect(await screen.findByTestId("checkpoints-loading")).toHaveTextContent(
      /Loading checkpoint details/i
    );
    expect(screen.queryByTestId("fork-source-badge")).toBeNull();
    expect(screen.queryByText("Rehydrated from run log")).toBeNull();
    expect(screen.getByRole("button", { name: /Fork & run/i })).toBeDisabled();

    await act(async () => {
      resolveCheckpoints({
        run_id: "run-1",
        workflow_name: "review_flow",
        status: "failed",
        has_live_checkpoint: false,
        default_source: "run_log",
        changed_files: [],
        changed_files_notice: null,
        steps: [
          {
            step_name: "write",
            status: "success",
            tier: 1,
            duration_ms: 100,
            model_used: "m1",
            forkable: true,
            non_forkable_reason: null,
            source: "run_log",
            checkpoint_id: null,
            reused_artifacts: [],
            downstream_steps: [{ step_name: "write", tier: 1 }],
            inputs_snapshot: { topic: "hydrated-after-load" },
          },
        ],
        tier_routes: [],
      });
      await pendingCheckpoints;
    });

    await waitFor(() =>
      expect(screen.queryByTestId("checkpoints-loading")).toBeNull()
    );
    expect(screen.getByLabelText("Input overrides (JSON)")).toHaveValue(
      JSON.stringify({ topic: "hydrated-after-load" }, null, 2)
    );
    expect(
      screen.getByRole("button", { name: "Fork & run 1 step" })
    ).toBeEnabled();
  });

  it("shows an InlineError with working retry and hides fabricated run_log badge when checkpoints fetch fails", async () => {
    mockGetRunCheckpoints.mockRejectedValue(
      new Error('API 500: {"detail":"checkpoint store unavailable"}')
    );

    setup(makeRun({ status: "failed" }));

    fireEvent.click(screen.getByRole("button", { name: /Fork from step/i }));

    const errBanner = await screen.findByTestId("checkpoints-error");
    expect(errBanner).toHaveTextContent(/Couldn't load checkpoint details/i);
    expect(errBanner).toHaveTextContent(/checkpoint store unavailable/i);
    expect(screen.queryByTestId("fork-source-badge")).toBeNull();
    expect(screen.queryByText("Rehydrated from run log")).toBeNull();
    expect(screen.getByRole("button", { name: /Fork & run/i })).toBeDisabled();

    // Retry succeeds and recovers the fork sheet.
    mockGetRunCheckpoints.mockResolvedValue({
      run_id: "run-1",
      workflow_name: "review_flow",
      status: "failed",
      has_live_checkpoint: true,
      default_source: "live_checkpoint",
      changed_files: [],
      changed_files_notice: null,
      steps: [
        {
          step_name: "write",
          status: "success",
          tier: 1,
          duration_ms: 100,
          model_used: "m1",
          forkable: true,
          non_forkable_reason: null,
          source: "live_checkpoint",
          checkpoint_id: "cp-1",
          reused_artifacts: [],
          downstream_steps: [{ step_name: "write", tier: 1 }],
          inputs_snapshot: { topic: "recovered" },
        },
      ],
      tier_routes: [],
    });

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    await waitFor(() =>
      expect(screen.queryByTestId("checkpoints-error")).toBeNull()
    );
    expect(screen.getByTestId("fork-source-badge")).toHaveTextContent(
      "Live checkpoint"
    );
    expect(screen.getByLabelText("Input overrides (JSON)")).toHaveValue(
      JSON.stringify({ topic: "recovered" }, null, 2)
    );
    expect(
      screen.getByRole("button", { name: "Fork & run 1 step" })
    ).toBeEnabled();
  });

  it("renders a clickable parent-run lineage link when viewing a forked run", () => {
    setup(
      makeRun({
        run_id: "review_flow-fork-2",
        extra: {
          forked_from_run: "review_flow-parent-1",
          forked_from_step: "review_code",
          rehydrated_from: "run_log",
        },
      })
    );

    const lineageBtn = screen.getByTestId("fork-lineage-link");
    expect(lineageBtn).toHaveTextContent("Forked from review_flow-parent-1 at review_code");
    expect(lineageBtn.className).toContain("min-h-6");
    expect(lineageBtn.className).toContain("py-1");
    expect(lineageBtn.className).not.toContain("py-0.5");

    const copyBtn = screen.getByRole("button", { name: "review_flow-fork-2" });
    expect(copyBtn.className).toContain("min-h-6");
    expect(copyBtn.className).not.toContain("after:-bottom-3");

    fireEvent.click(lineageBtn);
    // Navigating to /runs/review_flow-parent-1 keeps the /runs/:filename route mounted.
    expect(lineageBtn).toBeInTheDocument();
  });

  it("opens the Fork sheet with changed-files banner, validates JSON overrides, and dispatches forkRun", async () => {
    const lightweightCheckpoints = {
      run_id: "run-1",
      workflow_name: "review_flow",
      status: "failed",
      has_live_checkpoint: false,
      default_source: "run_log",
      changed_files: [],
      changed_files_notice: "",
      steps: [
        {
          step_name: "write",
          status: "success",
          tier: 1,
          duration_ms: 100,
          model_used: "m1",
          forkable: true,
          non_forkable_reason: null,
          source: "run_log",
          checkpoint_id: null,
          reused_artifacts: [],
          downstream_steps: [
            { step_name: "write", tier: 1 },
            { step_name: "review_code", tier: 2 },
          ],
          inputs_snapshot: {},
        },
        {
          step_name: "review_code",
          status: "failed",
          tier: 2,
          duration_ms: 200,
          model_used: "m1",
          forkable: true,
          non_forkable_reason: null,
          source: "run_log",
          checkpoint_id: null,
          reused_artifacts: ["write.draft"],
          downstream_steps: [
            { step_name: "review_code", tier: 2 },
            { step_name: "fix_issues", tier: 2 },
          ],
          inputs_snapshot: {},
        },
        {
          step_name: "fix_issues",
          status: "pending",
          tier: 2,
          duration_ms: null,
          model_used: null,
          forkable: false,
          non_forkable_reason: "Upstream step 'review_code' did not complete successfully.",
          source: "run_log",
          checkpoint_id: null,
          reused_artifacts: [],
          downstream_steps: [{ step_name: "fix_issues", tier: 2 }],
          inputs_snapshot: {},
        },
      ],
      tier_routes: [
        {
          tier: 2,
          model: "anthropic:claude-sonnet",
          fallback_models: ["openai:gpt-4o"],
          note: null,
        },
      ],
    };
    const fullCheckpoints = {
      ...lightweightCheckpoints,
      changed_files: ["prompts/review.yaml"],
      changed_files_notice:
        "[Resume notice] 1 tracked file(s) changed on disk: prompts/review.yaml",
      steps: [
        {
          ...lightweightCheckpoints.steps[0]!,
          inputs_snapshot: { topic: "auth" },
        },
        {
          ...lightweightCheckpoints.steps[1]!,
          inputs_snapshot: { draft: "original" },
        },
        lightweightCheckpoints.steps[2]!,
      ],
    };
    mockGetRunCheckpoints.mockImplementation(
      async (_runId: string, opts?: { includeSnapshots?: boolean; checkFiles?: boolean }) =>
        opts?.includeSnapshots === false && opts?.checkFiles === false
          ? lightweightCheckpoints
          : fullCheckpoints
    );
    mockForkRun.mockResolvedValueOnce({
      run_id: "review_flow-fork-99",
      forked_from_run: "run-1",
      forked_from_step: "review_code",
      rehydrated_from: "run_log",
      status: "running",
      changed_files: ["prompts/review.yaml"],
      changed_files_notice: null,
    });

    setup(makeRun({ status: "failed" }));

    // Initial view uses lightweight checkpoints only (no snapshots, no file hashing).
    await waitFor(() =>
      expect(mockGetRunCheckpoints).toHaveBeenCalledWith("run-1", {
        includeSnapshots: false,
        checkFiles: false,
      })
    );
    expect(mockGetRunCheckpoints).toHaveBeenCalledTimes(1);

    // Non-forkable step button is disabled with its reason tooltip on initial render.
    const fixIssuesForkBtn = screen.getByRole("button", {
      name: "Fork from fix_issues",
    });
    await waitFor(() => expect(fixIssuesForkBtn).toBeDisabled());
    expect(fixIssuesForkBtn).toHaveAttribute(
      "title",
      "Upstream step 'review_code' did not complete successfully."
    );
    expect(
      screen.getByRole("button", { name: "Fork from write" })
    ).toBeEnabled();

    // Open Fork sheet from the action bar -> lazily triggers full checkpoints fetch.
    fireEvent.click(screen.getByRole("button", { name: /Fork from step/i }));

    await waitFor(() =>
      expect(mockGetRunCheckpoints).toHaveBeenCalledWith("run-1")
    );
    expect(
      await screen.findByRole("heading", { name: /Fork from write/i })
    ).toBeInTheDocument();
    expect(screen.getByTestId("fork-source-badge")).toHaveTextContent(
      "Rehydrated from run log"
    );
    expect(await screen.findByTestId("changed-files-banner")).toHaveTextContent(
      "prompts/review.yaml"
    );
    const overridesInput = screen.getByLabelText("Input overrides (JSON)");
    await waitFor(() =>
      expect(overridesInput).toHaveValue(JSON.stringify({ topic: "auth" }, null, 2))
    );

    // Switch target step to review_code -> loads review_code's snapshot.
    fireEvent.change(screen.getByLabelText("Start from step"), {
      target: { value: "review_code" },
    });
    expect(
      screen.getByRole("heading", { name: /Fork from review_code/i })
    ).toBeInTheDocument();
    expect(overridesInput).toHaveValue(
      JSON.stringify({ draft: "original" }, null, 2)
    );

    // Enter invalid JSON -> confirm disabled and alert linked via aria-invalid/aria-describedby.
    fireEvent.change(overridesInput, { target: { value: "{bad json" } });
    const overridesAlert = screen.getByRole("alert");
    expect(overridesAlert).toHaveTextContent(/Invalid JSON in input overrides/i);
    expect(overridesAlert.id).not.toBe("");
    expect(overridesInput).toHaveAttribute("aria-invalid", "true");
    expect(overridesInput).toHaveAttribute("aria-describedby", overridesAlert.id);
    expect(
      screen.getByRole("button", { name: "Fork & run 2 steps" })
    ).toBeDisabled();

    // Fix JSON and select model override -> clears aria-invalid and alert.
    fireEvent.change(overridesInput, {
      target: { value: '{"draft": "updated"}' },
    });
    expect(overridesInput).not.toHaveAttribute("aria-invalid");
    expect(screen.queryByRole("alert")).toBeNull();
    fireEvent.change(screen.getByLabelText("Model override"), {
      target: { value: "openai:gpt-4o" },
    });

    const confirmBtn = screen.getByRole("button", {
      name: "Fork & run 2 steps",
    });
    expect(confirmBtn).toBeEnabled();
    fireEvent.click(confirmBtn);

    await waitFor(() =>
      expect(mockForkRun).toHaveBeenCalledWith("run-1", {
        from_step: "review_code",
        input_overrides: { draft: "updated" },
        model_override: "openai:gpt-4o",
        use_live_checkpoint: true,
      })
    );
    expect(await screen.findByText("Live resumed route")).toBeInTheDocument();
  });

  it("preserves user edits made before lazy fork details resolve and resets dirty state on step switch", async () => {
    const lightweightCheckpoints = {
      run_id: "run-1",
      workflow_name: "review_flow",
      status: "failed",
      has_live_checkpoint: false,
      default_source: "run_log",
      changed_files: [],
      changed_files_notice: "",
      steps: [
        {
          step_name: "write",
          status: "success",
          tier: 1,
          duration_ms: 100,
          model_used: "m1",
          forkable: true,
          non_forkable_reason: null,
          source: "run_log",
          checkpoint_id: null,
          reused_artifacts: [],
          downstream_steps: [{ step_name: "write", tier: 1 }],
          inputs_snapshot: {},
        },
        {
          step_name: "review_code",
          status: "failed",
          tier: 2,
          duration_ms: 200,
          model_used: "m1",
          forkable: true,
          non_forkable_reason: null,
          source: "run_log",
          checkpoint_id: null,
          reused_artifacts: ["write.draft"],
          downstream_steps: [{ step_name: "review_code", tier: 2 }],
          inputs_snapshot: {},
        },
      ],
      tier_routes: [],
    };
    const fullCheckpoints = {
      ...lightweightCheckpoints,
      steps: [
        {
          ...lightweightCheckpoints.steps[0]!,
          inputs_snapshot: { topic: "server-snapshot" },
        },
        {
          ...lightweightCheckpoints.steps[1]!,
          inputs_snapshot: { draft: "review-snapshot" },
        },
      ],
    };

    let resolveFull!: (val: typeof fullCheckpoints) => void;
    const fullPromise = new Promise<typeof fullCheckpoints>((resolve) => {
      resolveFull = resolve;
    });

    mockGetRunCheckpoints.mockImplementation(
      (_runId: string, opts?: { includeSnapshots?: boolean; checkFiles?: boolean }) =>
        opts?.includeSnapshots === false && opts?.checkFiles === false
          ? Promise.resolve(lightweightCheckpoints)
          : fullPromise
    );

    setup(makeRun({ status: "failed" }));

    await waitFor(() =>
      expect(mockGetRunCheckpoints).toHaveBeenCalledWith("run-1", {
        includeSnapshots: false,
        checkFiles: false,
      })
    );

    // Open fork sheet while full checkpoints request is still pending.
    fireEvent.click(screen.getByRole("button", { name: /Fork from step/i }));
    const overridesInput = await screen.findByLabelText("Input overrides (JSON)");

    // User types custom JSON before full details arrive.
    fireEvent.change(overridesInput, {
      target: { value: '{"topic": "user-typed"}' },
    });

    // Full details resolve -> user's edits must NOT be overwritten.
    await act(async () => {
      resolveFull(fullCheckpoints);
      await fullPromise;
    });
    expect(overridesInput).toHaveValue('{"topic": "user-typed"}');

    // Switching step resets dirty flag and loads the newly selected step's snapshot.
    fireEvent.change(screen.getByLabelText("Start from step"), {
      target: { value: "review_code" },
    });
    expect(overridesInput).toHaveValue(
      JSON.stringify({ draft: "review-snapshot" }, null, 2)
    );
  });

  it("shows Compare with parent for forked runs, preserves fork lineage link, and delegates or opens drawer", () => {
    const onCompareWithParent = vi.fn();
    const forkedRun = makeRun({
      run_id: "run-child",
      extra: {
        forked_from_run: "run-parent",
        forked_from_step: "review_code",
      },
    });

    const { unmount } = setup(forkedRun, { onCompareWithParent });
    expect(screen.getByTestId("fork-lineage-link")).toBeInTheDocument();
    const compareBtn = screen.getByTestId("compare-with-parent-button");
    expect(compareBtn).toHaveTextContent("Compare with parent");

    fireEvent.click(compareBtn);
    expect(onCompareWithParent).toHaveBeenCalledWith("run-parent", "f.json");
    unmount();

    // Without onCompareWithParent (standalone /runs/:filename), opens drawer locally.
    setup(forkedRun);
    fireEvent.click(screen.getByTestId("compare-with-parent-button"));
    const dialog = screen.getByRole("dialog", { name: "Compare run with its parent" });
    expect(within(dialog).getByTestId("run-trace-diff-drawer")).toBeInTheDocument();
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.queryByTestId("run-trace-diff-drawer")).not.toBeInTheDocument();
  });

  it("does not show Compare with parent for non-forked runs", () => {
    setup(makeRun({ extra: {} }));
    expect(screen.queryByTestId("compare-with-parent-button")).not.toBeInTheDocument();
  });

  it("renders an Export button in the inspector action bar", () => {
    setup(makeRun({ status: "failed" }));
    const exportBtn = screen.getByRole("button", { name: /Export/i });
    expect(exportBtn).toBeEnabled();
  });

  it("opens Add run to dataset sheet when Add to dataset is clicked", () => {
    setup(
      makeRun({
        status: "failed",
        inputs: { task: "Review auth diff", diff_path: "src/auth.ts" },
      })
    );
    const addBtn = screen.getByRole("button", { name: /Add to dataset/i });
    expect(addBtn).toBeEnabled();
    fireEvent.click(addBtn);
    const dialog = screen.getByRole("dialog", { name: "Add run to dataset" });
    expect(dialog).toBeInTheDocument();
    expect(
      (within(dialog).getByLabelText(/Run inputs/i) as HTMLTextAreaElement).value
    ).toContain("src/auth.ts");
  });

  it("disables Add to dataset with explanatory tooltip when inputs are null or API is down", async () => {
    const { unmount } = setup(makeRun({ status: "failed", inputs: null }));
    const disabledNoInputs = screen.getByRole("button", {
      name: /Add to dataset/i,
    });
    expect(disabledNoInputs).toBeDisabled();
    expect(disabledNoInputs).toHaveAttribute(
      "title",
      expect.stringMatching(/no captured inputs/i)
    );
    unmount();

    mockHealthCheck.mockRejectedValue(new Error("Connection refused"));
    setup(makeRun({ status: "failed", inputs: { task: "Review diff" } }));
    await waitFor(() => {
      const disabledApiDown = screen.getByRole("button", {
        name: /Add to dataset/i,
      });
      expect(disabledApiDown).toBeDisabled();
      expect(disabledApiDown).toHaveAttribute(
        "title",
        expect.stringMatching(/unavailable|reachable/i)
      );
    });
  });
});
