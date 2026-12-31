import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import DashboardPage from "../pages/DashboardPage";

const mockUseRunsSummary = vi.fn();
const mockUseRuns = vi.fn();
const mockUseWorkflows = vi.fn();
const mockHealthCheck = vi.fn();
const mockListAgents = vi.fn();

vi.mock("../hooks/useRuns", () => ({
  useRunsSummary: () => mockUseRunsSummary(),
  useRuns: () => mockUseRuns(),
}));

vi.mock("../hooks/useWorkflows", () => ({
  useWorkflows: () => mockUseWorkflows(),
}));

vi.mock("../api/client", () => ({
  healthCheck: () => mockHealthCheck(),
  listAgents: () => mockListAgents(),
}));

function renderDashboard() {
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
    },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/"]}>
        <Routes>
          <Route path="/" element={<DashboardPage />} />
          <Route path="/workflows" element={<div>workflows page stub</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("DashboardPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
    mockHealthCheck.mockResolvedValue({
      status: "ok",
      version: "0.1.0",
      no_llm_mode: false,
    });
    mockListAgents.mockResolvedValue({ agents: [] });
  });

  it("renders available workflows and recent runs", () => {
    mockUseRunsSummary.mockReturnValue({
      data: { total_runs: 2, success: 2, failed: 0 },
      isLoading: false,
    });
    mockUseRuns.mockReturnValue({
      data: [
        {
          filename: "run1.json",
          run_id: "run-001",
          workflow_name: "triage",
          status: "success",
          start_time: null,
          step_count: 1,
          failed_step_count: 0,
          total_duration_ms: 1000,
          evaluation_score: null,
        },
        {
          filename: "run2.json",
          run_id: "run-002",
          workflow_name: "review",
          status: "success",
          start_time: null,
          step_count: 1,
          failed_step_count: 0,
          total_duration_ms: 2000,
          evaluation_score: null,
        },
      ],
      isLoading: false,
    });
    mockUseWorkflows.mockReturnValue({ data: ["triage", "review"] });

    renderDashboard();

    // Workflow quick links render in the workflows section. Recent-run rows
    // are also links and may share the workflow name in their accessible
    // name, so disambiguate the quick links by their /workflows/<name> href.
    expect(
      document.querySelector('a[href="/workflows/triage"]')
    ).toBeInTheDocument();
    expect(
      document.querySelector('a[href="/workflows/review"]')
    ).toBeInTheDocument();
    // Dashboard heading
    expect(screen.getByText("Dashboard")).toBeInTheDocument();
    // Overview stat cards
    expect(screen.getByText(/total runs/i)).toBeInTheDocument();
    expect(screen.getByText(/success rate/i)).toBeInTheDocument();
    expect(screen.getByText(/tokens \(30d\)/i)).toBeInTheDocument();
  });

  it("shows recent-run status with the shared marker and a ruled scoreline", () => {
    mockUseRunsSummary.mockReturnValue({
      data: { total_runs: 2, success: 1, failed: 1, tokens_30d: 10 },
      isLoading: false,
    });
    mockUseRuns.mockReturnValue({
      data: [
        {
          filename: "ok.json",
          run_id: "ok-1",
          workflow_name: "triage",
          status: "success",
          step_count: 3,
          failed_step_count: 0,
        },
        {
          filename: "bad.json",
          run_id: "bad-1",
          workflow_name: "review",
          status: "failed",
          step_count: 4,
          failed_step_count: 2,
        },
      ],
      isLoading: false,
    });
    mockUseWorkflows.mockReturnValue({ data: ["triage"], isLoading: false });

    renderDashboard();

    // One status vocabulary: icon + sentence-case word, no ASCII brackets,
    // and the description no longer repeats the status word.
    expect(screen.getByText("Success")).toBeInTheDocument();
    expect(screen.getByText("Failed")).toBeInTheDocument();
    expect(screen.queryByText(/\[ ?(ok|fail) ?\]/)).not.toBeInTheDocument();
    expect(screen.getByText("3 steps")).toBeInTheDocument();
    expect(screen.getByText("4 steps · 2 failed")).toBeInTheDocument();

    // Evidence scoreline: hairline-ruled columns, not boxed KPI cards with an
    // accent rail.
    const scoreline = screen.getByRole("region", { name: "run summary" });
    expect(scoreline.className).toContain("border-y");
    expect(scoreline.querySelector(".rounded-lg")).toBeNull();
    expect(scoreline.querySelector(".bg-el-accent")).toBeNull();
    // Section headings are real headings, not mono overlines.
    expect(screen.getByRole("heading", { name: "Recent runs" })).toBeInTheDocument();
  });

  it("renders the models panel from the agents endpoint", async () => {
    mockUseRunsSummary.mockReturnValue({
      data: { total_runs: 1, success: 1, failed: 0 },
      isLoading: false,
    });
    mockUseRuns.mockReturnValue({
      data: [
        {
          filename: "run1.json",
          run_id: "run-001",
          workflow_name: "triage",
          status: "success",
          start_time: null,
          step_count: 1,
          failed_step_count: 0,
          total_duration_ms: 1000,
          evaluation_score: 0.92,
          evaluation_grade: "A",
        },
      ],
      isLoading: false,
    });
    mockUseWorkflows.mockReturnValue({ data: ["triage"], isLoading: false });
    mockListAgents.mockResolvedValue({
      agents: [
        { name: "anthropic:claude-sonnet", description: "", tier: "4" },
        { name: "Planner Agent", description: "", tier: "2" },
      ],
    });

    renderDashboard();

    // Models panel header + a wired-in model name and tier badge
    expect(screen.getByText("Models")).toBeInTheDocument();
    expect(
      await screen.findByText("anthropic:claude-sonnet")
    ).toBeInTheDocument();
    expect(screen.getByText("T4")).toBeInTheDocument();
    // Provider parsed from the "provider:model" name form
    expect(screen.getByText("anthropic")).toBeInTheDocument();
    // Grade letter renders for the recent run
    expect(screen.getByText("A")).toBeInTheDocument();
  });

  it("derives a recent-run grade letter from the score when the server letter is absent", async () => {
    mockUseRunsSummary.mockReturnValue({
      data: { total_runs: 1, success: 1, failed: 0 },
      isLoading: false,
    });
    mockUseRuns.mockReturnValue({
      data: [
        {
          filename: "run1.json",
          run_id: "run-001",
          workflow_name: "triage",
          status: "success",
          start_time: null,
          step_count: 1,
          failed_step_count: 0,
          total_duration_ms: 1000,
          // 0..1 fraction, no server letter — matches the Runs pages, which
          // derive a letter rather than rendering an em-dash.
          evaluation_score: 0.83,
          evaluation_grade: null,
        },
      ],
      isLoading: false,
    });
    mockUseWorkflows.mockReturnValue({ data: ["triage"], isLoading: false });

    renderDashboard();

    expect(await screen.findByText("B")).toBeInTheDocument();
  });

  it("falls through a blank server grade to the score-derived letter", async () => {
    mockUseRunsSummary.mockReturnValue({
      data: { total_runs: 1, success: 1, failed: 0 },
      isLoading: false,
    });
    mockUseRuns.mockReturnValue({
      data: [
        {
          filename: "run1.json",
          run_id: "run-001",
          workflow_name: "triage",
          status: "success",
          start_time: null,
          step_count: 1,
          failed_step_count: 0,
          total_duration_ms: 1000,
          // Empty-string letter must not leave a blank cell; score wins.
          evaluation_score: 95,
          evaluation_grade: "",
        },
      ],
      isLoading: false,
    });
    mockUseWorkflows.mockReturnValue({ data: ["triage"], isLoading: false });

    renderDashboard();

    expect(await screen.findByText("A")).toBeInTheDocument();
  });

  it("shows a real header status line instead of the fake workspace copy", () => {
    mockUseRunsSummary.mockReturnValue({
      data: { total_runs: 3, success: 2, failed: 0 },
      isLoading: false,
    });
    mockUseRuns.mockReturnValue({
      data: [
        {
          filename: "run1.json",
          run_id: "run-001",
          workflow_name: "triage",
          status: "running",
          start_time: null,
          step_count: 1,
          failed_step_count: 0,
          total_duration_ms: null,
          evaluation_score: null,
        },
        {
          filename: "run2.json",
          run_id: "run-002",
          workflow_name: "review",
          status: "success",
          start_time: null,
          step_count: 1,
          failed_step_count: 0,
          total_duration_ms: 2000,
          evaluation_score: null,
        },
      ],
      isLoading: false,
    });
    mockUseWorkflows.mockReturnValue({ data: ["triage", "review"] });

    renderDashboard();

    // No invented workspace/sync copy anywhere on the page.
    expect(screen.queryByText(/acme/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/synced just now/i)).not.toBeInTheDocument();
    // Honest line: workflow count · live-run count · last refresh time (the
    // mocked query exposes no dataUpdatedAt, so the time renders as a dash).
    expect(screen.getByText(/workflows ·/)).toHaveTextContent(
      "2 workflows · 1 running · updated —"
    );
  });

  it("navigates to the workflows page on the n hotkey", () => {
    mockUseRunsSummary.mockReturnValue({
      data: { total_runs: 0, success: 0, failed: 0 },
      isLoading: false,
    });
    mockUseRuns.mockReturnValue({ data: [], isLoading: false });
    mockUseWorkflows.mockReturnValue({ data: ["triage"], isLoading: false });

    renderDashboard();

    expect(screen.getByText("Dashboard")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "n" });
    expect(screen.getByText("workflows page stub")).toBeInTheDocument();
  });

  it("keeps the n hotkey inert while the filter input has focus", () => {
    mockUseRunsSummary.mockReturnValue({
      data: { total_runs: 0, success: 0, failed: 0 },
      isLoading: false,
    });
    mockUseRuns.mockReturnValue({ data: [], isLoading: false });
    mockUseWorkflows.mockReturnValue({ data: ["triage"], isLoading: false });

    renderDashboard();

    const filterInput = screen.getByLabelText("Filter runs");
    filterInput.focus();
    fireEvent.keyDown(filterInput, { key: "n" });

    expect(screen.getByText("Dashboard")).toBeInTheDocument();
    expect(screen.queryByText("workflows page stub")).not.toBeInTheDocument();
  });

  it("renders the empty state when there are no runs", () => {
    mockUseRunsSummary.mockReturnValue({
      data: { total_runs: 0, success: 0, failed: 0 },
      isLoading: false,
    });
    mockUseRuns.mockReturnValue({ data: [], isLoading: false });
    mockUseWorkflows.mockReturnValue({ data: ["triage"] });

    renderDashboard();

    expect(screen.getByText(/get started with agentic/i)).toBeInTheDocument();
    expect(
      screen.getByText(/no runs yet · select a workflow to start/i)
    ).toBeInTheDocument();
  });

  it("shows a header quick-start link after the card has been dismissed", () => {
    localStorage.setItem("agentic-getting-started-dismissed", "true");
    mockUseRunsSummary.mockReturnValue({
      data: { total_runs: 0, success: 0, failed: 0 },
      isLoading: false,
    });
    mockUseRuns.mockReturnValue({ data: [], isLoading: false });
    mockUseWorkflows.mockReturnValue({ data: ["triage"], isLoading: false });

    renderDashboard();

    expect(screen.getByText(/quick start/i)).toBeInTheDocument();
    expect(
      screen.queryByText(/get started with agentic/i)
    ).not.toBeInTheDocument();
  });

  it("does not duplicate backend status inside the dashboard body", async () => {
    mockHealthCheck.mockResolvedValue({
      status: "ok",
      version: "0.1.0",
      no_llm_mode: true,
    });
    mockUseRunsSummary.mockReturnValue({
      data: { total_runs: 0, success: 0, failed: 0 },
      isLoading: false,
    });
    mockUseRuns.mockReturnValue({ data: [], isLoading: false });
    mockUseWorkflows.mockReturnValue({ data: ["triage"], isLoading: false });

    renderDashboard();

    await waitFor(() => {
      expect(mockHealthCheck).toHaveBeenCalled();
    });
    expect(screen.queryByTestId("console-status")).not.toBeInTheDocument();
    expect(screen.queryByText(/api connected/i)).not.toBeInTheDocument();
  });

  it("filters across all loaded runs past index 7 and caps visible matches at 7", () => {
    const manyRuns = Array.from({ length: 12 }, (_, idx) => ({
      filename: `run-file-${idx}.json`,
      run_id: `id-${idx}`,
      workflow_name: idx === 10 ? "needle_workflow" : "common_flow",
      status: "success",
      start_time: null,
      step_count: 1,
      failed_step_count: 0,
      total_duration_ms: 1000,
      evaluation_score: null,
    }));
    mockUseRunsSummary.mockReturnValue({
      data: { total_runs: 12, success: 12, failed: 0 },
      isLoading: false,
    });
    mockUseRuns.mockReturnValue({ data: manyRuns, isLoading: false });
    mockUseWorkflows.mockReturnValue({ data: ["common_flow", "needle_workflow"] });

    renderDashboard();

    const filterInput = screen.getByLabelText("Filter runs");

    // Match ranked at index 10 by workflow_name
    fireEvent.change(filterInput, { target: { value: "needle_workflow" } });
    expect(
      document.querySelector('a[href="/runs/run-file-10.json"]')
    ).toBeInTheDocument();

    // Match ranked at index 9 by run_id
    fireEvent.change(filterInput, { target: { value: "id-9" } });
    expect(
      document.querySelector('a[href="/runs/run-file-9.json"]')
    ).toBeInTheDocument();

    // Match ranked at index 11 by filename
    fireEvent.change(filterInput, { target: { value: "run-file-11.json" } });
    expect(
      document.querySelector('a[href="/runs/run-file-11.json"]')
    ).toBeInTheDocument();

    // More than 7 matches are capped at 7 visible rows
    fireEvent.change(filterInput, { target: { value: "common_flow" } });
    expect(document.querySelectorAll('a[href^="/runs/"]')).toHaveLength(7);
  });

  it("shows empty states for recent runs and workflows", () => {
    mockUseRunsSummary.mockReturnValue({
      data: { total_runs: 0, success: 0, failed: 0 },
      isLoading: false,
    });
    mockUseRuns.mockReturnValue({ data: [], isLoading: false });
    mockUseWorkflows.mockReturnValue({ data: [], isLoading: false });

    renderDashboard();

    expect(
      screen.getByText(/no runs yet · select a workflow to start/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/no workflows yet/i)).toBeInTheDocument();
  });

  describe("one notice above the data", () => {
    const staleRun = {
      filename: "run1.json",
      run_id: "run-001",
      workflow_name: "triage",
      status: "success",
      start_time: null,
      step_count: 1,
      failed_step_count: 0,
      total_duration_ms: 1000,
      evaluation_score: null,
    };

    it("shows one compact error with a remedy for a partial failure, and no getting-started card", () => {
      mockUseRunsSummary.mockReturnValue({
        data: undefined,
        isLoading: false,
        error: new Error('API 500: {"detail":"summary index corrupt"}'),
        refetch: vi.fn(),
      });
      mockUseRuns.mockReturnValue({ data: [], isLoading: false, refetch: vi.fn() });
      mockUseWorkflows.mockReturnValue({ data: ["triage"], refetch: vi.fn() });

      renderDashboard();

      const alerts = screen.getAllByRole("alert");
      expect(alerts).toHaveLength(1);
      expect(alerts[0]).toHaveTextContent(/couldn't be loaded/i);
      expect(alerts[0]).toHaveTextContent("summary index corrupt");
      expect(alerts[0]).toHaveTextContent(/check the api server log/i);
      expect(alerts[0]).not.toHaveTextContent("API 500:");
      // Never alongside an error.
      expect(screen.queryByTestId("getting-started-card")).not.toBeInTheDocument();
      expect(screen.queryByText(/quick start/i)).not.toBeInTheDocument();
    });

    it("retries every dashboard query from the single error strip", () => {
      const refetchRuns = vi.fn();
      const refetchSummary = vi.fn();
      const refetchWorkflows = vi.fn();
      mockUseRunsSummary.mockReturnValue({
        data: undefined,
        isLoading: false,
        error: new Error("API 500: "),
        refetch: refetchSummary,
      });
      mockUseRuns.mockReturnValue({ data: [], isLoading: false, refetch: refetchRuns });
      mockUseWorkflows.mockReturnValue({ data: [], refetch: refetchWorkflows });

      renderDashboard();

      fireEvent.click(screen.getByRole("button", { name: "Retry" }));
      expect(refetchRuns).toHaveBeenCalledTimes(1);
      expect(refetchSummary).toHaveBeenCalledTimes(1);
      expect(refetchWorkflows).toHaveBeenCalledTimes(1);
    });

    it("adds no page banner while the API is down and keeps stale data visible", async () => {
      mockHealthCheck.mockRejectedValue(new TypeError("Failed to fetch"));
      mockUseRunsSummary.mockReturnValue({
        data: { total_runs: 1, success: 1, failed: 0 },
        isLoading: false,
        error: new Error("API 502: "),
      });
      mockUseRuns.mockReturnValue({ data: [staleRun], isLoading: false });
      mockUseWorkflows.mockReturnValue({ data: ["triage"] });

      renderDashboard();

      await waitFor(() =>
        expect(screen.getByRole("button", { name: "New run" })).toBeDisabled()
      );
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      expect(screen.queryByRole("status")).not.toBeInTheDocument();
      expect(screen.queryByTestId("getting-started-card")).not.toBeInTheDocument();
      // Stale data stays on screen.
      expect(
        document.querySelector('a[href="/runs/run1.json"]')
      ).toBeInTheDocument();
    });

    it("hides the getting-started card when the API is down, even with no runs", async () => {
      mockHealthCheck.mockRejectedValue(new Error("offline"));
      mockUseRunsSummary.mockReturnValue({
        data: { total_runs: 0, success: 0, failed: 0 },
        isLoading: false,
      });
      mockUseRuns.mockReturnValue({ data: [], isLoading: false });
      mockUseWorkflows.mockReturnValue({ data: ["triage"] });

      renderDashboard();

      await waitFor(() =>
        expect(
          screen.queryByTestId("getting-started-card")
        ).not.toBeInTheDocument()
      );
    });

    it("shows only a quiet note when a query error says the API is unreachable", () => {
      mockUseRunsSummary.mockReturnValue({
        data: { total_runs: 1, success: 1, failed: 0 },
        isLoading: false,
      });
      mockUseRuns.mockReturnValue({
        data: undefined,
        isLoading: false,
        error: new TypeError("Failed to fetch"),
        refetch: vi.fn(),
      });
      mockUseWorkflows.mockReturnValue({ data: ["triage"] });

      renderDashboard();

      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
      expect(screen.getByRole("status")).toHaveTextContent(
        /api server is unreachable/i
      );
      // Failed runs list is not presented as an empty workspace.
      expect(screen.queryByText(/no runs yet/i)).not.toBeInTheDocument();
      expect(screen.getByText("recent runs unavailable")).toBeInTheDocument();
    });
  });

  describe("KPIs without data", () => {
    it("renders em dashes with a no-data label, not 0 / 0.0%", () => {
      mockUseRunsSummary.mockReturnValue({
        data: undefined,
        isLoading: false,
        error: new Error("API 500: "),
        refetch: vi.fn(),
      });
      mockUseRuns.mockReturnValue({ data: undefined, isLoading: false });
      mockUseWorkflows.mockReturnValue({ data: undefined });

      renderDashboard();

      // Scoreline cells are links to the metric's source page (§11.1).
      const total = screen.getByRole("link", { name: /total runs/i });
      const rate = screen.getByRole("link", { name: /success rate/i });
      const tokens = screen.getByRole("link", { name: /tokens \(30d\)/i });
      for (const card of [total, rate, tokens]) {
        expect(card).toHaveAccessibleName(/no data/);
        expect(card).toHaveTextContent("—");
        expect(card).not.toHaveTextContent(/\b0\b/);
      }
      expect(rate).not.toHaveTextContent("%");
      expect(screen.queryByText(/0\.0/)).not.toBeInTheDocument();
    });

    it("keeps a real zero total but shows no rate over zero runs", () => {
      mockUseRunsSummary.mockReturnValue({
        data: { total_runs: 0, success: 0, failed: 0, tokens_30d: 0 },
        isLoading: false,
      });
      mockUseRuns.mockReturnValue({ data: [], isLoading: false });
      mockUseWorkflows.mockReturnValue({ data: ["triage"] });

      renderDashboard();

      expect(
        screen.getByRole("link", { name: /total runs/i })
      ).toHaveTextContent("0");
      expect(
        screen.getByRole("link", { name: /tokens \(30d\)/i })
      ).toHaveTextContent("0");
      const rate = screen.getByRole("link", { name: /success rate/i });
      expect(rate).toHaveAccessibleName(/no data/);
      expect(rate).not.toHaveTextContent("0.0");
    });

    it("computes a real success rate from real data", () => {
      mockUseRunsSummary.mockReturnValue({
        data: { total_runs: 4, success: 3, failed: 1 },
        isLoading: false,
      });
      mockUseRuns.mockReturnValue({ data: [], isLoading: false });
      mockUseWorkflows.mockReturnValue({ data: ["triage"] });

      renderDashboard();

      expect(
        screen.getByRole("link", { name: /success rate/i })
      ).toHaveTextContent("75.0%");
    });
  });

  describe("New run action", () => {
    it("has a visible label and accessible name at every width", () => {
      mockUseRunsSummary.mockReturnValue({
        data: { total_runs: 1, success: 1, failed: 0 },
        isLoading: false,
      });
      mockUseRuns.mockReturnValue({ data: [], isLoading: false });
      mockUseWorkflows.mockReturnValue({ data: ["triage"] });

      renderDashboard();

      const button = screen.getByRole("button", { name: "New run" });
      expect(button).toBeEnabled();
      // The label text itself is not sr-only (it was icon-only on mobile).
      expect(screen.getByText("New run")).not.toHaveClass("sr-only");
      expect(button).toHaveAttribute("aria-keyshortcuts", "n");
      fireEvent.click(button);
      expect(screen.getByText("workflows page stub")).toBeInTheDocument();
    });

    it("is disabled with a visible reason while the API is down, and n is inert", async () => {
      mockHealthCheck.mockRejectedValue(new TypeError("Failed to fetch"));
      mockUseRunsSummary.mockReturnValue({
        data: { total_runs: 1, success: 1, failed: 0 },
        isLoading: false,
      });
      mockUseRuns.mockReturnValue({ data: [], isLoading: false });
      mockUseWorkflows.mockReturnValue({ data: ["triage"] });

      renderDashboard();

      const button = screen.getByRole("button", { name: "New run" });
      await waitFor(() => expect(button).toBeDisabled());
      expect(button).toHaveAccessibleDescription(
        /new runs are unavailable.*api server is unreachable/i
      );
      const reason = document.getElementById(
        button.getAttribute("aria-describedby")!
      );
      expect(reason).toBeVisible();

      fireEvent.keyDown(window, { key: "n" });
      expect(screen.queryByText("workflows page stub")).not.toBeInTheDocument();
    });
  });

  describe("Models recovery and Workflows overflow", () => {
    it("surfaces a failed /api/agents response in both the top banner and an inline Models Retry button", async () => {
      mockUseRunsSummary.mockReturnValue({
        data: { total_runs: 2, success: 2, failed: 0 },
        isLoading: false,
        refetch: vi.fn(),
      });
      mockUseRuns.mockReturnValue({
        data: [],
        isLoading: false,
        refetch: vi.fn(),
      });
      mockUseWorkflows.mockReturnValue({
        data: ["triage"],
        isLoading: false,
        refetch: vi.fn(),
      });
      mockListAgents
        .mockRejectedValueOnce(new Error('API 500: {"detail":"router registry offline"}'))
        .mockResolvedValueOnce({
          agents: [{ name: "anthropic:claude-sonnet", description: "", tier: "4" }],
        });

      renderDashboard();

      // Top InlineError reflects the agents failure.
      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent(/couldn't be loaded/i);
      expect(alert).toHaveTextContent("router registry offline");

      // Scoped Models section shows an inline Retry button that refetches agentsQuery.
      const modelsSection = screen
        .getByRole("heading", { name: "Models" })
        .closest("section")!;
      expect(
        within(modelsSection).getByText("Couldn't load models."),
      ).toBeInTheDocument();
      const inlineRetry = within(modelsSection).getByRole("button", {
        name: /retry/i,
      });

      fireEvent.click(inlineRetry);
      expect(
        await within(modelsSection).findByText("anthropic:claude-sonnet"),
      ).toBeInTheDocument();
      expect(mockListAgents).toHaveBeenCalledTimes(2);
    });

    it("shows View all workflows header link and +N more workflows overflow link when >9 workflows exist", () => {
      const thirteenWorkflows = Array.from(
        { length: 13 },
        (_, i) => `workflow_${i + 1}`,
      );
      mockUseRunsSummary.mockReturnValue({
        data: { total_runs: 1, success: 1, failed: 0 },
        isLoading: false,
      });
      mockUseRuns.mockReturnValue({ data: [], isLoading: false });
      mockUseWorkflows.mockReturnValue({
        data: thirteenWorkflows,
        isLoading: false,
      });

      renderDashboard();

      const workflowsSection = screen
        .getByRole("heading", { name: "Workflows" })
        .closest("section")!;
      const headerLink = within(workflowsSection).getByRole("link", {
        name: /view all workflows/i,
      });
      expect(headerLink).toHaveAttribute("href", "/workflows");

      // Quick list remains capped at 9 workflows.
      expect(
        workflowsSection.querySelectorAll('a[href^="/workflows/"]'),
      ).toHaveLength(9);

      const overflowLink = within(workflowsSection).getByRole("link", {
        name: /\+4 more workflows/i,
      });
      expect(overflowLink).toHaveAttribute("href", "/workflows");

      fireEvent.click(overflowLink);
      expect(screen.getByText("workflows page stub")).toBeInTheDocument();
    });

    it("omits the overflow footer link when 9 or fewer workflows exist while keeping View all workflows", () => {
      const nineWorkflows = Array.from(
        { length: 9 },
        (_, i) => `workflow_${i + 1}`,
      );
      mockUseRunsSummary.mockReturnValue({
        data: { total_runs: 1, success: 1, failed: 0 },
        isLoading: false,
      });
      mockUseRuns.mockReturnValue({ data: [], isLoading: false });
      mockUseWorkflows.mockReturnValue({
        data: nineWorkflows,
        isLoading: false,
      });

      renderDashboard();

      const workflowsSection = screen
        .getByRole("heading", { name: "Workflows" })
        .closest("section")!;
      expect(
        within(workflowsSection).getByRole("link", {
          name: /view all workflows/i,
        }),
      ).toHaveAttribute("href", "/workflows");
      expect(
        within(workflowsSection).queryByRole("link", { name: /more workflow/i }),
      ).not.toBeInTheDocument();
    });
  });
});
