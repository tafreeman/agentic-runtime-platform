import { createRef } from "react";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import CopyId from "../components/common/CopyId";
import { LiveStatus } from "../components/el/LiveStatus";
import RunComparePanel from "../components/evaluations/RunComparePanel";
import { PackBuilder } from "../components/models/pack-builder/PackBuilder";
import { draftFromPack } from "../components/models/pack-builder/packDraft";
import ProbeFilterToolbar from "../components/models/probe-list/ProbeFilterToolbar";
import EvaluationsPage from "../pages/EvaluationsPage";
import RunsFilterBar from "../pages/runs/RunsFilterBar";
import WorkflowEditorPage from "../pages/WorkflowEditorPage";
import WorkflowEditorCanvas from "../pages/workflow-editor/WorkflowEditorCanvas";
import WorkflowEditorValidation from "../pages/workflow-editor/WorkflowEditorValidation";
import { getValidationBadge } from "../pages/workflow-editor/styles";
import type { RunSummary, TierModelInfo, WorkflowEditorDocument } from "../api/types";

const mockUseWorkflowEditor = vi.fn();
const mockUseRuns = vi.fn();
const mockEvaluateRun = vi.fn();
const mockCompareRuns = vi.fn();

vi.mock("../hooks/useWorkflows", () => ({
  useWorkflowEditor: (...args: unknown[]) => mockUseWorkflowEditor(...args),
  useWorkflows: () => ({ data: ["code_review"], isLoading: false }),
  useCreateWorkflow: () => ({
    mutateAsync: vi.fn(),
    isPending: false,
  }),
  useDuplicateWorkflow: () => ({
    mutateAsync: vi.fn(),
    isPending: false,
  }),
}));

vi.mock("../hooks/useRuns", () => ({
  useRuns: (...args: unknown[]) => mockUseRuns(...args),
  useRunDetail: () => ({
    data: undefined,
    isLoading: false,
    isError: false,
    error: null,
  }),
}));

vi.mock("../hooks/useApiAvailability", () => ({
  useApiAvailability: () => ({ apiDown: false, checking: false, reason: null }),
}));

vi.mock("../api/client", () => ({
  healthCheck: vi.fn().mockResolvedValue({ status: "ok", version: "test" }),
  evaluateRun: (...args: unknown[]) => mockEvaluateRun(...args),
  compareRuns: (...args: unknown[]) => mockCompareRuns(...args),
  saveWorkflowEditor: vi.fn(),
  saveWorkflowEditorDocument: vi.fn(),
  validateWorkflowEditor: vi.fn(),
  validateWorkflowEditorDocument: vi.fn(),
  exportWorkflow: vi.fn(),
  triggerBlobDownload: vi.fn(),
  listPersonas: vi.fn().mockResolvedValue({ personas: [] }),
  listTools: vi.fn().mockResolvedValue({ tools: [] }),
  listObservers: vi.fn().mockResolvedValue({ observers: [] }),
  probeModels: vi.fn().mockResolvedValue({
    available_providers: [],
    unavailable_providers: [],
    tier_defaults: {},
    models: [],
    no_llm_mode: true,
  }),
}));

vi.mock("../components/dag/WorkflowDAG", () => ({
  default: () => <div data-testid="mock-dag" />,
}));

function makeQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
}

function makeRunSummary(overrides: Partial<RunSummary> = {}): RunSummary {
  return {
    filename: "run-a.json",
    run_id: "run-a",
    workflow_name: "code_review",
    status: "success",
    success_rate: 1,
    step_count: 2,
    failed_step_count: 0,
    total_duration_ms: 1200,
    start_time: "2026-01-01T00:00:00Z",
    end_time: "2026-01-01T00:00:01Z",
    ...overrides,
  };
}

describe("LiveStatus primitive", () => {
  it("renders role=status and aria-live=polite by default", () => {
    render(<LiveStatus>Saved</LiveStatus>);
    const region = screen.getByRole("status");
    expect(region).toHaveAttribute("aria-live", "polite");
    expect(region).not.toHaveAttribute("aria-atomic");
    expect(region).toHaveTextContent("Saved");
    expect(region.tagName).toBe("DIV");
  });

  it("renders role=alert and aria-live=assertive when tone='alert'", () => {
    render(
      <LiveStatus tone="alert" as="p">
        Validation failed
      </LiveStatus>,
    );
    const alert = screen.getByRole("alert");
    expect(alert).toHaveAttribute("aria-live", "assertive");
    expect(alert.tagName).toBe("P");
    expect(alert).toHaveTextContent("Validation failed");
  });

  it("supports srOnly, atomic, and inline span rendering", () => {
    render(
      <LiveStatus as="span" srOnly atomic data-testid="sr-status">
        3 matches
      </LiveStatus>,
    );
    const region = screen.getByTestId("sr-status");
    expect(region.tagName).toBe("SPAN");
    expect(region).toHaveAttribute("role", "status");
    expect(region).toHaveAttribute("aria-live", "polite");
    expect(region).toHaveAttribute("aria-atomic", "true");
    expect(region.className).toContain("sr-only");
  });
});

describe("WorkflowEditorCanvas Connections strip", () => {
  const sampleGraph = {
    nodes: [
      {
        id: "ingest",
        agent: "tier1_collector",
        description: "",
        depends_on: [],
        tier: "t1",
        persona: null,
        model: null,
      },
      {
        id: "review",
        agent: "tier2_reviewer",
        description: "",
        depends_on: ["ingest"],
        tier: "t2",
        persona: null,
        model: null,
      },
    ],
    edges: [
      {
        id: "ingest->review",
        source: "ingest",
        target: "review",
        label: "report",
        mappings: ["report = ${steps.ingest.outputs.report}"],
        when: null,
      },
    ],
  };

  it("renders a keyboard-accessible button for each edge with aria-pressed state", () => {
    const onSelect = vi.fn();
    const { rerender } = render(
      <WorkflowEditorCanvas
        graph={sampleGraph}
        mode="visual"
        isReadOnly={false}
        selection={null}
        onAddStep={vi.fn()}
        onSelect={onSelect}
        onConnect={vi.fn()}
      />,
    );

    const edgeButton = screen.getByRole("button", { name: /ingest.*review/i });
    expect(edgeButton).toHaveAttribute("aria-pressed", "false");

    edgeButton.focus();
    expect(edgeButton).toHaveFocus();
    fireEvent.click(edgeButton);
    expect(onSelect).toHaveBeenCalledWith({ kind: "edge", id: "ingest->review" });

    rerender(
      <WorkflowEditorCanvas
        graph={sampleGraph}
        mode="visual"
        isReadOnly={false}
        selection={{ kind: "edge", id: "ingest->review" }}
        onAddStep={vi.fn()}
        onSelect={onSelect}
        onConnect={vi.fn()}
      />,
    );

    expect(screen.getByRole("button", { name: /ingest.*review/i })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("shows an empty message when there are no edges", () => {
    render(
      <WorkflowEditorCanvas
        graph={{ nodes: sampleGraph.nodes, edges: [] }}
        mode="visual"
        isReadOnly={false}
        selection={null}
        onAddStep={vi.fn()}
        onSelect={vi.fn()}
        onConnect={vi.fn()}
      />,
    );
    expect(screen.getByText("no connections defined")).toBeInTheDocument();
  });

  it("opens EdgeInspector in WorkflowEditorPage when selecting an edge from the Connections strip", () => {
    const editorData: WorkflowEditorDocument = {
      name: "review",
      description: "Test workflow",
      read_only: false,
      source: "name: review\nsteps: []\n",
      nodes: [
        { id: "ingest", agent: "tier1_collector", description: "", depends_on: [], tier: null },
        { id: "review", agent: "tier2_reviewer", description: "", depends_on: ["ingest"], tier: null },
      ],
      edges: [{ source: "ingest", target: "review" }],
      steps: [],
      document: {
        name: "review",
        description: "Test workflow",
        steps: [
          { name: "ingest", agent: "tier1_collector", depends_on: [], inputs: {}, outputs: {} },
          {
            name: "review",
            agent: "tier2_reviewer",
            depends_on: ["ingest"],
            inputs: { report: "${steps.ingest.outputs.report}" },
            outputs: {},
          },
        ],
      },
    };
    mockUseWorkflowEditor.mockReturnValue({
      data: editorData,
      isLoading: false,
      isError: false,
      error: null,
    });

    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter initialEntries={["/workflows/review/edit"]}>
          <Routes>
            <Route path="/workflows/:name/edit" element={<WorkflowEditorPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const edgeBtn = screen.getByRole("button", { name: /ingest.*review/i });
    expect(edgeBtn).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(edgeBtn);
    expect(edgeBtn).toHaveAttribute("aria-pressed", "true");
    // EdgeInspector opens showing data mappings / remove edge controls
    expect(screen.getByRole("button", { name: /remove edge/i })).toBeInTheDocument();
  });
});

describe("WorkflowEditorValidation severity labels and live regions", () => {
  it("renders explicit Error and Warning text labels and keeps live regions mounted", () => {
    const { rerender } = render(
      <WorkflowEditorValidation
        badge={getValidationBadge([])}
        issues={[]}
        isValidating={false}
        validateError={null}
        saveError={null}
      />,
    );

    // Status badge and both alert regions are mounted before errors occur
    const statusBadge = screen.getByRole("status");
    expect(statusBadge).toHaveAttribute("aria-live", "polite");
    expect(statusBadge).toHaveTextContent("not validated");

    const initialAlerts = screen.getAllByRole("alert");
    expect(initialAlerts).toHaveLength(2);
    for (const alert of initialAlerts) {
      expect(alert).toHaveAttribute("aria-live", "assertive");
      expect(alert).toHaveTextContent("");
    }

    const issues = [
      { level: "error" as const, message: "Missing agent field", path: "steps[0].agent" },
      { level: "warning" as const, message: "Unused output", path: "steps[1].outputs" },
    ];

    rerender(
      <WorkflowEditorValidation
        badge={getValidationBadge(issues)}
        issues={issues}
        isValidating={false}
        validateError={new Error("Validation endpoint failed")}
        saveError={new Error("Save rejected")}
      />,
    );

    expect(screen.getByRole("status")).toHaveTextContent("1 blocking · 1 warning");
    expect(screen.getByText("Error")).toBeInTheDocument();
    expect(screen.getByText("Warning")).toBeInTheDocument();
    expect(screen.getByText("Missing agent field")).toBeInTheDocument();
    expect(screen.getByText("Unused output")).toBeInTheDocument();

    const updatedAlerts = screen.getAllByRole("alert");
    expect(updatedAlerts[0]).toHaveTextContent("Validation endpoint failed");
    expect(updatedAlerts[1]).toHaveTextContent("Save rejected");
  });
});

describe("WorkflowEditorPage EditorStatusNotice live regions", () => {
  it("uses mounted role=status for loading and role=alert for errors", () => {
    mockUseWorkflowEditor.mockReturnValue({
      data: undefined,
      isLoading: true,
      isError: false,
      error: null,
    });

    const queryClient = makeQueryClient();
    const { rerender } = render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/workflows/review/edit"]}>
          <Routes>
            <Route path="/workflows/:name/edit" element={<WorkflowEditorPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(screen.getByRole("status")).toHaveTextContent("Loading workflow editor...");
    expect(screen.getByRole("alert")).toHaveTextContent("");

    mockUseWorkflowEditor.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new Error("Disk read error"),
    });

    rerender(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/workflows/review/edit"]}>
          <Routes>
            <Route path="/workflows/:name/edit" element={<WorkflowEditorPage />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(screen.getByRole("status")).toHaveTextContent("");
    expect(screen.getByRole("alert")).toHaveTextContent(/Unable to load workflow editor\./);
    expect(screen.getByRole("alert")).toHaveTextContent(/Disk read error/);
  });
});

describe("CopyId live status", () => {
  beforeEach(() => {
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: vi.fn() },
      configurable: true,
    });
  });

  it("updates a mounted sr-only role=status region without changing the button accessible name", () => {
    render(<CopyId text="run-abc123" />);

    const button = screen.getByRole("button", { name: "run-abc123" });
    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(status.className).toContain("sr-only");
    expect(status).toHaveTextContent("");

    fireEvent.click(button);

    expect(navigator.clipboard.writeText).toHaveBeenCalledWith("run-abc123");
    expect(status).toHaveTextContent("Copied");
    // Accessible name of the button itself must remain unchanged
    expect(screen.getByRole("button", { name: "run-abc123" })).toBe(button);
  });
});

describe("EvaluationsPage and RunComparePanel live status regions", () => {
  it("announces evaluation score inside a mounted role=status region", async () => {
    mockUseRuns.mockReturnValue({
      data: [makeRunSummary({ filename: "unscored.json", run_id: "unscored" })],
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    });
    mockEvaluateRun.mockResolvedValue({
      evaluation: {
        weighted_score: 8.5,
        grade: "B",
        overall_score: 8.5,
        criteria: [],
      },
    });

    render(
      <QueryClientProvider client={makeQueryClient()}>
        <MemoryRouter>
          <EvaluationsPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const statusRegionsBefore = screen.getAllByRole("status");
    expect(statusRegionsBefore.length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole("button", { name: "Evaluate run" }));
    const drawer = screen.getByRole("region", { name: "evaluation actions" });
    fireEvent.click(within(drawer).getByRole("button", { name: /code_review/i }));
    fireEvent.click(
      within(drawer).getByRole("button", { name: "Evaluate run" }),
    );

    await waitFor(() => {
      const scoredRegion = screen
        .getAllByRole("status")
        .find((el) => /Scored 8\.5 · B/.test(el.textContent ?? ""));
      expect(scoredRegion).toBeDefined();
    });
  });

  it("announces pending comparison state inside a mounted role=status region", async () => {
    let resolveCompare!: (val: unknown) => void;
    mockCompareRuns.mockReturnValue(
      new Promise((resolve) => {
        resolveCompare = resolve;
      }),
    );

    render(
      <QueryClientProvider client={makeQueryClient()}>
        <RunComparePanel
          runs={[
            makeRunSummary({ filename: "run-a.json", run_id: "run-a" }),
            makeRunSummary({ filename: "run-b.json", run_id: "run-b" }),
          ]}
          query=""
        />
      </QueryClientProvider>,
    );

    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(status).toHaveTextContent("");

    fireEvent.click(
      screen.getByRole("button", { name: /code_review.*run-a.*for candidate A/i }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: /code_review.*run-b.*for candidate B/i }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Compare runs" }));

    await waitFor(() => {
      expect(status).toHaveTextContent("Scoring both runs under one rubric…");
    });

    resolveCompare({
      rubric_id: "default",
      winner: "run-a",
      candidate_a: {
        run_id: "run-a",
        filename: "run-a.json",
        workflow_name: "code_review",
        status: "success",
        weighted_score: 9.0,
        grade: "A",
        passed: true,
        criteria: [],
      },
      candidate_b: {
        run_id: "run-b",
        filename: "run-b.json",
        workflow_name: "code_review",
        status: "success",
        weighted_score: 7.5,
        grade: "C",
        passed: true,
        criteria: [],
      },
      criterion_deltas: [],
      weighted_score_delta: 1.5,
    });
  });
});

describe("PackBuilder provider warning live alert", () => {
  const models: TierModelInfo[] = [
    { id: "openai:gpt-4o", provider: "openai", capabilities: ["tools"], capability_overridden: false },
    { id: "anthropic:haiku", provider: "anthropic", capabilities: ["tools"], capability_overridden: false },
  ];

  const baseDraft = draftFromPack({
    tier_chains: { "1": ["anthropic:haiku"], "2": ["openai:gpt-4o"] },
    capability_requirements: {},
    allowed_providers: [],
    judge_model: "openai:gpt-4o",
  });

  it("keeps a mounted role=alert container that announces blocked providers", () => {
    const dispatch = vi.fn();
    const { rerender } = render(
      <PackBuilder
        draft={baseDraft}
        models={models}
        tiers={["1", "2"]}
        knownCapabilities={["tools"]}
        dispatch={dispatch}
      />,
    );

    const alert = screen.getByRole("alert");
    expect(alert).toHaveAttribute("aria-live", "assertive");
    expect(alert).toHaveTextContent("");

    rerender(
      <PackBuilder
        draft={{ ...baseDraft, allowedProviders: ["openai"] }}
        models={models}
        tiers={["1", "2"]}
        knownCapabilities={["tools"]}
        dispatch={dispatch}
      />,
    );

    expect(alert).toHaveTextContent(
      /Validation will fail: anthropic:haiku uses a provider outside the allowed set\./,
    );
  });
});

describe("Filter toolbar atomic live-status counts", () => {
  it("renders ProbeFilterToolbar count inside role=status with aria-atomic=true", () => {
    render(
      <ProbeFilterToolbar
        search=""
        onSearchChange={vi.fn()}
        hasPriceLabels
        priceFilterActive={false}
        onToggleFreeOnly={vi.fn()}
        filteredCount={4}
        totalCount={10}
      />,
    );

    const count = screen.getByTestId("catalog-search-count");
    expect(count).toHaveAttribute("role", "status");
    expect(count).toHaveAttribute("aria-live", "polite");
    expect(count).toHaveAttribute("aria-atomic", "true");
    expect(count).toHaveTextContent("4 / 10 models");
  });

  it("keeps RunsFilterBar match count mounted with role=status and aria-atomic=true", () => {
    const props = {
      runs: [makeRunSummary()],
      counts: { all: 1, success: 1, failed: 0, running: 0 },
      filter: "all" as const,
      onFilterChange: vi.fn(),
      workflowFilter: "all",
      onWorkflowFilterChange: vi.fn(),
      workflowNames: ["code_review"],
      liveTail: false,
      onLiveTailChange: vi.fn(),
      apiDown: false,
      apiReason: null,
      query: "",
      onQueryChange: vi.fn(),
      filteredCount: 1,
      inputRef: createRef<HTMLInputElement>(),
    };

    const { rerender } = render(
      <MemoryRouter>
        <RunsFilterBar {...props} />
      </MemoryRouter>,
    );

    const status = screen.getByRole("status");
    expect(status).toHaveAttribute("aria-live", "polite");
    expect(status).toHaveAttribute("aria-atomic", "true");
    expect(status).toHaveTextContent("");

    rerender(
      <MemoryRouter>
        <RunsFilterBar {...props} query="code" filteredCount={1} />
      </MemoryRouter>,
    );

    expect(within(status).getByText("1 match")).toBeInTheDocument();
  });
});
