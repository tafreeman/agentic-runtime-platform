import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "sonner";
import RunsPage from "../pages/RunsPage";
import type { RunSummary } from "../api/types";

const mockUseRuns = vi.fn();
const mockUseRunsSummary = vi.fn();
const mockUseRunDetail = vi.fn();
const mockUseBulkCancelRuns = vi.fn();
const mockUseBulkDeleteRuns = vi.fn();
const mockSetCli = vi.fn();
const mockApiAvailability = vi.fn();
const mockExportRuns = vi.fn();
const mockTriggerBlobDownload = vi.fn();

vi.mock("../hooks/useRuns", () => ({
  useRuns: (...args: unknown[]) => mockUseRuns(...args),
  useRunsSummary: (...args: unknown[]) => mockUseRunsSummary(...args),
  useRunDetail: (...args: unknown[]) => mockUseRunDetail(...args),
  useBulkCancelRuns: (...args: unknown[]) => mockUseBulkCancelRuns(...args),
  useBulkDeleteRuns: (...args: unknown[]) => mockUseBulkDeleteRuns(...args),
}));

vi.mock("../api/client", async () => {
  const actual = await vi.importActual<typeof import("../api/client")>("../api/client");
  return {
    ...actual,
    exportRuns: (...args: unknown[]) => mockExportRuns(...args),
    triggerBlobDownload: (...args: unknown[]) => mockTriggerBlobDownload(...args),
  };
});

vi.mock("../hooks/useCli", () => ({
  useCli: () => ({ cli: null, setCli: mockSetCli, syncRoute: vi.fn() }),
}));

vi.mock("../hooks/useApiAvailability", () => ({
  useApiAvailability: () => mockApiAvailability(),
}));

// RunDetailPanel's own rendering (DAG/steps/evaluation) is covered by
// RunDetailPage.test.tsx; here we only need to know RunsPage selected the
// right run, wired the close handler, and gave each run a fresh panel. The
// stand-in holds local state like the real panel (selected step, replay
// result) so a reused instance is visible.
vi.mock("../components/runs/RunDetailPanel", async () => {
  const { useState } = await vi.importActual<typeof import("react")>("react");
  return {
    default: function MockRunDetailPanel({
      filename,
      onClose,
      onCompareWithParent,
    }: {
      filename: string;
      onClose?: () => void;
      onCompareWithParent?: (parentRunId: string, currentFilename: string) => void;
    }) {
      const [touchedFor, setTouchedFor] = useState<string | null>(null);
      return (
        <div>
          <span>Inspector for {filename}</span>
          <button type="button" onClick={() => setTouchedFor(filename)}>
            panel-touch
          </button>
          {touchedFor && <span>panel state from {touchedFor}</span>}
          {onCompareWithParent && (
            <button
              type="button"
              data-compare-with-parent=""
              onClick={() => onCompareWithParent("parent.json", filename)}
            >
              panel-compare-parent
            </button>
          )}
          {onClose && (
            <button type="button" onClick={onClose}>
              panel-close
            </button>
          )}
        </div>
      );
    },
  };
});

function makeRun(overrides: Partial<RunSummary> = {}): RunSummary {
  return {
    filename: "run-abc123.json",
    run_id: "run-abc123",
    workflow_name: "review_flow",
    status: "success",
    step_count: 5,
    failed_step_count: 0,
    total_duration_ms: 4200,
    evaluation_score: 0.92,
    start_time: new Date().toISOString(),
    ...overrides,
  } as RunSummary;
}

function renderPage(initialEntries: string[] = ["/runs"]) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <Routes>
        <Route path="/runs" element={<RunsPage />} />
        <Route path="/runs/:filename" element={<MockRunDetailRoute />} />
      </Routes>
    </MemoryRouter>,
  );
}

function MockRunDetailRoute() {
  const navigate = useNavigate();
  return (
    <div>
      <span>Run Detail Route</span>
      <button type="button" onClick={() => navigate(-1)}>
        Back to runs
      </button>
    </div>
  );
}

describe("RunsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUseRunsSummary.mockReturnValue({ data: undefined });
    mockUseRunDetail.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    });
    mockApiAvailability.mockReturnValue({
      apiDown: false,
      checking: false,
      reason: undefined,
    });
    mockUseBulkCancelRuns.mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    });
    mockUseBulkDeleteRuns.mockReturnValue({
      mutateAsync: vi.fn(),
      isPending: false,
    });
  });

  it("shows skeleton placeholders while loading", () => {
    mockUseRuns.mockReturnValue({ data: undefined, isLoading: true });
    const { container } = renderPage();
    expect(container.querySelectorAll(".animate-pulse")).toHaveLength(5);
  });

  it("surfaces a fetch error with a working retry button", () => {
    const refetch = vi.fn();
    mockUseRuns.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new Error("catalog down"),
      refetch,
    });
    renderPage();

    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(/couldn't load runs/i);
    expect(alert).toHaveTextContent(/catalog down/i);
    // A remedy, not just the raw message.
    expect(alert).toHaveTextContent(/retry/i);
    // The table does not pretend the workspace is empty.
    expect(screen.queryByText(/no runs yet/i)).not.toBeInTheDocument();
    expect(screen.getByText("runs couldn't be loaded")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it("explains an HTTP error in human terms, keeping the server detail", () => {
    mockUseRuns.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new Error('API 422: {"detail":"limit must be <= 50"}'),
      refetch: vi.fn(),
    });
    renderPage();

    const alert = screen.getByRole("alert");
    expect(alert).not.toHaveTextContent("API 422");
    expect(alert).toHaveTextContent("limit must be <= 50");
    expect(alert).toHaveTextContent(/fix the input and try again/i);
  });

  it("leaves the outage message to the shell banner while the API is down", () => {
    mockApiAvailability.mockReturnValue({
      apiDown: true,
      checking: false,
      reason: "The API server is unreachable. Start it with `just dev`, then retry.",
    });
    mockUseRuns.mockReturnValue({
      // Stale rows from the last successful poll stay on screen.
      data: [makeRun({ filename: "stale.json", run_id: "s1", workflow_name: "stale_flow" })],
      isLoading: false,
      isError: true,
      error: new Error("API 502: "),
      refetch: vi.fn(),
    });
    renderPage();

    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    // RunsFilterBar keeps an empty live-status container mounted for filter counts;
    // no outage banner status text should be rendered while the shell owns it.
    const statusRegions = screen.getAllByRole("status");
    expect(statusRegions.every((el) => el.textContent === "")).toBe(true);
    expect(screen.getByRole("link", { name: "stale_flow" })).toBeInTheDocument();
    // Starting a run needs the API: the action is disabled with a visible,
    // programmatically associated reason (no dead link to /workflows).
    expect(screen.queryByRole("link", { name: "Trigger run" })).not.toBeInTheDocument();
    const trigger = screen.getByRole("button", { name: "Trigger run" });
    expect(trigger).toBeDisabled();
    expect(trigger).toHaveAccessibleDescription(
      "New runs are unavailable while the API is unreachable.",
    );
  });

  it("shows only a quiet note when the error itself says the API is unreachable", () => {
    mockUseRuns.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new TypeError("Failed to fetch"),
      refetch: vi.fn(),
    });
    renderPage();

    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    const unreachableStatus = screen
      .getAllByRole("status")
      .find((el) => /couldn't load runs\. the api server is unreachable/i.test(el.textContent ?? ""));
    expect(unreachableStatus).toBeDefined();
  });

  it("renders em-dash KPIs (with a no-data label) instead of fake zeros when nothing loaded", () => {
    mockUseRuns.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
      error: new Error("catalog down"),
      refetch: vi.fn(),
    });
    renderPage();

    const strip = screen.getByLabelText("run statistics");
    expect(strip).not.toHaveTextContent(/\b0\b/);
    expect(within(strip).getAllByText("no data")).toHaveLength(4);
    expect(within(strip).getAllByText("—")).toHaveLength(4);
    expect(screen.getByText(/recorded runs/)).not.toHaveTextContent(/\b0\b/);
  });

  it("keeps a real zero from real data", () => {
    mockUseRuns.mockReturnValue({ data: [], isLoading: false });
    mockUseRunsSummary.mockReturnValue({
      data: { total_runs: 0, success: 0, failed: 0, avg_duration_ms: null, workflows: [] },
    });
    renderPage();

    const strip = screen.getByLabelText("run statistics");
    // runs total / passing / failed are genuine zeros…
    expect(within(strip).getAllByText("0")).toHaveLength(3);
    // …but an average over zero runs has no underlying data.
    expect(within(strip).getAllByText("no data")).toHaveLength(1);
    expect(screen.getByText(/recorded runs/)).toHaveTextContent(/Showing 0 of 0/);
  });

  it("renders the empty state when there are no runs", () => {
    mockUseRuns.mockReturnValue({ data: [], isLoading: false });
    renderPage();
    expect(screen.getByText(/no runs yet/i)).toBeInTheDocument();
  });

  it("renders the KPI strip from the runs summary", () => {
    mockUseRuns.mockReturnValue({ data: [makeRun()], isLoading: false });
    mockUseRunsSummary.mockReturnValue({
      data: {
        total_runs: 312,
        success: 300,
        failed: 12,
        avg_duration_ms: 340,
        workflows: [],
      },
    });
    renderPage();

    // A ruled evidence scoreline (§11.1), not a boxed KPI card grid.
    const strip = screen.getByRole("region", { name: "run statistics" });
    expect(strip.className).toContain("border-y");
    expect(strip.className).not.toContain("rounded-lg");
    expect(strip).toHaveTextContent("312");
    expect(strip).toHaveTextContent("Total runs");
    expect(strip).toHaveTextContent("300");
    expect(strip).toHaveTextContent("Passing");
    expect(strip).toHaveTextContent("12");
    expect(strip).toHaveTextContent("Failed");
    expect(strip).toHaveTextContent("340ms");
    expect(strip).toHaveTextContent("Avg duration");
  });

  it("headlines 'showing X of Y' from the fetched window and the summary total", () => {
    mockUseRuns.mockReturnValue({ data: [makeRun()], isLoading: false });
    mockUseRunsSummary.mockReturnValue({
      data: {
        total_runs: 312,
        success: 300,
        failed: 12,
        avg_duration_ms: 340,
        workflows: [],
      },
    });
    renderPage();

    // The list endpoint returns a capped window (limit 50); the header must
    // not present that window as the total.
    expect(screen.getByText(/recorded runs/)).toHaveTextContent(/Showing 1 of 312/);
  });

  it("falls back to the window size for the total while the summary loads", () => {
    mockUseRuns.mockReturnValue({
      data: [
        makeRun({ filename: "a.json", run_id: "a1" }),
        makeRun({ filename: "b.json", run_id: "b2" }),
      ],
      isLoading: false,
    });
    // beforeEach leaves the summary undefined.
    renderPage();

    expect(screen.getByText(/recorded runs/)).toHaveTextContent(/Showing 2 of 2/);
  });

  it("truncates long run ids inside the run cell instead of overflowing the grid", () => {
    const longId =
      "review_flow-2026-07-13T045959-really-long-identifier-abcdef1234567890"; // pragma: allowlist secret
    mockUseRuns.mockReturnValue({
      data: [
        makeRun({
          filename: "long.json",
          run_id: longId,
          workflow_name: "long_flow",
        }),
      ],
      isLoading: false,
    });
    renderPage();

    // The row's inspect button flexes (min-w-0 + flex-1) so the id truncates
    // in its grid column instead of painting across the status marker.
    const inspect = screen.getByRole("button", { name: `Inspect run ${longId}` });
    expect(inspect.className).toContain("flex-1");
    expect(inspect.className).toContain("min-w-0");
    expect(inspect).toHaveAttribute("title", longId);

    const inner = inspect.querySelector("span.truncate");
    expect(inner).not.toBeNull();
    expect(inner).toHaveTextContent(longId);

    // The cell shrinks (min-w-0) but does not clip: overflow-hidden here would
    // also clip the button's expanded ::after hit area back to the text box.
    expect(inspect.parentElement?.className).toContain("min-w-0");
    expect(inspect.parentElement?.className).not.toContain("overflow-hidden");
    expect(inspect.className).toContain("after:-inset-y-3");
  });

  it("never shows a negative age when the server clock runs ahead", () => {
    mockUseRuns.mockReturnValue({
      data: [
        makeRun({
          filename: "ahead.json",
          run_id: "ahead",
          start_time: new Date(Date.now() + 90_000).toISOString(),
        }),
        makeRun({
          filename: "old.json",
          run_id: "old",
          start_time: new Date(Date.now() - 3 * 3600_000).toISOString(),
        }),
      ],
      isLoading: false,
    });
    renderPage();

    expect(screen.getByText("just now")).toBeInTheDocument();
    expect(screen.getByText("3h ago")).toBeInTheDocument();
    expect(screen.queryByText(/^-\d/)).not.toBeInTheDocument();
  });

  it("renders run rows and filters by query", () => {
    mockUseRuns.mockReturnValue({
      data: [
        makeRun({ filename: "a.json", run_id: "a1", workflow_name: "review_flow" }),
        makeRun({ filename: "b.json", run_id: "b2", workflow_name: "triage_flow" }),
      ],
      isLoading: false,
    });
    renderPage();

    // Row cells render workflow names as links (the select's options also
    // carry the names, so assertions scope to link role).
    expect(screen.getByRole("link", { name: "review_flow" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "triage_flow" })).toBeInTheDocument();

    fireEvent.change(
      screen.getByLabelText("Search runs by workflow name or run ID"),
      { target: { value: "triage" } },
    );

    expect(
      screen.queryByRole("link", { name: "review_flow" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "triage_flow" })).toBeInTheDocument();
  });

  it("filters rows with the workflow select (no invented CLI twin)", () => {
    mockUseRuns.mockReturnValue({
      data: [
        makeRun({ filename: "a.json", run_id: "a1", workflow_name: "review_flow" }),
        makeRun({ filename: "b.json", run_id: "b2", workflow_name: "triage_flow" }),
      ],
      isLoading: false,
    });
    renderPage();

    fireEvent.change(screen.getByLabelText("Filter by workflow"), {
      target: { value: "triage_flow" },
    });

    expect(
      screen.queryByRole("link", { name: "review_flow" }),
    ).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "triage_flow" })).toBeInTheDocument();
    // The CLI has no `runs list` command, so nothing is set.
    expect(mockSetCli).not.toHaveBeenCalled();
  });

  it("passes the Live tail switch state through to useRuns", () => {
    mockUseRuns.mockReturnValue({ data: [makeRun()], isLoading: false });
    renderPage();

    expect(mockUseRuns).toHaveBeenLastCalledWith(undefined, { live: true });

    fireEvent.click(screen.getByRole("switch", { name: "Live tail" }));
    expect(mockUseRuns).toHaveBeenLastCalledWith(undefined, { live: false });
  });

  it("offers a Trigger run action linking to the workflows page", () => {
    mockUseRuns.mockReturnValue({ data: [], isLoading: false });
    renderPage();

    const trigger = screen.getByRole("link", { name: "Trigger run" });
    expect(trigger).toHaveAttribute("href", "/workflows");
  });

  it("renders the SCORE column as a letter grade", () => {
    mockUseRuns.mockReturnValue({
      data: [
        // Server-provided grade wins.
        makeRun({
          filename: "graded.json",
          run_id: "g1",
          workflow_name: "graded_flow",
          evaluation_score: 0.5,
          evaluation_grade: "B",
        }),
        // No grade: derive a letter from the numeric score (0.92 → A).
        makeRun({
          filename: "derived.json",
          run_id: "d1",
          workflow_name: "derived_flow",
          evaluation_score: 0.92,
          evaluation_grade: null,
        }),
        // No score and no grade: placeholder dash.
        makeRun({
          filename: "ungraded.json",
          run_id: "u1",
          workflow_name: "ungraded_flow",
          evaluation_score: null,
          evaluation_grade: null,
        }),
      ],
      isLoading: false,
    });
    renderPage();

    expect(screen.getByText("B")).toBeInTheDocument();
    expect(screen.getByText("A")).toBeInTheDocument();
    // The score cell falls back to an em-dash when nothing is available
    // (the KPI strip may render its own dash, so assert on presence).
    expect(screen.getAllByText("—").length).toBeGreaterThan(0);
  });

  it("normalizes a 0..100 score before grading (88 → B, not A)", () => {
    mockUseRuns.mockReturnValue({
      data: [
        makeRun({
          filename: "pct.json",
          run_id: "p1",
          workflow_name: "percent_flow",
          evaluation_score: 88,
          evaluation_grade: null,
        }),
      ],
      isLoading: false,
    });
    renderPage();

    // 88% normalizes to a B; the old local helper graded any score >= 0.9 as A
    // and would have mis-graded an already-percent 88 as A.
    expect(screen.getByText("B")).toBeInTheDocument();
    expect(screen.queryByText("A")).not.toBeInTheDocument();
  });

  it("keeps the inner workflow link navigating to the workflow when no run is selected", () => {
    mockUseRuns.mockReturnValue({
      data: [
        makeRun({ filename: "lnk.json", run_id: "l1", workflow_name: "link_flow" }),
      ],
      isLoading: false,
    });
    renderPage();

    const workflowLink = screen.getByRole("link", { name: "link_flow" });
    expect(workflowLink).toHaveAttribute("href", "/workflows/link_flow");
  });

  it("deep-links each run to its full page alongside the inspector", () => {
    mockUseRuns.mockReturnValue({
      data: [
        makeRun({ filename: "deep.json", run_id: "dl1", workflow_name: "deep_flow" }),
      ],
      isLoading: false,
    });
    renderPage();

    // The [↗] affordance restores shareable per-run URLs without giving up
    // the master-detail row click.
    const openLink = screen.getByRole("link", { name: "Open run dl1" });
    expect(openLink).toHaveAttribute("href", "/runs/deep.json");

    fireEvent.click(openLink);
    expect(screen.queryByText("Inspector for deep.json")).not.toBeInTheDocument();
  });

  it("uses table semantics with one inspect button per row (no nested controls)", () => {
    mockUseRuns.mockReturnValue({
      data: [
        makeRun({ filename: "kbd.json", run_id: "k1", workflow_name: "kbd_flow" }),
      ],
      isLoading: false,
    });
    renderPage();

    const table = screen.getByRole("table", { name: "Runs" });
    const rows = within(table).getAllByRole("row");
    // Header row + one run row; rows are not buttons and take no tab stop.
    expect(rows).toHaveLength(2);
    for (const row of rows) {
      expect(row).not.toHaveAttribute("tabindex");
    }
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual([
      "Run",
      "Workflow",
      "Status",
      "Duration",
      "Steps",
      "Score",
      "When",
    ]);

    // The identity cell holds the row's primary control: a real button.
    const inspect = within(rows[1]!).getByRole("button", { name: "Inspect run k1" });
    expect(inspect.tagName).toBe("BUTTON");
    expect(inspect).toHaveAttribute("aria-expanded", "false");
    expect(inspect.closest('[role="cell"]')).not.toBeNull();
    // No interactive element nests another.
    for (const control of within(table).queryAllByRole("button")) {
      expect(control.querySelector("a, button")).toBeNull();
    }

    fireEvent.click(inspect);
    expect(screen.getByText("Inspector for kbd.json")).toBeInTheDocument();
    expect(inspect).toHaveAttribute("aria-expanded", "true");
  });

  it("shows status with the shared marker words, not ASCII brackets", () => {
    mockUseRuns.mockReturnValue({
      data: [
        makeRun({ filename: "a.json", run_id: "a1", status: "success" }),
        makeRun({ filename: "b.json", run_id: "b2", status: "failed" }),
        makeRun({ filename: "c.json", run_id: "c3", status: "running" }),
      ],
      isLoading: false,
    });
    renderPage();

    const table = screen.getByRole("table", { name: "Runs" });
    expect(within(table).getByText("Success")).toBeInTheDocument();
    expect(within(table).getByText("Failed")).toBeInTheDocument();
    expect(within(table).getByText("Running")).toBeInTheDocument();
    expect(table.textContent).not.toMatch(/\[ ?(ok|err|\.\.) ?\]/);
  });

  it("keeps the pointer row-click shortcut", () => {
    mockUseRuns.mockReturnValue({
      data: [makeRun({ filename: "row.json", run_id: "r1", workflow_name: "row_flow" })],
      isLoading: false,
    });
    renderPage();

    const row = screen.getByRole("button", { name: "Inspect run r1" }).closest('[role="row"]')!;
    // Click a non-control cell (duration) — the whole row is a pointer target.
    fireEvent.click(within(row as HTMLElement).getAllByRole("cell")[3]!);
    expect(screen.getByText("Inspector for row.json")).toBeInTheDocument();
  });

  describe("master-detail selection", () => {
    function twoRuns() {
      return [
        makeRun({ filename: "a.json", run_id: "a1", workflow_name: "alpha_flow" }),
        makeRun({ filename: "b.json", run_id: "b2", workflow_name: "beta_flow" }),
      ];
    }

    it("clicking a row selects it and opens the inspector instead of navigating", () => {
      mockUseRuns.mockReturnValue({ data: twoRuns(), isLoading: false });
      renderPage();

      expect(screen.queryByText("Inspector for a.json")).not.toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "Inspect run a1" }));

      expect(screen.getByText("Inspector for a.json")).toBeInTheDocument();
      // No CLI command inspects a recorded run, so none is invented.
      expect(mockSetCli).not.toHaveBeenCalled();
    });

    it("gives each selected run a fresh inspector, not the last run's state", () => {
      mockUseRuns.mockReturnValue({ data: twoRuns(), isLoading: false });
      renderPage();

      fireEvent.click(screen.getByRole("button", { name: "Inspect run a1" }));
      fireEvent.click(screen.getByRole("button", { name: "panel-touch" }));
      expect(screen.getByText("panel state from a.json")).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "Inspect run b2" }));

      expect(screen.getByText("Inspector for b.json")).toBeInTheDocument();
      // Run a's selected step or replay error must not show against run b.
      expect(screen.queryByText(/panel state from/)).not.toBeInTheDocument();
    });

    it("keeps the full-width table (no aside) until a run is selected", () => {
      mockUseRuns.mockReturnValue({ data: twoRuns(), isLoading: false });
      renderPage();

      // The design kit shows the seven-column table with no inspector chrome
      // until a row is inspected — no permanent placeholder aside.
      expect(screen.queryByText(/select a run to inspect/i)).not.toBeInTheDocument();
      expect(screen.getByText("Steps")).toBeInTheDocument();
      expect(screen.getByText("When")).toBeInTheDocument();
    });

    it("closes the inspector via the panel's close callback", () => {
      mockUseRuns.mockReturnValue({ data: twoRuns(), isLoading: false });
      renderPage();

      fireEvent.click(screen.getByRole("button", { name: "Inspect run a1" }));
      expect(screen.getByText("Inspector for a.json")).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "panel-close" }));
      expect(screen.queryByText("Inspector for a.json")).not.toBeInTheDocument();
    });

    it("closes the inspector on Escape", () => {
      mockUseRuns.mockReturnValue({ data: twoRuns(), isLoading: false });
      renderPage();

      fireEvent.click(screen.getByRole("button", { name: "Inspect run a1" }));
      expect(screen.getByText("Inspector for a.json")).toBeInTheDocument();

      fireEvent.keyDown(window, { key: "Escape" });
      expect(screen.queryByText("Inspector for a.json")).not.toBeInTheDocument();
    });

    it.each([
      ["dialog", undefined],
      ["alertdialog", undefined],
      ["menu", "open"],
    ] as const)(
      "keeps the inspector open on Escape while a %s overlay is open, then closes on a second Escape once dismissed",
      (role, dataState) => {
        mockUseRuns.mockReturnValue({ data: twoRuns(), isLoading: false });
        renderPage();

        fireEvent.click(screen.getByRole("button", { name: "Inspect run a1" }));
        expect(screen.getByText("Inspector for a.json")).toBeInTheDocument();

        const overlay = document.createElement("div");
        overlay.setAttribute("role", role);
        if (dataState) overlay.setAttribute("data-state", dataState);
        document.body.appendChild(overlay);

        fireEvent.keyDown(window, { key: "Escape" });
        expect(screen.getByText("Inspector for a.json")).toBeInTheDocument();

        overlay.remove();
        fireEvent.keyDown(window, { key: "Escape" });
        expect(screen.queryByText("Inspector for a.json")).not.toBeInTheDocument();
      },
    );

    it("narrows the row/column layout once a run is selected", () => {
      mockUseRuns.mockReturnValue({ data: twoRuns(), isLoading: false });
      renderPage();

      // Steps + Score + When columns are visible before selection…
      expect(screen.getByText("Steps")).toBeInTheDocument();
      expect(screen.getByText("Score")).toBeInTheDocument();
      expect(screen.getByText("When")).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "Inspect run a1" }));

      // …and hidden once the inspector opens, leaving Run/Workflow/Status/
      // Duration — the design kit's narrowed identity columns.
      expect(screen.queryByText("Steps")).not.toBeInTheDocument();
      expect(screen.queryByText("Score")).not.toBeInTheDocument();
      expect(screen.queryByText("When")).not.toBeInTheDocument();
      expect(screen.getByText("Duration")).toBeInTheDocument();
    });

    it("filters by status with the shared status words and sets no fake CLI twin", () => {
      mockUseRuns.mockReturnValue({
        data: [
          makeRun({ filename: "a.json", run_id: "a1", workflow_name: "alpha_flow" }),
          makeRun({
            filename: "b.json",
            run_id: "b2",
            workflow_name: "beta_flow",
            status: "failed",
          }),
        ],
        isLoading: false,
      });
      renderPage();

      const select = screen.getByLabelText("Filter by status");
      expect(within(select).getByRole("option", { name: /^Failed · 1$/ })).toBeInTheDocument();
      fireEvent.change(select, { target: { value: "failed" } });
      expect(screen.queryByRole("link", { name: "alpha_flow" })).not.toBeInTheDocument();
      expect(screen.getByRole("link", { name: "beta_flow" })).toBeInTheDocument();

      // There is no `agentic runs list` command — the strip shows none.
      expect(mockSetCli).not.toHaveBeenCalled();
    });

    it("moves the keyboard cursor with j/k and inspects the focused row on Enter", () => {
      mockUseRuns.mockReturnValue({ data: twoRuns(), isLoading: false });
      renderPage();

      // Cursor starts at row 0 (alpha_flow / a1); move to row 1 with "j".
      fireEvent.keyDown(window, { key: "j" });
      fireEvent.keyDown(window, { key: "Enter" });

      expect(screen.getByText("Inspector for b.json")).toBeInTheDocument();

      // Move back up with "k" and inspect row 0.
      fireEvent.keyDown(window, { key: "k" });
      fireEvent.keyDown(window, { key: "Enter" });

      expect(screen.getByText("Inspector for a.json")).toBeInTheDocument();
    });

    it("does not treat j/k/Enter as hotkeys while the search input is focused", () => {
      mockUseRuns.mockReturnValue({ data: twoRuns(), isLoading: false });
      renderPage();

      const searchInput = screen.getByLabelText(
        "Search runs by workflow name or run ID",
      );
      searchInput.focus();

      fireEvent.keyDown(searchInput, { key: "j" });
      fireEvent.keyDown(searchInput, { key: "Enter" });

      expect(screen.queryByText(/^Inspector for /)).not.toBeInTheDocument();
    });
  });

  describe("two-run comparison and trace diff drawer", () => {
    function threeRuns() {
      return [
        makeRun({ filename: "a.json", run_id: "run_a", workflow_name: "code_review" }),
        makeRun({ filename: "b.json", run_id: "run_b", workflow_name: "code_review" }),
        makeRun({ filename: "c.json", run_id: "run_c", workflow_name: "doc_indexer" }),
      ];
    }

    function mockRunDetails() {
      mockUseRunDetail.mockImplementation((filename: string) => ({
        data: {
          run_id: filename.replace(/\.json$/, ""),
          workflow_name: "code_review",
          status: "success",
          success_rate: 1,
          total_duration_ms: filename === "a.json" ? 1000 : 1500,
          step_count: 1,
          failed_step_count: 0,
          start_time: "2026-01-01T00:00:00Z",
          end_time: "2026-01-01T00:00:01Z",
          steps: [
            {
              step_name: "analyze",
              status: "success",
              model_used: filename === "a.json" ? "gpt-4o-mini" : "claude-3-5-sonnet",
              tier: 1,
              duration_ms: filename === "a.json" ? 1000 : 1500,
              tokens_used: filename === "a.json" ? 500 : 750,
              input: {},
              output: { ok: filename === "a.json" ? "old" : "new" },
              error: null,
            },
          ],
          extra: {},
        },
        isLoading: false,
        isError: false,
        error: null,
        refetch: vi.fn(),
      }));
    }

    it("selects two runs without opening the inspector, swaps A/B, clears, and opens trace diff drawer", () => {
      mockUseRuns.mockReturnValue({ data: threeRuns(), isLoading: false });
      mockRunDetails();
      renderPage();

      expect(screen.queryByTestId("runs-compare-bar")).not.toBeInTheDocument();

      const cbA = screen.getByRole("checkbox", { name: "Select run run_a" });
      const cbB = screen.getByRole("checkbox", { name: "Select run run_b" });
      const cbC = screen.getByRole("checkbox", { name: "Select run run_c" });

      // Checking run A shows the compare bar without opening the single-run inspector.
      fireEvent.click(cbA);
      expect(screen.queryByText("Inspector for a.json")).not.toBeInTheDocument();
      const bar = screen.getByTestId("runs-compare-bar");
      expect(bar).toHaveTextContent("1 run selected");
      expect(within(bar).getByRole("button", { name: "Compare 2 runs" })).toBeDisabled();
      expect(within(bar).queryByRole("button", { name: /Swap A\/B/i })).not.toBeInTheDocument();

      // Checking run B enables Compare 2 runs while keeping the 3rd checkbox enabled (unbounded selection).
      fireEvent.click(cbB);
      expect(bar).toHaveTextContent("2 runs selected");
      expect(bar).toHaveTextContent("A: run_a · B: run_b");
      expect(cbC).not.toBeDisabled();

      // Swap A/B reverses order in the bar.
      fireEvent.click(within(bar).getByRole("button", { name: /Swap A\/B/i }));
      expect(bar).toHaveTextContent("A: run_b · B: run_a");

      // Clicking Compare 2 runs opens the RunTraceDiffDrawer with both runs loaded.
      fireEvent.click(within(bar).getByRole("button", { name: "Compare 2 runs" }));
      expect(screen.getByTestId("run-trace-diff-drawer")).toBeInTheDocument();
      expect(screen.getByTestId("trace-diff-subtitle")).toHaveTextContent("A: b vs B: a");

      // Clear clears the compare selection bar.
      fireEvent.click(within(bar).getByRole("button", { name: "Clear" }));
      expect(screen.queryByTestId("runs-compare-bar")).not.toBeInTheDocument();
    });

    it("closes the trace diff drawer on Escape without losing active table filters", () => {
      mockUseRuns.mockReturnValue({ data: threeRuns(), isLoading: false });
      mockRunDetails();
      renderPage();

      // Apply a search filter first.
      const searchInput = screen.getByLabelText("Search runs by workflow name or run ID");
      fireEvent.change(searchInput, { target: { value: "code_review" } });
      expect(screen.queryByRole("button", { name: "Inspect run run_c" })).not.toBeInTheDocument();

      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_a" }));
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_b" }));
      fireEvent.click(screen.getByRole("button", { name: "Compare 2 runs" }));
      expect(screen.getByTestId("run-trace-diff-drawer")).toBeInTheDocument();

      // Pressing Escape closes the drawer and preserves the search filter.
      fireEvent.keyDown(window, { key: "Escape" });
      expect(screen.queryByTestId("run-trace-diff-drawer")).not.toBeInTheDocument();
      expect(searchInput).toHaveValue("code_review");
      expect(screen.queryByRole("button", { name: "Inspect run run_c" })).not.toBeInTheDocument();
    });

    it("opens the trace diff drawer when RunDetailPanel triggers Compare with parent", () => {
      mockUseRuns.mockReturnValue({ data: threeRuns(), isLoading: false });
      mockRunDetails();
      renderPage();

      fireEvent.click(screen.getByRole("button", { name: "Inspect run run_b" }));
      expect(screen.getByText("Inspector for b.json")).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "panel-compare-parent" }));
      expect(screen.queryByText("Inspector for b.json")).not.toBeInTheDocument();
      expect(screen.getByTestId("run-trace-diff-drawer")).toBeInTheDocument();
      expect(screen.getByTestId("trace-diff-subtitle")).toHaveTextContent("A: parent vs B: b");
    });

    it("returns to the inspector and its compare button when the parent diff closes", async () => {
      mockUseRuns.mockReturnValue({ data: threeRuns(), isLoading: false });
      mockRunDetails();
      renderPage();

      fireEvent.click(screen.getByRole("button", { name: "Inspect run run_b" }));
      const opener = screen.getByRole("button", { name: "panel-compare-parent" });
      opener.focus();
      fireEvent.click(opener);
      fireEvent.click(screen.getByRole("button", { name: "Close trace diff" }));

      expect(screen.getByText("Inspector for b.json")).toBeInTheDocument();
      await waitFor(() =>
        expect(screen.getByRole("button", { name: "panel-compare-parent" })).toHaveFocus(),
      );
    });

    it("swapping inside a Compare with parent drawer does not mutate table compareSelection checkboxes", () => {
      mockUseRuns.mockReturnValue({ data: threeRuns(), isLoading: false });
      mockRunDetails();
      renderPage();

      // Check two runs in the table so compareSelection is [a, b].
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_a" }));
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_b" }));
      const bar = screen.getByTestId("runs-compare-bar");
      expect(bar).toHaveTextContent("A: run_a · B: run_b");

      // Open a third run in the inspector and launch Compare with parent.
      fireEvent.click(screen.getByRole("button", { name: "Inspect run run_c" }));
      fireEvent.click(screen.getByRole("button", { name: "panel-compare-parent" }));

      const drawer = screen.getByTestId("run-trace-diff-drawer");
      expect(within(drawer).getByTestId("trace-diff-subtitle")).toHaveTextContent(
        "A: parent vs B: c",
      );

      // Click Swap A/B inside the drawer.
      fireEvent.click(within(drawer).getByRole("button", { name: /Swap A\/B/i }));
      expect(within(drawer).getByTestId("trace-diff-subtitle")).toHaveTextContent(
        "A: c vs B: parent",
      );

      // Table checkbox selection order stays unchanged.
      expect(bar).toHaveTextContent("A: run_a · B: run_b");
    });

    it("swapping A/B inside RunTraceDiffDrawer synchronizes the sticky bottom compare bar when comparing selected runs", () => {
      mockUseRuns.mockReturnValue({ data: threeRuns(), isLoading: false });
      mockRunDetails();
      renderPage();

      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_a" }));
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_b" }));
      const bar = screen.getByTestId("runs-compare-bar");
      expect(bar).toHaveTextContent("A: run_a · B: run_b");

      fireEvent.click(within(bar).getByRole("button", { name: "Compare 2 runs" }));
      const drawer = screen.getByTestId("run-trace-diff-drawer");
      expect(within(drawer).getByTestId("trace-diff-subtitle")).toHaveTextContent(
        "A: a vs B: b",
      );

      // Swap from inside the drawer: both drawer subtitle and bottom bar update together.
      fireEvent.click(within(drawer).getByRole("button", { name: /Swap A\/B/i }));
      expect(within(drawer).getByTestId("trace-diff-subtitle")).toHaveTextContent(
        "A: b vs B: a",
      );
      expect(bar).toHaveTextContent("A: run_b · B: run_a");

      // Swapping again restores original order in both places.
      fireEvent.click(within(drawer).getByRole("button", { name: /Swap A\/B/i }));
      expect(within(drawer).getByTestId("trace-diff-subtitle")).toHaveTextContent(
        "A: a vs B: b",
      );
      expect(bar).toHaveTextContent("A: run_a · B: run_b");
    });
  });

  describe("pagination, cancelled & date filters, and export", () => {
    it("supports filtering by Cancelled status and date range", () => {
      mockUseRuns.mockReturnValue({
        data: [
          makeRun({ filename: "a.json", run_id: "a1", workflow_name: "alpha_flow", status: "success" }),
          makeRun({ filename: "c.json", run_id: "c1", workflow_name: "cancel_flow", status: "cancelled" }),
        ],
        totalMatched: 2,
        isLoading: false,
      });
      renderPage();

      const statusSelect = screen.getByLabelText("Filter by status");
      expect(within(statusSelect).getByRole("option", { name: /^Cancelled · 1$/ })).toBeInTheDocument();
      fireEvent.change(statusSelect, { target: { value: "cancelled" } });
      expect(screen.getByRole("link", { name: "cancel_flow" })).toBeInTheDocument();
      expect(screen.queryByRole("link", { name: "alpha_flow" })).not.toBeInTheDocument();

      const dateSelect = screen.getByLabelText("Filter by date range");
      expect(within(dateSelect).getByRole("option", { name: "Any time" })).toBeInTheDocument();
      expect(within(dateSelect).getByRole("option", { name: "Last 24h" })).toBeInTheDocument();
      expect(within(dateSelect).getByRole("option", { name: "Last 7d" })).toBeInTheDocument();
      expect(within(dateSelect).getByRole("option", { name: "Last 30d" })).toBeInTheDocument();

      fireEvent.change(dateSelect, { target: { value: "30d" } });
      expect(mockUseRuns).toHaveBeenLastCalledWith(
        undefined,
        expect.objectContaining({
          status: "cancelled",
          since: expect.any(String),
        }),
      );
    });

    it("renders pagination footer with Load more button only when hasNextPage is true and without repeating matching count", () => {
      const fetchNextPage = vi.fn();
      mockUseRuns.mockReturnValue({
        data: [makeRun({ filename: "a.json", run_id: "a1" })],
        totalMatched: 184,
        hasNextPage: true,
        fetchNextPage,
        isFetchingNextPage: false,
        isLoading: false,
      });
      renderPage();

      expect(screen.queryByText(/matching runs/)).not.toBeInTheDocument();
      const loadMore = screen.getByRole("button", { name: "Load more" });
      fireEvent.click(loadMore);
      expect(fetchNextPage).toHaveBeenCalledTimes(1);
    });

    it("omits the table footer when hasNextPage is false", () => {
      mockUseRuns.mockReturnValue({
        data: [makeRun({ filename: "a.json", run_id: "a1" })],
        totalMatched: 1,
        hasNextPage: false,
        isLoading: false,
      });
      renderPage();

      expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
    });

    it("renders Export dropdown button in filter bar", () => {
      mockUseRuns.mockReturnValue({
        data: [makeRun()],
        totalMatched: 1,
        isLoading: false,
      });
      renderPage();

      expect(screen.getByRole("button", { name: /Export/i })).toBeEnabled();
    });

    it("keeps all five status dropdown counts accurate from scoped summary across >50 runs and unifies totals", () => {
      const fiftyFailedRuns = Array.from({ length: 50 }, (_, idx) =>
        makeRun({
          filename: `fail-${idx}.json`,
          run_id: `fail-${idx}`,
          workflow_name: "code_review",
          status: "failed",
        }),
      );
      mockUseRuns.mockReturnValue({
        data: fiftyFailedRuns,
        totalMatched: 142,
        hasNextPage: true,
        isLoading: false,
      });
      mockUseRunsSummary.mockImplementation((opts?: { workflow?: string }) => {
        if (opts && opts.workflow === "code_review") {
          return {
            data: {
              total_runs: 142,
              success: 94,
              failed: 38,
              running: 6,
              cancelled: 4,
              avg_duration_ms: 4200,
              workflows: ["code_review"],
            },
          };
        }
        return {
          data: {
            total_runs: 428,
            success: 361,
            failed: 52,
            running: 9,
            cancelled: 6,
            avg_duration_ms: 4200,
            workflows: ["code_review", "doc_audit"],
          },
        };
      });

      renderPage();

      // Filter by workflow and Failed status.
      fireEvent.change(screen.getByLabelText("Filter by workflow"), {
        target: { value: "code_review" },
      });
      const statusSelect = screen.getByLabelText("Filter by status");
      fireEvent.change(statusSelect, { target: { value: "failed" } });

      // All five status options reflect the server-computed scoped summary counts,
      // never collapsing unselected statuses to zero.
      expect(within(statusSelect).getByRole("option", { name: "All statuses · 142" })).toBeInTheDocument();
      expect(within(statusSelect).getByRole("option", { name: "Success · 94" })).toBeInTheDocument();
      expect(within(statusSelect).getByRole("option", { name: "Failed · 38" })).toBeInTheDocument();
      expect(within(statusSelect).getByRole("option", { name: "Running · 6" })).toBeInTheDocument();
      expect(within(statusSelect).getByRole("option", { name: "Cancelled · 4" })).toBeInTheDocument();

      // Header renders the matching runs count once (no duplicate footer count),
      // and agrees with the search match badge on totalMatched (142).
      const matchingCounters = screen.getAllByText(/matching runs/);
      expect(matchingCounters).toHaveLength(1);
      expect(matchingCounters[0]).toHaveTextContent(/Showing 50 of 142 matching runs/);
      expect(screen.getByRole("status")).toHaveTextContent("142 matches");

      // Scoreline KPIs bind to the active scoped summary and show the scope qualifier.
      expect(screen.getByTestId("runs-scoreline-scope")).toHaveTextContent(
        "Filtered scope · workflow · table narrowed to failed",
      );
      const strip = screen.getByRole("region", { name: "run statistics" });
      expect(strip).toHaveTextContent("142");
      expect(strip).toHaveTextContent("94");
      expect(strip).toHaveTextContent("38");
      expect(strip).toHaveTextContent("4.2s");
      expect(strip).not.toHaveTextContent("428");
    });

    it("lists all active filters in the zero-match empty state and recovers via Clear filters", () => {
      mockUseRuns.mockReturnValue({
        data: [],
        totalMatched: 0,
        isLoading: false,
      });
      mockUseRunsSummary.mockReturnValue({
        data: {
          total_runs: 10,
          success: 6,
          failed: 4,
          running: 0,
          cancelled: 0,
          avg_duration_ms: 1200,
          workflows: ["code_review", "doc_audit"],
        },
      });

      renderPage();

      fireEvent.change(screen.getByLabelText("Filter by status"), {
        target: { value: "failed" },
      });
      fireEvent.change(screen.getByLabelText("Filter by workflow"), {
        target: { value: "code_review" },
      });
      fireEvent.change(screen.getByLabelText("Filter by date range"), {
        target: { value: "7d" },
      });
      fireEvent.change(
        screen.getByLabelText("Search runs by workflow name or run ID"),
        { target: { value: "timeout" } },
      );

      // Export disables on zero matches.
      const exportBtn = screen.getByRole("button", { name: /Export/i });
      expect(exportBtn).toBeDisabled();
      expect(exportBtn).toHaveAttribute("title", "No matching runs to export");

      // Active-filter bar renders removable chips for all four filters.
      const activeBar = screen.getByLabelText("Active filters");
      expect(activeBar).toHaveTextContent("Status: Failed");
      expect(activeBar).toHaveTextContent("Workflow: code_review");
      expect(activeBar).toHaveTextContent("Date: Last 7d");
      expect(activeBar).toHaveTextContent('Search: "timeout"');

      // Table empty state lists every active filter.
      const table = screen.getByRole("table", { name: "Runs" });
      expect(table).toHaveTextContent(
        'No runs match Status: Failed, Workflow: code_review, Date: Last 7d, Search: "timeout"',
      );

      // Clicking Clear filters in the empty state resets all four filters.
      const tableClearBtn = within(table).getByRole("button", {
        name: "Clear filters",
      });
      fireEvent.click(tableClearBtn);

      expect(screen.getByLabelText("Filter by status")).toHaveValue("all");
      expect(screen.getByLabelText("Filter by workflow")).toHaveValue("all");
      expect(screen.getByLabelText("Filter by date range")).toHaveValue("all");
      expect(
        screen.getByLabelText("Search runs by workflow name or run ID"),
      ).toHaveValue("");
      expect(screen.queryByLabelText("Active filters")).not.toBeInTheDocument();

      // Re-apply a filter and clear via the filter bar's Clear filters button.
      fireEvent.change(screen.getByLabelText("Filter by status"), {
        target: { value: "running" },
      });
      const barClearBtn = within(
        screen.getByLabelText("Active filters"),
      ).getByRole("button", { name: "Clear filters" });
      fireEvent.click(barClearBtn);
      expect(screen.getByLabelText("Filter by status")).toHaveValue("all");
    });

    it("emits a success toast after untruncated export and a warning toast when truncated", async () => {
      const successSpy = vi.spyOn(toast, "success").mockImplementation(() => "");
      const warningSpy = vi.spyOn(toast, "warning").mockImplementation(() => "");
      mockUseRuns.mockReturnValue({
        data: [makeRun()],
        totalMatched: 12,
        isLoading: false,
      });
      mockExportRuns
        .mockResolvedValueOnce({
          blob: new Blob(["id\n1"], { type: "text/csv" }),
          filename: "runs-export.csv",
          truncated: false,
          totalMatched: 12,
        })
        .mockResolvedValueOnce({
          blob: new Blob(["[]"], { type: "application/json" }),
          filename: "runs-export.json",
          truncated: true,
          totalMatched: 6200,
        });

      renderPage();

      // Open Export dropdown and trigger CSV export.
      const exportBtn = screen.getByRole("button", { name: /Export/i });
      fireEvent.pointerDown(exportBtn);
      fireEvent.click(exportBtn);
      const csvItem = await screen.findByRole("menuitem", { name: "Export CSV" });
      fireEvent.click(csvItem);

      await waitFor(() =>
        expect(successSpy).toHaveBeenCalledWith("Exported 12 runs as CSV."),
      );
      expect(mockTriggerBlobDownload).toHaveBeenCalledTimes(1);

      // Trigger truncated JSON export.
      fireEvent.pointerDown(exportBtn);
      fireEvent.click(exportBtn);
      const jsonItem = await screen.findByRole("menuitem", { name: "Export JSON" });
      fireEvent.click(jsonItem);

      await waitFor(() =>
        expect(warningSpy).toHaveBeenCalledWith(
          expect.stringContaining("Export capped at 5,000 runs"),
        ),
      );

      successSpy.mockRestore();
      warningSpy.mockRestore();
    });
  });

  describe("URL filter persistence, scoped scoreline, and inline search clear", () => {
    it("initializes controls, chips, table query, and scoped Scoreline from a bookmarked URL", () => {
      mockUseRuns.mockReturnValue({
        data: [
          makeRun({
            filename: "rel-1.json",
            run_id: "timeout-1",
            workflow_name: "release-deploy",
            status: "failed",
          }),
        ],
        totalMatched: 12,
        isLoading: false,
      });
      mockUseRunsSummary.mockImplementation(
        (opts?: { workflow?: string; q?: string; since?: string }) => {
          if (opts?.workflow === "release-deploy" && opts?.q === "timeout" && opts?.since) {
            return {
              data: {
                total_runs: 34,
                success: 22,
                failed: 12,
                running: 0,
                cancelled: 0,
                avg_duration_ms: 6400,
                workflows: ["release-deploy"],
              },
            };
          }
          return {
            data: {
              total_runs: 500,
              success: 450,
              failed: 50,
              running: 0,
              cancelled: 0,
              avg_duration_ms: 2100,
              workflows: ["release-deploy", "other_flow"],
            },
          };
        },
      );

      renderPage(["/runs?status=failed&workflow=release-deploy&range=7d&q=timeout"]);

      expect(screen.getByLabelText("Filter by status")).toHaveValue("failed");
      expect(screen.getByLabelText("Filter by workflow")).toHaveValue("release-deploy");
      expect(screen.getByLabelText("Filter by date range")).toHaveValue("7d");
      expect(
        screen.getByLabelText("Search runs by workflow name or run ID"),
      ).toHaveValue("timeout");

      const activeBar = screen.getByLabelText("Active filters");
      expect(activeBar).toHaveTextContent("Status: Failed");
      expect(activeBar).toHaveTextContent("Workflow: release-deploy");
      expect(activeBar).toHaveTextContent("Date: Last 7d");
      expect(activeBar).toHaveTextContent('Search: "timeout"');

      expect(mockUseRuns).toHaveBeenLastCalledWith(
        "release-deploy",
        expect.objectContaining({
          status: "failed",
          q: "timeout",
          since: expect.any(String),
        }),
      );

      expect(screen.getByTestId("runs-scoreline-scope")).toHaveTextContent(
        "Filtered scope · workflow, date, and search · table narrowed to failed",
      );
      const strip = screen.getByRole("region", { name: "run statistics" });
      expect(strip).toHaveTextContent("34");
      expect(strip).toHaveTextContent("22");
      expect(strip).toHaveTextContent("12");
      expect(strip).toHaveTextContent("6.4s");
      expect(strip).not.toHaveTextContent("500");
    });

    it("restores all four filters after navigating to a run detail page and back", async () => {
      mockUseRuns.mockReturnValue({
        data: [
          makeRun({
            filename: "fail-1.json",
            run_id: "timeout1",
            workflow_name: "release-deploy",
            status: "failed",
          }),
        ],
        totalMatched: 1,
        isLoading: false,
      });
      mockUseRunsSummary.mockReturnValue({
        data: {
          total_runs: 10,
          success: 6,
          failed: 4,
          running: 0,
          cancelled: 0,
          avg_duration_ms: 1500,
          workflows: ["release-deploy"],
        },
      });

      renderPage(["/runs"]);

      fireEvent.change(screen.getByLabelText("Filter by status"), {
        target: { value: "failed" },
      });
      fireEvent.change(screen.getByLabelText("Filter by workflow"), {
        target: { value: "release-deploy" },
      });
      fireEvent.change(screen.getByLabelText("Filter by date range"), {
        target: { value: "7d" },
      });
      fireEvent.change(
        screen.getByLabelText("Search runs by workflow name or run ID"),
        { target: { value: "timeout" } },
      );

      // Wait for debounced query to sync to URL before navigating away.
      await waitFor(() =>
        expect(mockUseRuns).toHaveBeenLastCalledWith(
          "release-deploy",
          expect.objectContaining({ status: "failed", q: "timeout", since: expect.any(String) }),
        ),
      );

      // Navigate to the run detail route, then go back.
      fireEvent.click(screen.getByRole("link", { name: "Open run timeout1" }));
      expect(screen.getByText("Run Detail Route")).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "Back to runs" }));

      expect(screen.getByLabelText("Filter by status")).toHaveValue("failed");
      expect(screen.getByLabelText("Filter by workflow")).toHaveValue("release-deploy");
      expect(screen.getByLabelText("Filter by date range")).toHaveValue("7d");
      expect(
        screen.getByLabelText("Search runs by workflow name or run ID"),
      ).toHaveValue("timeout");
    });

    it("keeps NoData placeholders in Scoreline while scopedSummary is loading", () => {
      mockUseRuns.mockReturnValue({
        data: [],
        totalMatched: 0,
        isLoading: false,
      });
      mockUseRunsSummary.mockImplementation((opts?: { workflow?: string }) => {
        if (opts?.workflow === "release-deploy") {
          return { data: undefined };
        }
        return {
          data: {
            total_runs: 250,
            success: 200,
            failed: 50,
            running: 0,
            cancelled: 0,
            avg_duration_ms: 3000,
            workflows: ["release-deploy"],
          },
        };
      });

      renderPage(["/runs?workflow=release-deploy"]);

      expect(screen.getByTestId("runs-scoreline-scope")).toHaveTextContent(
        "Filtered scope · workflow",
      );
      const strip = screen.getByRole("region", { name: "run statistics" });
      expect(within(strip).getAllByText("no data")).toHaveLength(4);
      expect(strip).not.toHaveTextContent("250");
      expect(strip).not.toHaveTextContent(/\b0\b/);
    });

    it("clears only the search query via the inline Clear search button and returns focus to input", () => {
      mockUseRuns.mockReturnValue({
        data: [
          makeRun({
            filename: "a.json",
            run_id: "timeout-1",
            workflow_name: "release-deploy",
            status: "failed",
          }),
        ],
        totalMatched: 1,
        isLoading: false,
      });

      renderPage(["/runs?status=failed&workflow=release-deploy&q=timeout"]);

      const searchInput = screen.getByLabelText(
        "Search runs by workflow name or run ID",
      );
      const clearBtn = screen.getByRole("button", { name: "Clear search" });
      fireEvent.click(clearBtn);

      expect(searchInput).toHaveValue("");
      expect(searchInput).toHaveFocus();
      expect(screen.queryByRole("button", { name: "Clear search" })).not.toBeInTheDocument();
      // Other active facets remain intact.
      expect(screen.getByLabelText("Filter by status")).toHaveValue("failed");
      expect(screen.getByLabelText("Filter by workflow")).toHaveValue("release-deploy");
    });

    it("shows All runs scope qualifier when unfiltered and notes status narrowing when only status is active", () => {
      mockUseRuns.mockReturnValue({ data: [makeRun()], isLoading: false });
      renderPage(["/runs"]);

      expect(screen.getByTestId("runs-scoreline-scope")).toHaveTextContent("All runs");

      fireEvent.change(screen.getByLabelText("Filter by status"), {
        target: { value: "failed" },
      });
      expect(screen.getByTestId("runs-scoreline-scope")).toHaveTextContent(
        "All runs · table narrowed to failed",
      );
    });
  });

  describe("multi-select bulk cancel and delete", () => {
    function mixedRuns(): RunSummary[] {
      return [
        makeRun({ filename: "r1.json", run_id: "run_1", status: "running", workflow_name: "eval_a" }),
        makeRun({ filename: "r2.json", run_id: "run_2", status: "failed", workflow_name: "eval_b" }),
        makeRun({ filename: "r3.json", run_id: "run_3", status: "running", workflow_name: "eval_c" }),
        makeRun({ filename: "r4.json", run_id: "run_4", status: "success", workflow_name: "eval_d" }),
      ];
    }

    it("supports selecting 3+ rows and toggles header select-all with indeterminate state", () => {
      mockUseRuns.mockReturnValue({ data: mixedRuns(), isLoading: false });
      renderPage();

      const selectAll = screen.getByRole("checkbox", { name: "Select all loaded runs" });
      expect(selectAll).toHaveAttribute("data-state", "unchecked");

      // Selecting 3 rows individually sets header checkbox to indeterminate and disables 2-run compare controls.
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_1" }));
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_2" }));
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_3" }));

      expect(selectAll).toHaveAttribute("data-state", "indeterminate");
      const bar = screen.getByTestId("runs-compare-bar");
      expect(bar).toHaveTextContent("3 runs selected");
      expect(bar).toHaveTextContent("2 active, 1 failed");
      expect(within(bar).getByRole("button", { name: "Compare 2 runs" })).toBeDisabled();
      expect(within(bar).queryByRole("button", { name: /Swap A\/B/i })).not.toBeInTheDocument();
      expect(within(bar).getByRole("button", { name: "Cancel selected (2)" })).toBeEnabled();
      expect(within(bar).getByRole("button", { name: "Delete selected (1)" })).toBeEnabled();

      // Clicking header select-all selects all 4 loaded rows.
      fireEvent.click(selectAll);
      expect(screen.getByRole("checkbox", { name: "Deselect all loaded runs" })).toHaveAttribute(
        "data-state",
        "checked",
      );
      expect(bar).toHaveTextContent("4 runs selected");

      // Clicking header select-all again clears all loaded rows.
      fireEvent.click(screen.getByRole("checkbox", { name: "Deselect all loaded runs" }));
      expect(screen.queryByTestId("runs-compare-bar")).not.toBeInTheDocument();
    });

    it("enables Cancel selected only when active runs are selected, confirms via AlertDialog, calls bulk-cancel, and shows inline result banner for skipped items", async () => {
      const mutateCancel = vi.fn().mockResolvedValue({
        succeeded: [{ id: "run_1", status: "succeeded" }],
        skipped: [{ id: "run_3", status: "skipped", reason: "Run already cancelled" }],
        failed: [],
        total: 2,
        succeeded_count: 1,
        skipped_count: 1,
        failed_count: 0,
      });
      mockUseBulkCancelRuns.mockReturnValue({
        mutateAsync: mutateCancel,
        isPending: false,
      });
      mockUseRuns.mockReturnValue({ data: mixedRuns(), isLoading: false });
      const successSpy = vi.spyOn(toast, "success");

      renderPage();

      // Only terminal run selected -> Cancel selected is disabled with explanation.
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_2" }));
      const bar = screen.getByTestId("runs-compare-bar");
      const disabledCancel = within(bar).getByRole("button", { name: "Cancel selected" });
      expect(disabledCancel).toBeDisabled();
      expect(disabledCancel).toHaveAttribute(
        "title",
        "Select at least 1 active run to cancel",
      );
      expect(disabledCancel).toHaveAccessibleDescription(
        "Select at least 1 active run to cancel",
      );

      // Select both active runs -> Cancel selected (2) enabled.
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_1" }));
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_3" }));
      const cancelBtn = within(bar).getByRole("button", { name: "Cancel selected (2)" });
      expect(cancelBtn).toBeEnabled();

      // Clicking Cancel selected opens confirmation dialog without firing mutation.
      fireEvent.click(cancelBtn);
      const dialog = await screen.findByRole("alertdialog");
      expect(dialog).toHaveTextContent("Stop 2 active runs?");
      expect(dialog).toHaveTextContent(/1 non-active run will be skipped/i);
      expect(mutateCancel).not.toHaveBeenCalled();

      // Backing out with Keep running cancels nothing.
      fireEvent.click(within(dialog).getByRole("button", { name: "Keep running" }));
      await waitFor(() => {
        expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
      });
      expect(mutateCancel).not.toHaveBeenCalled();

      // Re-open and confirm with Stop 2 runs.
      fireEvent.click(cancelBtn);
      const confirmDialog = await screen.findByRole("alertdialog");
      fireEvent.click(within(confirmDialog).getByRole("button", { name: "Stop 2 runs" }));

      await waitFor(() => {
        expect(mutateCancel).toHaveBeenCalledWith(["run_1", "run_3"]);
      });
      expect(successSpy).toHaveBeenCalledWith("Cancelled 1 run, 1 skipped.");
      await waitFor(() => {
        expect(screen.queryByTestId("runs-compare-bar")).not.toBeInTheDocument();
      });

      // Inline result banner stays visible with skipped run details until dismissed.
      const banner = screen.getByTestId("bulk-result-banner");
      expect(banner).toHaveTextContent("Bulk cancel completed: 1 cancelled, 1 skipped");
      expect(banner).toHaveTextContent("run_3 - Skipped: Run already cancelled");
      expect(within(banner).queryByRole("button", { name: "Select failed" })).not.toBeInTheDocument();

      fireEvent.click(within(banner).getByRole("button", { name: "Dismiss" }));
      expect(screen.queryByTestId("bulk-result-banner")).not.toBeInTheDocument();
    });

    it("snapshots active run IDs when opening bulk cancel dialog so live status changes do not alter targets", async () => {
      const mutateCancel = vi.fn().mockResolvedValue({
        succeeded: [
          { id: "run_1", status: "succeeded" },
          { id: "run_3", status: "succeeded" },
        ],
        skipped: [],
        failed: [],
        total: 2,
        succeeded_count: 2,
        skipped_count: 0,
        failed_count: 0,
      });
      mockUseBulkCancelRuns.mockReturnValue({
        mutateAsync: mutateCancel,
        isPending: false,
      });
      mockUseRuns.mockReturnValue({ data: mixedRuns(), isLoading: false });
      const successSpy = vi.spyOn(toast, "success");

      const { rerender } = render(
        <MemoryRouter initialEntries={["/runs"]}>
          <Routes>
            <Route path="/runs" element={<RunsPage />} />
          </Routes>
        </MemoryRouter>,
      );

      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_1" }));
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_2" }));
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_3" }));

      const bar = screen.getByTestId("runs-compare-bar");
      fireEvent.click(within(bar).getByRole("button", { name: "Cancel selected (2)" }));

      const dialog = await screen.findByRole("alertdialog");
      expect(dialog).toHaveTextContent("Stop 2 active runs?");

      // While the dialog is open, run_3 finishes and run_2 becomes running.
      mockUseRuns.mockReturnValue({
        data: [
          makeRun({ filename: "r1.json", run_id: "run_1", status: "running", workflow_name: "eval_a" }),
          makeRun({ filename: "r2.json", run_id: "run_2", status: "running", workflow_name: "eval_b" }),
          makeRun({ filename: "r3.json", run_id: "run_3", status: "success", workflow_name: "eval_c" }),
          makeRun({ filename: "r4.json", run_id: "run_4", status: "success", workflow_name: "eval_d" }),
        ],
        isLoading: false,
      });
      rerender(
        <MemoryRouter initialEntries={["/runs"]}>
          <Routes>
            <Route path="/runs" element={<RunsPage />} />
          </Routes>
        </MemoryRouter>,
      );

      // Confirming sends the exact snapshotted IDs (run_1 and run_3), not run_2.
      fireEvent.click(within(dialog).getByRole("button", { name: "Stop 2 runs" }));
      await waitFor(() => {
        expect(mutateCancel).toHaveBeenCalledWith(["run_1", "run_3"]);
      });

      // All succeeded -> concise success toast and no error banner.
      expect(successSpy).toHaveBeenCalledWith("Cancelled 2 runs.");
      expect(screen.queryByTestId("bulk-result-banner")).not.toBeInTheDocument();
    });

    it("renders per-run failed and skipped reasons with null fallback, supports Select failed, and clears banner on all-success action", async () => {
      const mutateCancel = vi
        .fn()
        .mockResolvedValueOnce({
          succeeded: [{ id: "run_1", status: "succeeded" }],
          skipped: [{ id: "run_4", status: "skipped", reason: null }],
          failed: [
            { id: "run_3", status: "failed", reason: "Worker connection timed out" },
          ],
          total: 3,
          succeeded_count: 1,
          skipped_count: 1,
          failed_count: 1,
        })
        .mockResolvedValueOnce({
          succeeded: [{ id: "run_3", status: "succeeded" }],
          skipped: [],
          failed: [],
          total: 1,
          succeeded_count: 1,
          skipped_count: 0,
          failed_count: 0,
        });
      mockUseBulkCancelRuns.mockReturnValue({
        mutateAsync: mutateCancel,
        isPending: false,
      });
      mockUseRuns.mockReturnValue({ data: mixedRuns(), isLoading: false });

      renderPage();

      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_1" }));
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_3" }));

      const bar = screen.getByTestId("runs-compare-bar");
      fireEvent.click(within(bar).getByRole("button", { name: "Cancel selected (2)" }));
      const dialog = await screen.findByRole("alertdialog");
      fireEvent.click(within(dialog).getByRole("button", { name: "Stop 2 runs" }));

      const banner = await screen.findByTestId("bulk-result-banner");
      expect(banner).toHaveTextContent(
        "Bulk cancel completed: 1 cancelled, 1 skipped, 1 failed",
      );
      expect(banner).toHaveTextContent(
        "run_3 - Failed: Worker connection timed out",
      );
      expect(banner).toHaveTextContent("run_4 - Skipped: No reason provided");

      // Clear selection, then use Select failed to re-select run_3.
      fireEvent.click(
        within(screen.getByTestId("runs-compare-bar")).getByRole("button", {
          name: "Clear",
        }),
      );
      expect(screen.queryByTestId("runs-compare-bar")).not.toBeInTheDocument();

      fireEvent.click(within(banner).getByRole("button", { name: "Select failed" }));
      const reselectedBar = screen.getByTestId("runs-compare-bar");
      expect(reselectedBar).toHaveTextContent("1 run selected");
      expect(screen.getByRole("checkbox", { name: "Select run run_3" })).toHaveAttribute(
        "data-state",
        "checked",
      );

      // Singular cancel dialog title & confirm -> all succeed -> banner clears.
      fireEvent.click(within(reselectedBar).getByRole("button", { name: "Cancel selected (1)" }));
      const singularDialog = await screen.findByRole("alertdialog");
      expect(singularDialog).toHaveTextContent("Stop 1 active run?");
      fireEvent.click(within(singularDialog).getByRole("button", { name: "Stop 1 run" }));

      await waitFor(() => {
        expect(screen.queryByTestId("bulk-result-banner")).not.toBeInTheDocument();
      });
    });

    it("opens AlertDialog confirmation before bulk delete, notes active runs skipped, and retains failed items on partial failure", async () => {
      const mutateDelete = vi.fn().mockResolvedValue({
        succeeded: [{ id: "r2.json", status: "succeeded" }],
        skipped: [],
        failed: [{ id: "r4.json", status: "failed", reason: "Run not found" }],
        total: 2,
        succeeded_count: 1,
        skipped_count: 0,
        failed_count: 1,
      });
      mockUseBulkDeleteRuns.mockReturnValue({
        mutateAsync: mutateDelete,
        isPending: false,
      });
      mockUseRuns.mockReturnValue({ data: mixedRuns(), isLoading: false });
      const warningSpy = vi.spyOn(toast, "warning");

      renderPage();

      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_1" }));
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_2" }));
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_4" }));

      const bar = screen.getByTestId("runs-compare-bar");
      fireEvent.click(within(bar).getByRole("button", { name: "Delete selected (2)" }));

      // Confirmation dialog warns about permanent deletion and active runs skipped.
      const dialog = await screen.findByRole("alertdialog");
      expect(dialog).toHaveTextContent("Delete 2 runs?");
      expect(dialog).toHaveTextContent(/cannot be recovered/i);
      expect(dialog).toHaveTextContent(/1 active run will be skipped/i);
      expect(mutateDelete).not.toHaveBeenCalled();

      fireEvent.click(within(dialog).getByRole("button", { name: "Delete 2 runs" }));

      await waitFor(() => {
        expect(mutateDelete).toHaveBeenCalledWith(["r2.json", "r4.json"]);
      });
      expect(warningSpy).toHaveBeenCalledWith("Deleted 1 run, 1 failed.");

      // Only the failed item (run_4) remains selected.
      await waitFor(() => {
        expect(screen.getByTestId("runs-compare-bar")).toHaveTextContent("1 run selected");
      });
      expect(screen.getByRole("checkbox", { name: "Select run run_4" })).toHaveAttribute(
        "data-state",
        "checked",
      );
      expect(screen.getByRole("checkbox", { name: "Select run run_2" })).toHaveAttribute(
        "data-state",
        "unchecked",
      );
    });

    it("disables bulk cancel and delete buttons with accessible explanations when apiDown is true", () => {
      mockApiAvailability.mockReturnValue({
        apiDown: true,
        checking: false,
        reason: "API unreachable",
      });
      mockUseRuns.mockReturnValue({ data: mixedRuns(), isLoading: false });
      renderPage();

      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_1" }));
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_2" }));

      const bar = screen.getByTestId("runs-compare-bar");
      const cancelBtn = within(bar).getByRole("button", { name: "Cancel selected (1)" });
      const deleteBtn = within(bar).getByRole("button", { name: "Delete selected (1)" });
      expect(cancelBtn).toBeDisabled();
      expect(cancelBtn).toHaveAttribute(
        "title",
        "Bulk cancel is unavailable while the API is unreachable",
      );
      expect(cancelBtn).toHaveAccessibleDescription(
        "Bulk cancel is unavailable while the API is unreachable",
      );
      expect(deleteBtn).toBeDisabled();
      expect(deleteBtn).toHaveAttribute(
        "title",
        "Bulk delete is unavailable while the API is unreachable",
      );
      expect(deleteBtn).toHaveAccessibleDescription(
        "Bulk delete is unavailable while the API is unreachable",
      );
    });

    it("exposes clear disabled explanations for selection rules on Compare 2 runs and Delete selected", () => {
      mockUseRuns.mockReturnValue({ data: mixedRuns(), isLoading: false });
      renderPage();

      // 1 active run selected -> Compare needs 2 runs, Delete needs active runs cancelled first.
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_1" }));
      const bar = screen.getByTestId("runs-compare-bar");
      const compareBtn = within(bar).getByRole("button", { name: "Compare 2 runs" });
      const deleteBtn = within(bar).getByRole("button", { name: "Delete selected" });
      expect(compareBtn).toBeDisabled();
      expect(compareBtn).toHaveAttribute("title", "Select 2 runs to compare");
      expect(compareBtn).toHaveAccessibleDescription("Select 2 runs to compare");
      expect(deleteBtn).toBeDisabled();
      expect(deleteBtn).toHaveAttribute("title", "Cancel active runs before deleting");
      expect(deleteBtn).toHaveAccessibleDescription("Cancel active runs before deleting");

      // 3 runs selected -> Compare requires exactly 2 runs and Swap A/B is hidden.
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_2" }));
      fireEvent.click(screen.getByRole("checkbox", { name: "Select run run_3" }));
      expect(compareBtn).toBeDisabled();
      expect(compareBtn).toHaveAttribute("title", "Select exactly 2 runs to compare");
      expect(compareBtn).toHaveAccessibleDescription("Select exactly 2 runs to compare");
      expect(within(bar).queryByRole("button", { name: /Swap A\/B/i })).not.toBeInTheDocument();
    });
  });
});
