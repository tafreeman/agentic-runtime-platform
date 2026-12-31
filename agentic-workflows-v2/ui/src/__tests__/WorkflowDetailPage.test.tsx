import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import WorkflowDetailPage from "../pages/WorkflowDetailPage";

const toastSpy = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
}));

vi.mock("sonner", () => ({
  toast: toastSpy,
}));

const mockUseWorkflowDAG = vi.fn();
const mockUseRuns = vi.fn();
const mockRunWorkflow = vi.fn();
const mockFlag = vi.fn();

/** Baseline RunConfigValues the stubbed form emits on render. */
function defaultFormValues() {
  return {
    inputValues: { prompt: "hello" },
    executionProfile: { runtime: "subprocess" },
    rubricId: "",
    modelOverride: "",
    evaluation: {
      enabled: false,
      datasetSource: "none",
      datasetId: "",
      evalSetId: "",
      selectedSamples: [0],
      runsPerRecord: 1,
    },
  };
}

/** Captures the props the page hands to RunConfigForm + the values to emit. */
const formSpy = vi.hoisted(() => ({
  lastProps: null as Record<string, unknown> | null,
  values: null as Record<string, unknown> | null,
}));

vi.mock("../hooks/useWorkflows", () => ({
  useWorkflowDAG: (...args: unknown[]) => mockUseWorkflowDAG(...args),
}));

vi.mock("../hooks/useRuns", () => ({
  useRuns: (...args: unknown[]) => mockUseRuns(...args),
}));

vi.mock("../config/featureFlags", () => ({
  isWorkflowBuilderEnabled: () => mockFlag(),
}));

vi.mock("../api/client", async () => {
  const actual = await vi.importActual("../api/client");
  return {
    ...actual,
    runWorkflow: (...args: unknown[]) => mockRunWorkflow(...args),
  };
});

const availability = vi.hoisted(() => ({
  current: { apiDown: false, checking: false, reason: undefined as string | undefined },
}));

vi.mock("../hooks/useApiAvailability", () => ({
  useApiAvailability: () => availability.current,
}));

vi.mock("../components/dag/WorkflowDAG", () => ({
  default: () => <div>Workflow DAG</div>,
}));

vi.mock("../components/runs/RunList", () => ({
  default: ({ runs }: { runs?: Array<unknown> }) => <div>History {runs?.length ?? 0}</div>,
}));

vi.mock("../components/runs/RunConfigForm", () => ({
  default: (props: {
    onChange: (values: unknown) => void;
    initialEvaluation?: unknown;
  }) => {
    formSpy.lastProps = props as unknown as Record<string, unknown>;
    props.onChange(formSpy.values);
    return <div>Run Config Form</div>;
  },
}));

function renderPage(path = "/workflows/review_flow") {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/workflows/:name" element={<WorkflowDetailPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("WorkflowDetailPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    formSpy.lastProps = null;
    formSpy.values = defaultFormValues();
    availability.current = { apiDown: false, checking: false, reason: undefined };
    mockFlag.mockReturnValue(true);
    mockUseWorkflowDAG.mockReturnValue({
      data: {
        name: "review_flow",
        description: "Review workflow",
        nodes: [{ id: "ingest", agent: "collector", description: "", depends_on: [], tier: null }],
        edges: [],
        inputs: [
          { name: "prompt", type: "string", description: "", default: "", required: true, enum: null },
        ],
      },
      isLoading: false,
    });
    mockUseRuns.mockReturnValue({
      data: [{ filename: "run.json" }],
      isLoading: false,
    });
    mockRunWorkflow.mockResolvedValue({ run_id: "run-123", status: "pending" });
  });

  it("renders the detail page with the edit entrypoint", () => {
    renderPage();

    expect(screen.getByText("Review workflow")).toBeInTheDocument();
    expect(screen.getByText("Workflow DAG")).toBeInTheDocument();
    expect(screen.getByText("Run Config Form")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /edit/i })).toHaveAttribute(
      "href",
      "/workflows/review_flow/edit"
    );
  });

  it("shows a loading state while the DAG loads", () => {
    mockUseWorkflowDAG.mockReturnValue({
      data: undefined,
      isLoading: true,
      isError: false,
    });

    renderPage();

    expect(screen.getByText(/loading workflow graph/i)).toBeInTheDocument();
  });

  it("renders a DAG error alert with a Retry button", () => {
    const refetchDag = vi.fn();
    mockUseWorkflowDAG.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new Error("dag unavailable"),
      refetch: refetchDag,
    });

    renderPage();

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(/dag unavailable/i);
    // Status is carried by an icon plus words, not an ASCII glyph.
    expect(alert).not.toHaveTextContent("[!]");
    expect(alert.querySelector("svg[aria-hidden='true']")).not.toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(refetchDag).toHaveBeenCalledTimes(1);
  });

  it("keeps an unreachable-API DAG failure to a quiet note with Retry", () => {
    const refetchDag = vi.fn();
    mockUseWorkflowDAG.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new Error("API 503: "),
      refetch: refetchDag,
    });

    renderPage();

    expect(screen.getByRole("status")).toHaveTextContent(
      "Couldn't load the workflow graph. The API server is unreachable.",
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(refetchDag).toHaveBeenCalledTimes(1);
  });

  it("disables run and demo run with a visible reason while the API is down", () => {
    availability.current = {
      apiDown: true,
      checking: false,
      reason: "The API server is unreachable. Start it with `just dev`, then retry.",
    };
    mockUseWorkflowDAG.mockReturnValue({
      data: {
        name: "test_deterministic",
        description: "Simple deterministic workflow for testing",
        nodes: [{ id: "echo", agent: "tier0_echo", description: "", depends_on: [], tier: "tier0" }],
        edges: [],
        inputs: [],
      },
      isLoading: false,
      isError: false,
    });

    renderPage("/workflows/test_deterministic");

    const run = screen.getByTestId("run-button");
    const demo = screen.getByRole("button", { name: /demo run/i });
    expect(run).toBeDisabled();
    expect(demo).toBeDisabled();
    expect(run).toHaveAccessibleDescription(/API server is unreachable/);
    expect(demo).toHaveAccessibleDescription(/API server is unreachable/);
    expect(screen.getByText(/runs are disabled/i)).toBeVisible();
    expect(screen.getByText("API offline")).toBeInTheDocument();
    fireEvent.click(run);
    expect(mockRunWorkflow).not.toHaveBeenCalled();
  });

  it("explains a rejected run with the server detail and a remedy", async () => {
    mockRunWorkflow.mockRejectedValue(
      new Error('API 422: {"detail": "unknown model pack review-stable@9"}')
    );

    renderPage();
    fireEvent.click(screen.getByTestId("run-button"));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/unknown model pack review-stable@9/);
    expect(alert).not.toHaveTextContent("[!]");
    expect(alert).toHaveTextContent(/fix the input and try again/i);
    expect(alert).not.toHaveTextContent(/API 422/);
  });

  it("shows an empty graph state when the workflow has no steps", () => {
    mockUseWorkflowDAG.mockReturnValue({
      data: {
        name: "review_flow",
        description: "Review workflow",
        nodes: [],
        edges: [],
        inputs: [],
      },
      isLoading: false,
      isError: false,
    });

    renderPage();

    expect(screen.getByText(/no workflow steps defined/i)).toBeInTheDocument();
  });

  it("starts a run from the page", async () => {
    renderPage();

    fireEvent.click(screen.getByTestId("run-button"));

    await waitFor(() => {
      expect(mockRunWorkflow).toHaveBeenCalledWith({
        workflow: "review_flow",
        input_data: { prompt: "hello" },
        evaluation: undefined,
        execution_profile: { runtime: "subprocess" },
      });
    });
  });

  it("blocks the run and shows an error when a required input is empty", async () => {
    formSpy.values = {
      ...defaultFormValues(),
      inputValues: { prompt: "   " },
    };

    renderPage();

    fireEvent.click(screen.getByTestId("run-button"));

    expect(
      await screen.findByText(/required input 'prompt' must not be empty/i)
    ).toBeInTheDocument();
    // A client-side validation failure points at the form, not the server log.
    expect(screen.getByRole("alert")).toHaveTextContent(
      /fill in the required inputs, then run again/i
    );
    expect(mockRunWorkflow).not.toHaveBeenCalled();
  });

  it("lists every empty required input in the validation error", async () => {
    mockUseWorkflowDAG.mockReturnValue({
      data: {
        name: "review_flow",
        description: "Review workflow",
        nodes: [{ id: "ingest", agent: "collector", description: "", depends_on: [], tier: null }],
        edges: [],
        inputs: [
          { name: "prompt", type: "string", description: "", default: "", required: true, enum: null },
          { name: "code_file", type: "string", description: "", default: "", required: true, enum: null },
        ],
      },
      isLoading: false,
    });
    formSpy.values = { ...defaultFormValues(), inputValues: {} };

    renderPage();

    fireEvent.click(screen.getByTestId("run-button"));

    expect(
      await screen.findByText(/required inputs 'prompt', 'code_file' must not be empty/i)
    ).toBeInTheDocument();
    expect(mockRunWorkflow).not.toHaveBeenCalled();
  });

  it("skips form-input validation for dataset-backed evaluation runs", async () => {
    formSpy.values = {
      ...defaultFormValues(),
      inputValues: { prompt: "" },
      evaluation: {
        enabled: true,
        datasetSource: "repository",
        datasetId: "swe/bench_lite",
        evalSetId: "",
        selectedSamples: [0],
        runsPerRecord: 1,
      },
    };

    renderPage();

    fireEvent.click(screen.getByTestId("run-button"));

    await waitFor(() => {
      expect(mockRunWorkflow).toHaveBeenCalled();
    });
  });

  it("surfaces tier badges in the DAG header when nodes declare a tier", () => {
    mockUseWorkflowDAG.mockReturnValue({
      data: {
        name: "tiered_flow",
        description: "Tiered workflow",
        nodes: [
          { id: "a", agent: "tier0_echo", description: "", depends_on: [], tier: "tier0" },
          { id: "b", agent: "tier1_writer", description: "", depends_on: ["a"], tier: "tier1" },
        ],
        edges: [{ source: "a", target: "b" }],
        inputs: [],
      },
      isLoading: false,
      isError: false,
    });

    renderPage("/workflows/tiered_flow");

    // Shared tier marks: the short "T0" form, explained by title + sr-only.
    expect(screen.getByText("T0")).toBeInTheDocument();
    expect(screen.getByText("T1")).toBeInTheDocument();
    expect(screen.getByText("Tier 1 — capability tier")).toHaveClass("sr-only");
    // Tier marks use the shared capability-tier tokens (T0–T2 = low).
    expect(screen.getByTitle("Tier 1 — capability tier").className).toContain(
      "text-el-tier-low",
    );
    expect(screen.getByText(/2 steps · 1 edge$/)).toBeInTheDocument();
  });

  it("colors tier marks mid for T3, high for T4+, and neutral when unparsable", () => {
    mockUseWorkflowDAG.mockReturnValue({
      data: {
        name: "tiered_flow",
        description: "",
        nodes: [
          { id: "a", agent: "x", description: "", depends_on: [], tier: "tier3" },
          { id: "b", agent: "y", description: "", depends_on: [], tier: "tier5" },
          { id: "c", agent: "z", description: "", depends_on: [], tier: "custom" },
        ],
        edges: [],
        inputs: [],
      },
      isLoading: false,
      isError: false,
    });

    renderPage("/workflows/tiered_flow");

    expect(screen.getByTitle("Tier 3 — capability tier").className).toContain(
      "text-el-tier-mid",
    );
    expect(screen.getByTitle("Tier 5 — capability tier").className).toContain(
      "text-el-tier-high",
    );
    expect(screen.getByTitle("custom — capability tier").className).toContain(
      "text-el-muted",
    );
  });

  it("offers a deterministic no-LLM demo run for the built-in smoke workflow", async () => {
    mockUseWorkflowDAG.mockReturnValue({
      data: {
        name: "test_deterministic",
        description: "Simple deterministic workflow for testing",
        nodes: [{ id: "echo", agent: "tier0_echo", description: "", depends_on: [], tier: "tier0" }],
        edges: [],
        inputs: [
          { name: "input_text", type: "string", description: "", default: "hello", required: true, enum: null },
        ],
      },
      isLoading: false,
      isError: false,
    });

    renderPage("/workflows/test_deterministic");

    fireEvent.click(screen.getByRole("button", { name: /demo run/i }));

    await waitFor(() => {
      expect(mockRunWorkflow).toHaveBeenCalledWith({
        workflow: "test_deterministic",
        input_data: { input_text: "hello" },
        evaluation: undefined,
        execution_profile: { runtime: "subprocess" },
      });
    });
  });

  describe("with the deterministic demo workflow", () => {
    beforeEach(() => {
      mockUseWorkflowDAG.mockReturnValue({
        data: {
          name: "test_deterministic",
          description: "Simple deterministic workflow for testing",
          nodes: [{ id: "echo", agent: "tier0_echo", description: "", depends_on: [], tier: "tier0" }],
          edges: [],
          inputs: [
            { name: "input_text", type: "string", description: "", default: "hello", required: true, enum: null },
          ],
        },
        isLoading: false,
        isError: false,
      });
      formSpy.values = { ...defaultFormValues(), inputValues: { input_text: "hello" } };
    });

    it("replaces a failed demo's error with the error of a later run", async () => {
      mockRunWorkflow
        .mockRejectedValueOnce(new Error('API 422: {"detail": "demo input rejected"}'))
        .mockRejectedValueOnce(new Error('API 422: {"detail": "unknown model pack review-stable@9"}'));

      renderPage("/workflows/test_deterministic");

      fireEvent.click(screen.getByRole("button", { name: /demo run/i }));
      expect(await screen.findByRole("alert")).toHaveTextContent(/demo input rejected/);

      fireEvent.click(screen.getByTestId("run-button"));

      await waitFor(() => {
        expect(screen.getByRole("alert")).toHaveTextContent(/unknown model pack review-stable@9/);
      });
      expect(screen.getByRole("alert")).not.toHaveTextContent(/demo input rejected/);
    });

    it("clears a failed run's error when a demo run starts", async () => {
      mockRunWorkflow
        .mockRejectedValueOnce(new Error('API 422: {"detail": "unknown model pack review-stable@9"}'))
        .mockReturnValueOnce(new Promise(() => {}));

      renderPage("/workflows/test_deterministic");

      fireEvent.click(screen.getByTestId("run-button"));
      expect(await screen.findByRole("alert")).toHaveTextContent(/unknown model pack/);

      fireEvent.click(screen.getByRole("button", { name: /demo run/i }));

      expect(await screen.findByText("Starting demo…")).toBeInTheDocument();
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
  });

  it("passes no initialEvaluation to the form without deep-link params", () => {
    renderPage();

    expect(formSpy.lastProps).not.toBeNull();
    expect(formSpy.lastProps?.initialEvaluation).toBeUndefined();
  });

  it("parses the run-prefill deep link into initialEvaluation", () => {
    renderPage(
      "/workflows/review_flow?eval_source=repository&eval_dataset=swe%2Fbench_lite&samples=0,2&runs=3"
    );

    expect(formSpy.lastProps?.initialEvaluation).toEqual({
      datasetSource: "repository",
      datasetId: "swe/bench_lite",
      evalSetId: undefined,
      sampleText: "0,2",
      runsPerRecord: 3,
    });
  });

  it("routes an eval_set deep link into evalSetId", () => {
    renderPage(
      "/workflows/review_flow?eval_source=eval_set&eval_dataset=eval-bundle&samples=1"
    );

    expect(formSpy.lastProps?.initialEvaluation).toEqual({
      datasetSource: "eval_set",
      datasetId: "",
      evalSetId: "eval-bundle",
      sampleText: "1",
      runsPerRecord: undefined,
    });
  });

  it("ignores a deep link with an unknown eval_source", () => {
    renderPage(
      "/workflows/review_flow?eval_source=bogus&eval_dataset=swe%2Fbench_lite"
    );

    expect(formSpy.lastProps?.initialEvaluation).toBeUndefined();
  });

  it("includes model_override in the run payload only when set", async () => {
    formSpy.values = { ...defaultFormValues(), modelOverride: "ollama:qwen3:8b" };

    renderPage();

    fireEvent.click(screen.getByTestId("run-button"));

    await waitFor(() => {
      expect(mockRunWorkflow).toHaveBeenCalledWith({
        workflow: "review_flow",
        input_data: { prompt: "hello" },
        evaluation: undefined,
        execution_profile: { runtime: "subprocess" },
        model_override: "ollama:qwen3:8b",
      });
    });
  });

  it("includes the selected exact model-pack version in the run payload", async () => {
    formSpy.values = {
      ...defaultFormValues(),
      modelPack: { id: "review-stable", version: 3 },
    };

    renderPage();
    fireEvent.click(screen.getByTestId("run-button"));

    await waitFor(() => {
      expect(mockRunWorkflow).toHaveBeenCalledWith({
        workflow: "review_flow",
        input_data: { prompt: "hello" },
        evaluation: undefined,
        execution_profile: { runtime: "subprocess" },
        model_pack: { id: "review-stable", version: 3 },
      });
    });
  });

  it("omits model_override from the run payload when no override is chosen", async () => {
    renderPage();

    fireEvent.click(screen.getByTestId("run-button"));

    await waitFor(() => {
      expect(mockRunWorkflow).toHaveBeenCalled();
    });
    const payload = mockRunWorkflow.mock.calls.at(-1)?.[0] as Record<
      string,
      unknown
    >;
    expect("model_override" in payload).toBe(false);
  });

  it("updates the Run button label immediately when evaluation is toggled", () => {
    renderPage();

    const runButton = screen.getByTestId("run-button");
    expect(runButton).toHaveTextContent("Run");
    expect(runButton).not.toHaveTextContent("Run with evaluation");

    const onChange = formSpy.lastProps?.onChange as (values: unknown) => void;
    act(() => {
      formSpy.values = {
        ...defaultFormValues(),
        evaluation: {
          ...defaultFormValues().evaluation,
          enabled: true,
        },
      };
      onChange(formSpy.values);
    });

    expect(runButton).toHaveTextContent("Run with evaluation");

    act(() => {
      formSpy.values = {
        ...defaultFormValues(),
        evaluation: {
          ...defaultFormValues().evaluation,
          enabled: false,
        },
      };
      onChange(formSpy.values);
    });

    expect(runButton).toHaveTextContent("Run");
    expect(runButton).not.toHaveTextContent("Run with evaluation");
  });

  it("disables Run and Demo run with an accessible explanation while the DAG is loading", () => {
    mockUseWorkflowDAG.mockReturnValue({
      data: undefined,
      isLoading: true,
      isError: false,
    });

    renderPage("/workflows/test_deterministic");

    const run = screen.getByTestId("run-button");
    const demo = screen.getByRole("button", { name: /demo run/i });
    expect(run).toBeDisabled();
    expect(demo).toBeDisabled();
    expect(run).toHaveAccessibleDescription(/workflow graph is loading/i);
    expect(demo).toHaveAccessibleDescription(/workflow graph is loading/i);
    expect(screen.getByText("Loading graph")).toBeInTheDocument();
  });

  it("disables Run and Demo run with an accessible explanation when the DAG fails to load", () => {
    mockUseWorkflowDAG.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new Error("dag unavailable"),
      refetch: vi.fn(),
    });

    renderPage("/workflows/test_deterministic");

    const run = screen.getByTestId("run-button");
    const demo = screen.getByRole("button", { name: /demo run/i });
    expect(run).toBeDisabled();
    expect(demo).toBeDisabled();
    expect(run).toHaveAccessibleDescription(/workflow graph is unavailable/i);
    expect(demo).toHaveAccessibleDescription(/workflow graph is unavailable/i);
    expect(screen.getByText("Graph unavailable")).toBeInTheDocument();
    fireEvent.click(run);
    expect(mockRunWorkflow).not.toHaveBeenCalled();
  });

  it("stays on the page, refreshes run history, and shows a toast after a batch run", async () => {
    const refetchRuns = vi.fn();
    mockUseRuns.mockReturnValue({
      data: [{ filename: "run.json" }],
      isLoading: false,
      refetch: refetchRuns,
    });
    mockRunWorkflow
      .mockResolvedValueOnce({ run_id: "run-1", status: "pending" })
      .mockResolvedValueOnce({ run_id: "run-2", status: "pending" })
      .mockResolvedValueOnce({ run_id: "run-3", status: "pending" })
      .mockResolvedValueOnce({ run_id: "run-4", status: "pending" });

    formSpy.values = {
      ...defaultFormValues(),
      evaluation: {
        enabled: true,
        datasetSource: "repository",
        datasetId: "swe/bench_lite",
        evalSetId: "",
        selectedSamples: [0, 1],
        runsPerRecord: 2,
      },
    };

    renderPage();
    fireEvent.click(screen.getByTestId("run-button"));

    await waitFor(() => {
      expect(mockRunWorkflow).toHaveBeenCalledTimes(4);
    });
    await waitFor(() => {
      expect(refetchRuns).toHaveBeenCalledTimes(1);
    });
    expect(toastSpy.success).toHaveBeenCalledWith(
      "Started 4 evaluation runs",
      expect.objectContaining({
        action: expect.objectContaining({ label: "View latest" }),
      }),
    );
    // Still on the workflow detail page (not navigated away).
    expect(screen.getByTestId("run-button")).toBeInTheDocument();
  });

  it("passes per-field errors to RunConfigForm for missing required inputs and clears them on edit", async () => {
    mockUseWorkflowDAG.mockReturnValue({
      data: {
        name: "review_flow",
        description: "Review workflow",
        nodes: [{ id: "ingest", agent: "collector", description: "", depends_on: [], tier: null }],
        edges: [],
        inputs: [
          { name: "prompt", type: "string", description: "", default: "", required: true, enum: null },
          { name: "code_file", type: "string", description: "", default: "", required: true, enum: null },
        ],
      },
      isLoading: false,
    });
    formSpy.values = { ...defaultFormValues(), inputValues: { prompt: "", code_file: "" } };

    renderPage();

    fireEvent.click(screen.getByTestId("run-button"));

    await waitFor(() => {
      expect(formSpy.lastProps?.fieldErrors).toEqual({
        prompt: "Required input 'prompt' must not be empty.",
        code_file: "Required input 'code_file' must not be empty.",
      });
    });

    // Editing 'prompt' clears only 'prompt' while keeping 'code_file' invalid.
    const onChange = formSpy.lastProps?.onChange as (values: unknown) => void;
    act(() => {
      onChange({
        ...defaultFormValues(),
        inputValues: { prompt: "Summarize PR", code_file: "" },
      });
    });

    await waitFor(() => {
      expect(formSpy.lastProps?.fieldErrors).toEqual({
        code_file: "Required input 'code_file' must not be empty.",
      });
    });
  });

  describe("partial batch failure and remaining-jobs retry", () => {
    function evalBatchFormValues() {
      return {
        ...defaultFormValues(),
        evaluation: {
          enabled: true,
          datasetSource: "repository",
          datasetId: "swe/bench_lite",
          evalSetId: "",
          selectedSamples: [0, 1],
          runsPerRecord: 2,
        },
      };
    }

    it("refreshes run history and renders the partial-batch recovery banner on mid-batch failure", async () => {
      const refetchRuns = vi.fn();
      mockUseRuns.mockReturnValue({
        data: [{ filename: "run.json" }],
        isLoading: false,
        refetch: refetchRuns,
      });
      mockRunWorkflow
        .mockResolvedValueOnce({ run_id: "code_review-a1b2c3d4", status: "pending" })
        .mockResolvedValueOnce({ run_id: "code_review-e5f6a7b8", status: "pending" })
        .mockRejectedValueOnce(
          new Error('API 503: {"detail": "Upstream queue saturated"}'),
        );
      formSpy.values = evalBatchFormValues();

      renderPage();
      fireEvent.click(screen.getByTestId("run-button"));

      const banner = await screen.findByTestId("partial-batch-banner");
      expect(banner).toHaveAttribute("role", "alert");
      expect(banner).toHaveTextContent(/2 of 4 evaluation runs started/i);
      expect(banner).toHaveTextContent(/sample 1 \(run 1\)/i);
      expect(banner).toHaveTextContent(/The API failed \(HTTP 503\): Upstream queue saturated/);
      expect(banner).toHaveTextContent(/Check the API server log, then retry\./);

      const link1 = screen.getByRole("link", { name: /code_review-a1b2c3d4/i });
      const link2 = screen.getByRole("link", { name: /code_review-e5f6a7b8/i });
      expect(link1).toHaveAttribute("href", "/live/code_review-a1b2c3d4");
      expect(link2).toHaveAttribute("href", "/live/code_review-e5f6a7b8");

      expect(
        screen.getByRole("button", { name: /Retry remaining 2 jobs/i }),
      ).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /Dismiss/i })).toBeInTheDocument();

      await waitFor(() => {
        expect(refetchRuns).toHaveBeenCalledTimes(1);
      });
      expect(mockRunWorkflow).toHaveBeenCalledTimes(3);
    });

    it("retries only the remaining unstarted jobs, disables top-bar Run during retry, and completes cleanly", async () => {
      const refetchRuns = vi.fn();
      mockUseRuns.mockReturnValue({
        data: [{ filename: "run.json" }],
        isLoading: false,
        refetch: refetchRuns,
      });

      let resolveRetryFirst!: (val: { run_id: string; status: string }) => void;
      const retryFirstPromise = new Promise<{ run_id: string; status: string }>(
        (resolve) => {
          resolveRetryFirst = resolve;
        },
      );

      mockRunWorkflow
        .mockResolvedValueOnce({ run_id: "run-1", status: "pending" })
        .mockResolvedValueOnce({ run_id: "run-2", status: "pending" })
        .mockRejectedValueOnce(new Error("API 503: "))
        .mockReturnValueOnce(retryFirstPromise)
        .mockResolvedValueOnce({ run_id: "run-4", status: "pending" });
      formSpy.values = evalBatchFormValues();

      renderPage();
      fireEvent.click(screen.getByTestId("run-button"));

      await screen.findByTestId("partial-batch-banner");
      expect(mockRunWorkflow).toHaveBeenCalledTimes(3);
      expect(refetchRuns).toHaveBeenCalledTimes(1);

      fireEvent.click(
        screen.getByRole("button", { name: /Retry remaining 2 jobs/i }),
      );

      // Top-bar Run button is disabled while the remaining-jobs retry is active.
      await waitFor(() => {
        expect(screen.getByTestId("run-button")).toBeDisabled();
      });

      await act(async () => {
        resolveRetryFirst({ run_id: "run-3", status: "pending" });
      });

      await waitFor(() => {
        expect(mockRunWorkflow).toHaveBeenCalledTimes(5);
      });
      // Calls 4 and 5 must both be for sample_index 1 (never re-submitting sample 0).
      const retryCall1 = mockRunWorkflow.mock.calls[3]?.[0] as {
        evaluation?: { sample_index?: number };
      };
      const retryCall2 = mockRunWorkflow.mock.calls[4]?.[0] as {
        evaluation?: { sample_index?: number };
      };
      expect(retryCall1.evaluation?.sample_index).toBe(1);
      expect(retryCall2.evaluation?.sample_index).toBe(1);

      await waitFor(() => {
        expect(
          screen.queryByTestId("partial-batch-banner"),
        ).not.toBeInTheDocument();
      });
      expect(refetchRuns).toHaveBeenCalledTimes(2);
      expect(toastSpy.success).toHaveBeenCalledWith(
        "Started 4 evaluation runs",
        expect.objectContaining({
          action: expect.objectContaining({ label: "View latest" }),
        }),
      );
    });

    it("merges newly started runs and updates remaining count when a retry also fails partway through", async () => {
      const refetchRuns = vi.fn();
      mockUseRuns.mockReturnValue({
        data: [{ filename: "run.json" }],
        isLoading: false,
        refetch: refetchRuns,
      });
      mockRunWorkflow
        .mockResolvedValueOnce({ run_id: "run-1", status: "pending" })
        .mockResolvedValueOnce({ run_id: "run-2", status: "pending" })
        .mockRejectedValueOnce(new Error("API 503: "))
        .mockResolvedValueOnce({ run_id: "run-3", status: "pending" })
        .mockRejectedValueOnce(new Error('API 502: {"detail": "gateway timeout"}'));
      formSpy.values = evalBatchFormValues();

      renderPage();
      fireEvent.click(screen.getByTestId("run-button"));

      await screen.findByTestId("partial-batch-banner");
      fireEvent.click(
        screen.getByRole("button", { name: /Retry remaining 2 jobs/i }),
      );

      await waitFor(() => {
        expect(screen.getByTestId("partial-batch-banner")).toHaveTextContent(
          /3 of 4 evaluation runs started/i,
        );
      });
      const banner = screen.getByTestId("partial-batch-banner");
      expect(banner).toHaveTextContent(/sample 1 \(run 2\)/i);
      expect(banner).toHaveTextContent(
        /The API server isn't responding \(HTTP 502\)/i,
      );
      expect(screen.getByRole("link", { name: /run-1/i })).toHaveAttribute(
        "href",
        "/live/run-1",
      );
      expect(screen.getByRole("link", { name: /run-2/i })).toHaveAttribute(
        "href",
        "/live/run-2",
      );
      expect(screen.getByRole("link", { name: /run-3/i })).toHaveAttribute(
        "href",
        "/live/run-3",
      );
      expect(
        screen.getByRole("button", { name: /Retry remaining 1 job$/i }),
      ).toBeInTheDocument();
      expect(refetchRuns).toHaveBeenCalledTimes(2);
    });

    it("clears the partial-batch banner when Dismiss is clicked", async () => {
      mockRunWorkflow
        .mockResolvedValueOnce({ run_id: "run-1", status: "pending" })
        .mockRejectedValueOnce(new Error("API 503: "));
      formSpy.values = evalBatchFormValues();

      renderPage();
      fireEvent.click(screen.getByTestId("run-button"));

      await screen.findByTestId("partial-batch-banner");
      fireEvent.click(screen.getByRole("button", { name: /Dismiss/i }));

      expect(
        screen.queryByTestId("partial-batch-banner"),
      ).not.toBeInTheDocument();
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });

    it("clears the stale partial-batch banner when the user edits run configuration", async () => {
      mockRunWorkflow
        .mockResolvedValueOnce({ run_id: "run-1", status: "pending" })
        .mockRejectedValueOnce(new Error("API 503: "));
      formSpy.values = evalBatchFormValues();

      renderPage();
      fireEvent.click(screen.getByTestId("run-button"));

      await screen.findByTestId("partial-batch-banner");

      const onChange = formSpy.lastProps?.onChange as (values: unknown) => void;
      act(() => {
        formSpy.values = {
          ...evalBatchFormValues(),
          evaluation: {
            ...evalBatchFormValues().evaluation,
            selectedSamples: [2, 3],
          },
        };
        onChange(formSpy.values);
      });

      expect(
        screen.queryByTestId("partial-batch-banner"),
      ).not.toBeInTheDocument();
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });

    it("falls back to the standard alert without refreshing runs when the very first batch job fails", async () => {
      const refetchRuns = vi.fn();
      mockUseRuns.mockReturnValue({
        data: [{ filename: "run.json" }],
        isLoading: false,
        refetch: refetchRuns,
      });
      mockRunWorkflow.mockRejectedValueOnce(
        new Error('API 503: {"detail": "server busy"}'),
      );
      formSpy.values = evalBatchFormValues();

      renderPage();
      fireEvent.click(screen.getByTestId("run-button"));

      const alert = await screen.findByRole("alert");
      expect(
        screen.queryByTestId("partial-batch-banner"),
      ).not.toBeInTheDocument();
      expect(alert).toHaveTextContent(/server busy/i);
      expect(refetchRuns).not.toHaveBeenCalled();
    });
  });
});
