import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import EvaluationsPage from "../pages/EvaluationsPage";

const mockUseRuns = vi.fn();
const mockUseRunDetail = vi.fn();
const mockUseRunEvaluationDetail = vi.fn();
const mockEvaluateRun = vi.fn();
const mockCompareRuns = vi.fn();
const mockListEvaluationRubrics = vi.fn();

vi.mock("../hooks/useRuns", () => ({
  useRuns: (...args: unknown[]) => mockUseRuns(...args),
  useRunDetail: (...args: unknown[]) => mockUseRunDetail(...args),
  useRunEvaluationDetail: (...args: unknown[]) => mockUseRunEvaluationDetail(...args),
}));

vi.mock("../api/client", () => ({
  evaluateRun: (filename: string) => mockEvaluateRun(filename),
  compareRuns: (request: unknown) => mockCompareRuns(request),
  listEvaluationRubrics: () => mockListEvaluationRubrics(),
}));

const availability = vi.hoisted(() => ({
  current: { apiDown: false, checking: false, reason: undefined as string | undefined },
}));

vi.mock("../hooks/useApiAvailability", () => ({
  useApiAvailability: () => availability.current,
}));

function SearchProbe() {
  const location = useLocation();
  return <div data-testid="search-probe">{location.search}</div>;
}

function renderPage(initialEntry = "/evaluations"): ReturnType<typeof render> {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const wrap = (ui: ReactNode) => (
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <SearchProbe />
        {ui}
      </MemoryRouter>
    </QueryClientProvider>
  );
  const view = render(wrap(<EvaluationsPage />));
  return {
    ...view,
    rerender: (ui: ReactNode) => view.rerender(wrap(ui)),
  };
}

const SCORED_RUN = {
  filename: "run-1.json",
  run_id: "run-1",
  workflow_name: "review_flow",
  status: "success",
  evaluation_score: 91.4,
  evaluation_grade: "A",
  step_count: 7,
  start_time: "2026-04-11T12:00:00Z",
};

const UNSCORED_RUN = {
  filename: "run-2.json",
  run_id: "run-2",
  workflow_name: "draft_flow",
  status: "success",
  evaluation_score: null,
  evaluation_grade: null,
  step_count: 3,
  start_time: null,
};

describe("EvaluationsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    availability.current = { apiDown: false, checking: false, reason: undefined };
    mockUseRunDetail.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: false,
      error: null,
    });
    mockUseRunEvaluationDetail.mockReturnValue({
      isLoading: false,
      isError: false,
      data: { evaluation: null },
    });
    mockListEvaluationRubrics.mockResolvedValue({
      rubrics: [
        {
          id: "code_review_v1",
          workflow: "code_review",
          label: "code_review_v1 (code_review)",
        },
      ],
    });
  });

  it("renders loading and empty evaluation states", () => {
    mockUseRuns.mockReturnValueOnce({ data: undefined, isLoading: true });
    const { rerender } = renderPage();
    expect(screen.getByText("Loading evaluations...")).toBeInTheDocument();

    mockUseRuns.mockReturnValueOnce({ data: [], isLoading: false });
    rerender(<EvaluationsPage />);
    // Empty state now uses the shared <EmptyState> component ("$ no … yet").
    expect(screen.getByText("no evaluated runs yet")).toBeInTheDocument();
  });

  it("surfaces a fetch error with a retry affordance", () => {
    const refetch = vi.fn();
    mockUseRuns.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new Error("eval store down"),
      refetch,
    });

    renderPage();

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(/failed to load evaluations: eval store down/i);
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("keeps quiet (no second alert) when the API is unreachable", () => {
    mockUseRuns.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new Error("API 502: "),
      refetch: vi.fn(),
    });

    renderPage();

    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(
      screen.getByText(/evaluations can't load while the API is unreachable/i)
    ).toBeInTheDocument();
    // The run count is unknown, not zero.
    expect(screen.getAllByText("no data").length).toBeGreaterThan(0);
  });

  it("keeps showing stale evaluations when a refetch fails", () => {
    mockUseRuns.mockReturnValue({
      data: [SCORED_RUN],
      isLoading: false,
      isError: true,
      error: new TypeError("Failed to fetch"),
      refetch: vi.fn(),
    });

    renderPage();

    expect(screen.getByRole("link", { name: /^Open run / })).toBeInTheDocument();
    expect(screen.getByText(/showing the last loaded evaluations/i)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("disables evaluate with a visible reason while the API is down", () => {
    availability.current = {
      apiDown: true,
      checking: false,
      reason: "The API server is unreachable. Start it with `just dev`, then retry.",
    };
    mockUseRuns.mockReturnValue({ isLoading: false, data: [UNSCORED_RUN] });

    renderPage();

    // Open the elevated Evaluate run drawer from the page header.
    fireEvent.click(screen.getByRole("button", { name: "Evaluate run" }));
    const drawer = screen.getByRole("region", { name: "evaluation actions" });

    fireEvent.click(within(drawer).getByRole("button", { name: /draft_flow/i }));
    const evaluateButton = within(drawer).getByRole("button", {
      name: "Evaluate run",
    });
    expect(evaluateButton).toBeDisabled();
    expect(evaluateButton).toHaveAccessibleDescription(/API server is unreachable/);
    fireEvent.click(evaluateButton);
    expect(mockEvaluateRun).not.toHaveBeenCalled();
  });

  it("renders evaluated runs in a table", () => {
    mockUseRuns.mockReturnValue({
      isLoading: false,
      data: [SCORED_RUN, { ...UNSCORED_RUN, status: "failed" }],
    });

    renderPage();

    // The evaluated workflow surfaces in both the run-picker banner and the
    // eval-runs table, so assert on presence (≥1) rather than uniqueness.
    expect(screen.getAllByText("review_flow").length).toBeGreaterThan(0);
    // 91.4 renders in the SCORE column and, since this is the only scored run,
    // also as the scorecard mean sub-label (now in matching 0..100 units), so
    // assert on presence rather than uniqueness.
    expect(screen.getAllByText("91.4").length).toBeGreaterThan(0);
    // Grade "A" renders in the table cell and also in the scorecard tier scale.
    expect(screen.getAllByText("A").length).toBeGreaterThan(0);
    // Exact name "view" targets the table's aria-labelled detail link.
    expect(screen.getByRole("link", { name: /^Open run / })).toHaveAttribute(
      "href",
      "/runs/run-1.json"
    );
  });

  it("evaluates a selected previous run and shows the score", async () => {
    mockUseRuns.mockReturnValue({
      isLoading: false,
      data: [SCORED_RUN, UNSCORED_RUN],
    });
    mockEvaluateRun.mockResolvedValue({
      filename: "run-2.json",
      run_id: "run-2",
      workflow_name: "draft_flow",
      status: "success",
      evaluation_requested: true,
      evaluation: { weighted_score: 84.5, grade: "B" },
    });

    renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Evaluate run" }));
    const drawer = screen.getByRole("region", { name: "evaluation actions" });

    // Unscored runs are offered in the picker too — rescoring works from the
    // captured log regardless of whether a score already exists.
    const evaluateButton = within(drawer).getByRole("button", {
      name: "Evaluate run",
    });
    expect(evaluateButton).toBeDisabled();

    fireEvent.click(within(drawer).getByRole("button", { name: /draft_flow/i }));
    expect(evaluateButton).toBeEnabled();

    fireEvent.click(evaluateButton);

    await waitFor(() =>
      expect(
        within(drawer).getByText("Scored 84.5 · B (draft_flow · run-2)")
      ).toBeInTheDocument()
    );
    expect(mockEvaluateRun).toHaveBeenCalledWith("run-2.json");
  });

  it("deselects a run on second click and handles missing detail payloads", async () => {
    mockUseRuns.mockReturnValue({ isLoading: false, data: [UNSCORED_RUN] });
    mockEvaluateRun.mockResolvedValue({
      filename: "run-2.json",
      run_id: "run-2",
      workflow_name: "draft_flow",
      status: "success",
      evaluation_requested: true,
      evaluation: null,
    });

    renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Evaluate run" }));
    const drawer = screen.getByRole("region", { name: "evaluation actions" });

    const runRow = within(drawer).getByRole("button", { name: /draft_flow/i });
    const evaluateButton = within(drawer).getByRole("button", {
      name: "Evaluate run",
    });

    // Toggle: select then deselect disables the evaluate action again.
    fireEvent.click(runRow);
    expect(runRow).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(runRow);
    expect(runRow).toHaveAttribute("aria-pressed", "false");
    expect(evaluateButton).toBeDisabled();

    // A rescore whose detail failed server-side validation still reports
    // success, pointing at a refresh instead of a score line.
    fireEvent.click(runRow);
    fireEvent.click(evaluateButton);
    await waitFor(() =>
      expect(
        within(drawer).getByText(/scored — refresh to see details/i)
      ).toBeInTheDocument()
    );
  });

  it("renders the elevated action drawer above Scorecard and Recent evaluations", () => {
    mockUseRuns.mockReturnValue({
      isLoading: false,
      data: [SCORED_RUN, UNSCORED_RUN],
    });

    renderPage();

    // Open the Compare runs drawer from the page header.
    fireEvent.click(screen.getByRole("button", { name: "Compare runs" }));

    const actions = screen.getByRole("region", { name: "evaluation actions" });
    const scorecard = screen.getByRole("region", { name: "scorecard" });
    const recent = screen.getByRole("region", { name: "recent evaluations" });

    expect(
      actions.compareDocumentPosition(scorecard) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
    expect(
      scorecard.compareDocumentPosition(recent) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
  });

  it("displays S through F in the Scorecard tier scale with plain-language copy", () => {
    mockUseRuns.mockReturnValue({
      isLoading: false,
      data: [SCORED_RUN],
    });

    renderPage();

    const scorecard = screen.getByRole("region", { name: "scorecard" });
    expect(
      within(scorecard).getByText(
        "Average score across all graded runs. Grades S, A, and B pass.",
      ),
    ).toBeInTheDocument();
    const tiers = within(scorecard).getByLabelText("Grade tiers");
    expect(Array.from(tiers.children).map((el) => el.textContent)).toEqual([
      "S",
      "A",
      "B",
      "C",
      "D",
      "F",
    ]);
  });

  it("filters and paginates Recent evaluations at 10 rows per page", () => {
    const scoredRuns = Array.from({ length: 14 }, (_, idx) => ({
      ...SCORED_RUN,
      filename: `eval-${idx}.json`,
      run_id: `eval-${idx}`,
      workflow_name: idx === 12 ? "special_audit_flow" : `workflow_${idx}`,
    }));
    mockUseRuns.mockReturnValue({ isLoading: false, data: scoredRuns });

    renderPage();

    const recent = screen.getByRole("region", { name: "recent evaluations" });
    expect(within(recent).getByText("Showing 1–10 of 14")).toBeInTheDocument();
    expect(within(recent).getByText("workflow_0")).toBeInTheDocument();
    expect(within(recent).queryByText("special_audit_flow")).not.toBeInTheDocument();

    const prevBtn = within(recent).getByRole("button", { name: "Previous" });
    const nextBtn = within(recent).getByRole("button", { name: "Next" });
    expect(prevBtn).toBeDisabled();
    expect(nextBtn).toBeEnabled();

    fireEvent.click(nextBtn);
    expect(within(recent).getByText("Showing 11–14 of 14")).toBeInTheDocument();
    expect(within(recent).getByText("special_audit_flow")).toBeInTheDocument();
    expect(nextBtn).toBeDisabled();
    expect(prevBtn).toBeEnabled();

    // Filtering resets to page 1 and narrows visible rows.
    const filterInput = within(recent).getByLabelText(
      "Filter evaluations by workflow or run ID",
    );
    fireEvent.change(filterInput, { target: { value: "special_audit" } });
    expect(within(recent).getByText("Showing 1–1 of 1")).toBeInTheDocument();
    expect(within(recent).getByText("special_audit_flow")).toBeInTheDocument();
  });

  it("filters runs past index 8 by workflow name or run ID without showing raw filenames", () => {
    const manyRuns = Array.from({ length: 12 }, (_, idx) => ({
      filename: `raw_log_file_${idx}.json`,
      run_id: `abcdef${idx}`,
      workflow_name: idx === 10 ? "deep_audit_flow" : "standard_flow",
      status: "success",
      evaluation_score: null,
      evaluation_grade: null,
      step_count: 2,
      start_time: "2026-04-11T12:00:00Z",
    }));
    mockUseRuns.mockReturnValue({ isLoading: false, data: manyRuns });

    renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Evaluate run" }));
    const drawer = screen.getByRole("region", { name: "evaluation actions" });

    const search = within(drawer).getByLabelText("Search runs by workflow or ID");
    fireEvent.change(search, { target: { value: "deep_audit" } });

    const matchButton = within(drawer).getByRole("button", {
      name: /deep_audit_flow/i,
    });
    expect(matchButton).toBeInTheDocument();
    expect(matchButton).not.toHaveTextContent("raw_log_file_10.json");
  });

  it("compares two picked runs head-to-head and preserves selections across drawer switches", async () => {
    mockUseRuns.mockReturnValue({
      isLoading: false,
      data: [SCORED_RUN, UNSCORED_RUN],
    });
    mockCompareRuns.mockResolvedValue({
      candidate_a: {
        filename: "run-1.json",
        run_id: "run-1",
        workflow_name: "review_flow",
        weighted_score: 91.4,
        overall_score: 90.0,
        grade: "A",
        passed: true,
        criteria: [],
      },
      candidate_b: {
        filename: "run-2.json",
        run_id: "run-2",
        workflow_name: "draft_flow",
        weighted_score: 62.0,
        overall_score: 60.0,
        grade: "D",
        passed: false,
        criteria: [],
      },
      criteria_deltas: [],
      weighted_score_delta: 29.4,
      winner: "a",
      rubric_id: "default",
    });

    renderPage();

    // Open Compare runs from the page header.
    fireEvent.click(screen.getByRole("button", { name: "Compare runs" }));
    const drawer = screen.getByRole("region", { name: "evaluation actions" });

    const compareButton = within(drawer).getByRole("button", {
      name: "Compare runs",
    });
    expect(compareButton).toBeDisabled();

    fireEvent.click(
      within(drawer).getByRole("button", {
        name: /review_flow.*run-1.*for candidate A/i,
      })
    );
    fireEvent.click(
      within(drawer).getByRole("button", {
        name: /draft_flow.*run-2.*for candidate B/i,
      })
    );
    expect(compareButton).toBeEnabled();

    // Switch to Evaluate run and back to Compare runs — selections must persist.
    fireEvent.click(screen.getByRole("button", { name: "Evaluate run" }));
    fireEvent.click(screen.getByRole("button", { name: "Compare runs" }));
    expect(within(drawer).getByTestId("pinned-candidate-a")).toBeInTheDocument();
    expect(within(drawer).getByTestId("pinned-candidate-b")).toBeInTheDocument();

    fireEvent.click(
      within(drawer).getByRole("button", { name: "Compare runs" }),
    );

    await waitFor(() =>
      expect(mockCompareRuns).toHaveBeenCalledWith(
        expect.objectContaining({
          run_a: "run-1.json",
          run_b: "run-2.json",
          rubric_id: null,
        })
      )
    );
    expect(await screen.findByTestId("compare-result")).toBeInTheDocument();
  });

  it("shows an error line when evaluation fails", async () => {
    mockUseRuns.mockReturnValue({ isLoading: false, data: [UNSCORED_RUN] });
    mockEvaluateRun.mockRejectedValue(new Error("judge unavailable"));

    renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Evaluate run" }));
    const drawer = screen.getByRole("region", { name: "evaluation actions" });

    fireEvent.click(within(drawer).getByRole("button", { name: /draft_flow/i }));
    fireEvent.click(within(drawer).getByRole("button", { name: "Evaluate run" }));

    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(
        /evaluation failed: judge unavailable/i
      )
    );
  });

  it("explains a server rejection with its detail and a remedy", async () => {
    mockUseRuns.mockReturnValue({ isLoading: false, data: [UNSCORED_RUN] });
    mockEvaluateRun.mockRejectedValue(
      new Error('API 404: {"detail": "run log run-2.json not found"}')
    );

    renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Evaluate run" }));
    const drawer = screen.getByRole("region", { name: "evaluation actions" });

    fireEvent.click(within(drawer).getByRole("button", { name: /draft_flow/i }));
    fireEvent.click(within(drawer).getByRole("button", { name: "Evaluate run" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/run log run-2\.json not found/);
    expect(alert).toHaveTextContent(/check the name or link/i);
    expect(alert).not.toHaveTextContent(/API 404/);
  });

  it("exposes a role=img summary and sr-only non-zero bucket breakdown for the score histogram", () => {
    mockUseRuns.mockReturnValue({
      isLoading: false,
      data: [
        SCORED_RUN, // 91.4 -> bucket 90–95 (passing)
        { ...SCORED_RUN, filename: "run-review.json", run_id: "run-review", evaluation_score: 62, evaluation_grade: "C" }, // 60–65 (review)
        { ...SCORED_RUN, filename: "run-fail.json", run_id: "run-fail", evaluation_score: 23, evaluation_grade: "F" }, // 20–25 (failing)
      ],
    });

    renderPage();

    const chart = screen.getByRole("img", {
      name: /Score distribution across 3 evaluated runs: 1 passing \(75–100\), 1 review \(50–74\), 1 failing \(0–49\)\./,
    });
    expect(chart).toBeInTheDocument();
    // Every decorative bar container inside the chart is aria-hidden.
    const barContainers = Array.from(chart.children);
    expect(barContainers).toHaveLength(20);
    for (const bar of barContainers) {
      expect(bar).toHaveAttribute("aria-hidden", "true");
    }

    const bucketList = screen.getByRole("list", { name: "Score distribution buckets" });
    expect(bucketList.className).toContain("sr-only");
    const items = Array.from(bucketList.querySelectorAll("li")).map((li) => li.textContent);
    expect(items).toEqual([
      "20–25: 1 run (failing)",
      "60–65: 1 run (review)",
      "90–95: 1 run (passing)",
    ]);
  });

  it("clears prior score banners and error alerts when picking another run in the evaluate drawer", async () => {
    mockUseRuns.mockReturnValue({
      isLoading: false,
      data: [SCORED_RUN, UNSCORED_RUN],
    });
    mockEvaluateRun
      .mockResolvedValueOnce({
        filename: "run-1.json",
        run_id: "run-1",
        workflow_name: "review_flow",
        status: "success",
        evaluation_requested: true,
        evaluation: { weighted_score: 91.4, grade: "A" },
      })
      .mockRejectedValueOnce(new Error("judge timeout"));

    renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Evaluate run" }));
    const drawer = screen.getByRole("region", { name: "evaluation actions" });

    // Score Run A and verify attributed score banner.
    fireEvent.click(within(drawer).getByRole("button", { name: /review_flow/i }));
    fireEvent.click(within(drawer).getByRole("button", { name: "Evaluate run" }));
    await waitFor(() =>
      expect(
        within(drawer).getByText("Scored 91.4 · A (review_flow · run-1)")
      ).toBeInTheDocument()
    );

    // Switching to Run B immediately clears Run A's score banner.
    fireEvent.click(within(drawer).getByRole("button", { name: /draft_flow/i }));
    expect(
      within(drawer).queryByText(/Scored 91\.4/i)
    ).not.toBeInTheDocument();

    // Failing Run B shows an error alert; switching back to Run A clears it immediately.
    fireEvent.click(within(drawer).getByRole("button", { name: "Evaluate run" }));
    await waitFor(() =>
      expect(within(drawer).getByRole("alert")).toHaveTextContent(
        /evaluation failed: judge timeout/i
      )
    );

    fireEvent.click(within(drawer).getByRole("button", { name: /review_flow/i }));
    expect(within(drawer).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("clears evaluate score banners and error alerts when closing or switching drawers", async () => {
    mockUseRuns.mockReturnValue({
      isLoading: false,
      data: [SCORED_RUN, UNSCORED_RUN],
    });
    mockEvaluateRun
      .mockResolvedValueOnce({
        filename: "run-2.json",
        run_id: "run-2",
        workflow_name: "draft_flow",
        status: "success",
        evaluation_requested: true,
        evaluation: { weighted_score: 84.5, grade: "B" },
      })
      .mockRejectedValueOnce(new Error("judge offline"));

    renderPage();

    // Score a run, close via the X button, then reopen — prior banner must be gone.
    fireEvent.click(screen.getByRole("button", { name: "Evaluate run" }));
    const drawer = screen.getByRole("region", { name: "evaluation actions" });
    fireEvent.click(within(drawer).getByRole("button", { name: /draft_flow/i }));
    fireEvent.click(within(drawer).getByRole("button", { name: "Evaluate run" }));
    await waitFor(() =>
      expect(
        within(drawer).getByText("Scored 84.5 · B (draft_flow · run-2)")
      ).toBeInTheDocument()
    );

    fireEvent.click(
      within(drawer).getByRole("button", { name: "Close evaluate run panel" })
    );
    fireEvent.click(screen.getByRole("button", { name: "Evaluate run" }));
    expect(
      within(drawer).queryByText(/Scored 84\.5/i)
    ).not.toBeInTheDocument();

    // Trigger an error, switch to Compare runs, then return to Evaluate run — error must be gone.
    fireEvent.click(within(drawer).getByRole("button", { name: "Evaluate run" }));
    await waitFor(() =>
      expect(within(drawer).getByRole("alert")).toHaveTextContent(
        /evaluation failed: judge offline/i
      )
    );

    fireEvent.click(screen.getByRole("button", { name: "Compare runs" }));
    fireEvent.click(screen.getByRole("button", { name: "Evaluate run" }));
    expect(within(drawer).queryByRole("alert")).not.toBeInTheDocument();
  });

  it("clears stale comparison results and errors when closing the compare drawer while keeping selections", async () => {
    mockUseRuns.mockReturnValue({
      isLoading: false,
      data: [SCORED_RUN, UNSCORED_RUN],
    });
    mockCompareRuns.mockResolvedValue({
      candidate_a: {
        filename: "run-1.json",
        run_id: "run-1",
        workflow_name: "review_flow",
        weighted_score: 91.4,
        overall_score: 90.0,
        grade: "A",
        passed: true,
        criteria: [],
      },
      candidate_b: {
        filename: "run-2.json",
        run_id: "run-2",
        workflow_name: "draft_flow",
        weighted_score: 62.0,
        overall_score: 60.0,
        grade: "D",
        passed: false,
        criteria: [],
      },
      criteria_deltas: [],
      weighted_score_delta: 29.4,
      winner: "a",
      rubric_id: "default",
    });

    renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Compare runs" }));
    const drawer = screen.getByRole("region", { name: "evaluation actions" });
    fireEvent.click(
      within(drawer).getByRole("button", {
        name: /review_flow.*run-1.*for candidate A/i,
      })
    );
    fireEvent.click(
      within(drawer).getByRole("button", {
        name: /draft_flow.*run-2.*for candidate B/i,
      })
    );
    fireEvent.click(
      within(drawer).getByRole("button", { name: "Compare runs" })
    );
    expect(await within(drawer).findByTestId("compare-result")).toBeInTheDocument();

    // Close and reopen Compare runs — stale result is cleared, pinned candidates remain.
    fireEvent.click(
      within(drawer).getByRole("button", { name: "Close compare runs panel" })
    );
    fireEvent.click(screen.getByRole("button", { name: "Compare runs" }));
    expect(within(drawer).queryByTestId("compare-result")).not.toBeInTheDocument();
    expect(within(drawer).getByTestId("pinned-candidate-a")).toBeInTheDocument();
    expect(within(drawer).getByTestId("pinned-candidate-b")).toBeInTheDocument();
  });

  it("keeps Evaluate run primary and Compare runs secondary across idle and open drawer states", () => {
    // Zero scored runs (empty evaluations state).
    mockUseRuns.mockReturnValue({ isLoading: false, data: [] });

    renderPage();

    const evaluateHeaderBtn = screen.getByRole("button", {
      name: "Evaluate run",
    });
    const compareHeaderBtn = screen.getByRole("button", {
      name: "Compare runs",
    });

    // Idle (no drawer open): Evaluate run is primary, Compare runs is secondary.
    expect(evaluateHeaderBtn).toHaveAttribute("aria-expanded", "false");
    expect(compareHeaderBtn).toHaveAttribute("aria-expanded", "false");
    expect(evaluateHeaderBtn.className).toContain("bg-el-action");
    expect(evaluateHeaderBtn.className).not.toContain("ring-2");
    expect(compareHeaderBtn.className).toContain("bg-el-surface");
    expect(compareHeaderBtn.className).toContain("border-el-control-border");
    expect(compareHeaderBtn.className).not.toContain("bg-el-action");

    // Open Compare runs: Evaluate run stays primary; Compare runs stays secondary with active accent border.
    fireEvent.click(compareHeaderBtn);
    expect(evaluateHeaderBtn).toHaveAttribute("aria-expanded", "false");
    expect(compareHeaderBtn).toHaveAttribute("aria-expanded", "true");
    expect(evaluateHeaderBtn.className).toContain("bg-el-action");
    expect(compareHeaderBtn.className).toContain("bg-el-surface");
    expect(compareHeaderBtn.className).toContain("border-el-accent-strong");
    expect(compareHeaderBtn.className).not.toContain("bg-el-action");

    // Open Evaluate run: Evaluate run keeps primary + active ring; Compare runs returns to idle secondary.
    fireEvent.click(evaluateHeaderBtn);
    expect(evaluateHeaderBtn).toHaveAttribute("aria-expanded", "true");
    expect(compareHeaderBtn).toHaveAttribute("aria-expanded", "false");
    expect(evaluateHeaderBtn.className).toContain("bg-el-action");
    expect(evaluateHeaderBtn.className).toContain("ring-2");
    expect(compareHeaderBtn.className).toContain("bg-el-surface");
    expect(compareHeaderBtn.className).toContain("border-el-control-border");
    expect(compareHeaderBtn.className).not.toContain("bg-el-action");
  });

  it("jumps to the matching history page and expands the rubric when ?run= matches a run_id", () => {
    const scoredRuns = Array.from({ length: 14 }, (_, idx) => ({
      ...SCORED_RUN,
      filename: `eval-${idx}.json`,
      run_id: `eval-${idx}`,
      workflow_name: `workflow_${idx}`,
    }));
    mockUseRuns.mockReturnValue({ isLoading: false, data: scoredRuns });

    renderPage("/evaluations?run=eval-12");

    const recent = screen.getByRole("region", { name: "recent evaluations" });
    expect(within(recent).getByText("Showing 11–14 of 14")).toBeInTheDocument();
    const rubricButton = within(recent).getByRole("button", {
      name: "Rubric for workflow_12",
    });
    expect(rubricButton).toHaveAttribute("aria-expanded", "true");
    expect(mockUseRunEvaluationDetail).toHaveBeenCalledWith("eval-12.json");
  });

  it("syncs ?run= in the URL when rows are expanded and collapsed", () => {
    mockUseRuns.mockReturnValue({ isLoading: false, data: [SCORED_RUN] });

    renderPage("/evaluations");

    const recent = screen.getByRole("region", { name: "recent evaluations" });
    const rubricButton = within(recent).getByRole("button", {
      name: "Rubric for review_flow",
    });
    expect(rubricButton).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByTestId("search-probe")).toHaveTextContent("");

    fireEvent.click(rubricButton);
    expect(rubricButton).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByTestId("search-probe")).toHaveTextContent("?run=run-1.json");

    fireEvent.click(rubricButton);
    expect(rubricButton).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByTestId("search-probe")).toHaveTextContent("");
  });

  it("shows loaded-scope copy and Load more runs pagination when hasNextPage is true", () => {
    const fetchNextPage = vi.fn();
    mockUseRuns.mockReturnValue({
      isLoading: false,
      data: [SCORED_RUN, UNSCORED_RUN],
      hasNextPage: true,
      isFetchingNextPage: false,
      fetchNextPage,
      totalMatched: 142,
    });

    const { rerender } = renderPage();

    expect(
      screen.getByText(/automated grading across workflows/i),
    ).toHaveTextContent(
      /1 graded in latest 2 of 142 runs · automated grading across workflows/i,
    );

    const scorecard = screen.getByRole("region", { name: "scorecard" });
    expect(
      within(scorecard).getByText("1 graded in latest 2 of 142 runs"),
    ).toBeInTheDocument();
    expect(
      within(scorecard).getByText(
        "Average score across loaded graded runs. Grades S, A, and B pass.",
      ),
    ).toBeInTheDocument();

    const recent = screen.getByRole("region", { name: "recent evaluations" });
    expect(
      within(recent).getByText("Showing 1–1 of 1 loaded · 2 of 142 runs fetched"),
    ).toBeInTheDocument();

    const loadMoreBtn = within(recent).getByRole("button", {
      name: "Load more runs",
    });
    expect(loadMoreBtn).toBeEnabled();
    fireEvent.click(loadMoreBtn);
    expect(fetchNextPage).toHaveBeenCalledTimes(1);

    // While fetching the next page, the button reflects loading state and is disabled.
    mockUseRuns.mockReturnValue({
      isLoading: false,
      data: [SCORED_RUN, UNSCORED_RUN],
      hasNextPage: true,
      isFetchingNextPage: true,
      fetchNextPage,
      totalMatched: 142,
    });
    rerender(<EvaluationsPage />);
    expect(
      within(recent).getByRole("button", { name: "Loading…" }),
    ).toBeDisabled();
  });

  it("exposes Load more runs in Evaluate and Compare pickers and falls back to server search", async () => {
    const fetchNextPage = vi.fn();
    const olderRun = {
      filename: "legacy-412.json",
      run_id: "run-0412",
      workflow_name: "legacy_audit",
      status: "success",
      evaluation_score: 88.5,
      evaluation_grade: "A",
      step_count: 4,
      start_time: "2026-03-01T12:00:00Z",
    };

    mockUseRuns.mockImplementation((_workflow?: string, options?: { q?: string }) => {
      if (options?.q === "legacy_audit") {
        return {
          isLoading: false,
          isFetching: false,
          data: [olderRun],
          hasNextPage: false,
          isFetchingNextPage: false,
          fetchNextPage,
          totalMatched: 1,
        };
      }
      return {
        isLoading: false,
        isFetching: false,
        data: [SCORED_RUN, UNSCORED_RUN],
        hasNextPage: true,
        isFetchingNextPage: false,
        fetchNextPage,
        totalMatched: 142,
      };
    });

    renderPage();

    // Evaluate drawer picker shows Load more runs and triggers fetchNextPage.
    fireEvent.click(screen.getByRole("button", { name: "Evaluate run" }));
    const drawer = screen.getByRole("region", { name: "evaluation actions" });
    const evalLoadMore = within(drawer).getByRole("button", {
      name: "Load more runs",
    });
    fireEvent.click(evalLoadMore);
    expect(fetchNextPage).toHaveBeenCalledTimes(1);

    // Searching for a run absent from loaded pages triggers debounced server search.
    const evalSearch = within(drawer).getByLabelText(
      "Search runs by workflow or ID",
    );
    fireEvent.change(evalSearch, { target: { value: "legacy_audit" } });

    const serverMatchedButton = await within(drawer).findByRole("button", {
      name: /legacy_audit/i,
    });
    expect(serverMatchedButton).toBeInTheDocument();
    expect(mockUseRuns).toHaveBeenCalledWith(undefined, {
      q: "legacy_audit",
      live: false,
    });

    // Compare drawer pickers also expose Load more runs controls.
    fireEvent.click(screen.getByRole("button", { name: "Compare runs" }));
    const compareLoadMoreButtons = within(drawer).getAllByRole("button", {
      name: "Load more runs",
    });
    expect(compareLoadMoreButtons).toHaveLength(2);
    fireEvent.click(compareLoadMoreButtons[0]!);
    expect(fetchNextPage).toHaveBeenCalledTimes(2);
  });

  it("resolves an older scored ?run= deep link via useRunDetail, prepends & expands it, and deduplicates once loaded", () => {
    const olderRunDetail = {
      run_id: "run-0412",
      workflow_name: "code_review",
      status: "success",
      success_rate: 1,
      total_duration_ms: 1500,
      step_count: 5,
      failed_step_count: 0,
      start_time: "2026-03-20T12:00:00Z",
      end_time: "2026-03-20T12:01:00Z",
      steps: [],
      extra: {
        evaluation: {
          enabled: true,
          rubric: "default",
          criteria: [],
          overall_score: 91.4,
          weighted_score: 91.4,
          grade: "A",
          passed: true,
          pass_threshold: 75,
          generated_at: "2026-03-20T12:01:05Z",
        },
      },
    };
    const olderRunSummary = {
      filename: "run-0412.json",
      run_id: "run-0412",
      workflow_name: "code_review",
      status: "success",
      evaluation_score: 91.4,
      evaluation_grade: "A",
      step_count: 5,
      start_time: "2026-03-20T12:00:00Z",
    };

    mockUseRuns.mockReturnValue({
      isLoading: false,
      data: [SCORED_RUN],
      hasNextPage: true,
      isFetchingNextPage: false,
      fetchNextPage: vi.fn(),
      totalMatched: 142,
    });
    mockUseRunDetail.mockReturnValue({
      data: olderRunDetail,
      isLoading: false,
      isError: false,
      error: null,
    });

    const { rerender } = renderPage("/evaluations?run=run-0412");

    expect(mockUseRunDetail).toHaveBeenCalledWith("run-0412");

    // Inline feedback banner explains the run was loaded directly from history.
    const banner = screen.getByRole("status", { name: "Linked run status" });
    expect(banner).toHaveTextContent(
      /Linked run run-0412 is older than the latest 1 runs — loaded directly from history\./i,
    );
    expect(within(banner).getByRole("link", { name: "Open run" })).toHaveAttribute(
      "href",
      "/runs/run-0412",
    );

    // Prepended row is expanded in the table.
    const recent = screen.getByRole("region", { name: "recent evaluations" });
    const rubricButton = within(recent).getByRole("button", {
      name: "Rubric for code_review",
    });
    expect(rubricButton).toHaveAttribute("aria-expanded", "true");
    expect(mockUseRunEvaluationDetail).toHaveBeenCalledWith("run-0412");

    // Once a subsequent page loads the same run, it is deduplicated in the table.
    mockUseRuns.mockReturnValue({
      isLoading: false,
      data: [SCORED_RUN, olderRunSummary],
      hasNextPage: false,
      isFetchingNextPage: false,
      fetchNextPage: vi.fn(),
      totalMatched: 2,
    });
    rerender(<EvaluationsPage />);

    expect(
      within(recent).getAllByRole("button", { name: "Rubric for code_review" }),
    ).toHaveLength(1);
    expect(
      within(recent).getByRole("button", { name: "Rubric for code_review" }),
    ).toHaveAttribute("aria-expanded", "true");
  });

  it("shows a dismissible notice for an unscored linked run and clears ?run= on dismiss", () => {
    mockUseRuns.mockReturnValue({
      isLoading: false,
      data: [SCORED_RUN, UNSCORED_RUN],
      hasNextPage: false,
    });

    renderPage("/evaluations?run=run-2");

    const banner = screen.getByRole("status", { name: "Linked run status" });
    expect(banner).toHaveTextContent(/Linked run run-2 has not been evaluated yet/i);
    expect(within(banner).getByRole("link", { name: "Open run" })).toHaveAttribute(
      "href",
      "/runs/run-2.json",
    );

    fireEvent.click(within(banner).getByRole("button", { name: "Dismiss" }));
    expect(screen.getByTestId("search-probe")).toHaveTextContent("");
    expect(screen.queryByText(/has not been evaluated yet/i)).not.toBeInTheDocument();
  });

  it("shows a 404 inline notice with Open run, Load more runs, and Dismiss clearing ?run=", () => {
    const fetchNextPage = vi.fn();
    mockUseRuns.mockReturnValue({
      isLoading: false,
      data: [SCORED_RUN],
      hasNextPage: true,
      isFetchingNextPage: false,
      fetchNextPage,
      totalMatched: 142,
    });
    mockUseRunDetail.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new Error('API 404: {"detail": "Run not found"}'),
    });

    renderPage("/evaluations?run=deleted-run-999");

    const banner = screen.getByRole("status", { name: "Linked run status" });
    expect(banner).toHaveTextContent(
      /Linked run deleted-run-999 was not found — it may have been deleted or the link is invalid\./i,
    );
    expect(within(banner).getByRole("link", { name: "Open run" })).toHaveAttribute(
      "href",
      "/runs/deleted-run-999",
    );

    fireEvent.click(within(banner).getByRole("button", { name: "Load more runs" }));
    expect(fetchNextPage).toHaveBeenCalledTimes(1);

    fireEvent.click(within(banner).getByRole("button", { name: "Dismiss" }));
    expect(screen.getByTestId("search-probe")).toHaveTextContent("");
    expect(screen.queryByText(/was not found/i)).not.toBeInTheDocument();
  });
});
