import { render, screen, fireEvent, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import type { EvalComparisonResponse, RunSummary } from "../api/types";

const clientMocks = vi.hoisted(() => ({
  compareRuns: vi.fn(),
  listEvaluationRubrics: vi.fn(),
}));

vi.mock("../api/client", () => clientMocks);

const availability = vi.hoisted(() => ({
  current: { apiDown: false, checking: false, reason: undefined as string | undefined },
}));

vi.mock("../hooks/useApiAvailability", () => ({
  useApiAvailability: () => availability.current,
}));

import RunComparePanel from "../components/evaluations/RunComparePanel";

function renderPanel(
  runs: RunSummary[],
  query = "",
  isOpen = true,
): ReturnType<typeof render> {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const wrap = (ui: ReactNode) => (
    <QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>
  );
  const view = render(
    wrap(<RunComparePanel runs={runs} query={query} isOpen={isOpen} />),
  );
  return {
    ...view,
    rerender: (ui: ReactNode) => view.rerender(wrap(ui)),
  };
}

/** Helper to build a minimal run summary. */
function makeRun(
  overrides: Partial<RunSummary> & { filename: string }
): RunSummary {
  return {
    run_id: overrides.filename.replace(".json", ""),
    workflow_name: "review_flow",
    status: "success",
    success_rate: 1,
    total_duration_ms: 1200,
    step_count: 3,
    failed_step_count: 0,
    start_time: "2026-04-11T12:00:00Z",
    end_time: "2026-04-11T12:01:00Z",
    ...overrides,
  };
}

const RUN_A = makeRun({ filename: "run-1.json" });
const RUN_B = makeRun({ filename: "run-2.json" });

const COMPARISON: EvalComparisonResponse = {
  candidate_a: {
    filename: "run-1.json",
    run_id: "run-1",
    workflow_name: "review_flow",
    weighted_score: 84.2,
    overall_score: 82.0,
    grade: "B",
    passed: true,
    criteria: [],
  },
  candidate_b: {
    filename: "run-2.json",
    run_id: "run-2",
    workflow_name: "review_flow",
    weighted_score: 71.5,
    overall_score: 70.0,
    grade: "C",
    passed: false,
    criteria: [],
  },
  criteria_deltas: [
    { criterion: "correctness", score_a: 9.0, score_b: 7.5, delta: 1.5 },
    { criterion: "latency", score_a: 6.0, score_b: 8.0, delta: -2.0 },
    { criterion: "style", score_a: null, score_b: 7.0, delta: null },
  ],
  weighted_score_delta: 12.7,
  winner: "a",
  rubric_id: "review_default",
};

/** Select run A + run B and click compare. */
function pickAndCompare() {
  fireEvent.click(
    screen.getByRole("button", { name: /review_flow.*run-1.*for candidate A/i })
  );
  fireEvent.click(
    screen.getByRole("button", { name: /review_flow.*run-2.*for candidate B/i })
  );
  fireEvent.click(screen.getByRole("button", { name: "Compare runs" }));
}

describe("RunComparePanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    availability.current = { apiDown: false, checking: false, reason: undefined };
    clientMocks.listEvaluationRubrics.mockResolvedValue({
      rubrics: [
        {
          id: "code_review_v1",
          workflow: "code_review",
          label: "code_review_v1 (code_review)",
        },
        {
          id: "bug_resolution_v1",
          workflow: "bug_resolution",
          label: "bug_resolution_v1 (bug_resolution)",
        },
      ],
    });
  });

  it("renders the comparison result with winner accent and delta table", async () => {
    clientMocks.compareRuns.mockResolvedValue(COMPARISON);
    renderPanel([RUN_A, RUN_B]);

    // Wait for registered rubrics to populate the selector.
    const rubricSelect = screen.getByLabelText("Rubric");
    expect(rubricSelect).toHaveValue("");
    await waitFor(() =>
      expect(
        screen.getByRole("option", { name: "code_review_v1 (code_review)" }),
      ).toBeInTheDocument(),
    );

    // Select a registered rubric from the dropdown.
    fireEvent.change(rubricSelect, {
      target: { value: "code_review_v1" },
    });
    pickAndCompare();

    await screen.findByTestId("compare-result");
    // react-query passes the mutation context as a trailing argument.
    expect(clientMocks.compareRuns).toHaveBeenCalledWith(
      {
        run_a: "run-1.json",
        run_b: "run-2.json",
        rubric_id: "code_review_v1",
      },
      expect.anything()
    );

    // Candidate strip: weighted scores, grades, pass/fail pills.
    const candidateA = screen.getByTestId("candidate-a");
    const candidateB = screen.getByTestId("candidate-b");
    expect(within(candidateA).getByText("84.2")).toBeInTheDocument();
    expect(within(candidateB).getByText("71.5")).toBeInTheDocument();
    expect(within(candidateA).getByText("B")).toBeInTheDocument();
    expect(within(candidateB).getByText("C")).toBeInTheDocument();
    // Candidate outcomes use the shared status marker words.
    expect(within(candidateA).getByText("Passed")).toBeInTheDocument();
    expect(within(candidateB).getByText("Failed")).toBeInTheDocument();

    // Winner A carries the accent rule + tag; B stays neutral.
    expect(within(candidateA).getByText("winner")).toBeInTheDocument();
    expect(candidateA.className).toContain("border-el-accent-strong");
    expect(within(candidateB).queryByText("winner")).not.toBeInTheDocument();
    expect(candidateB.className).not.toContain("border-el-accent-strong");

    // Delta column: positive = A better (green), negative = worse (red),
    // null-safe em-dash.
    const correctness = screen.getByTestId("delta-correctness");
    expect(correctness).toHaveTextContent("+1.5");
    expect(correctness.className).toContain("text-el-success");
    const latency = screen.getByTestId("delta-latency");
    expect(latency).toHaveTextContent("-2.0");
    expect(latency.className).toContain("text-el-danger");
    expect(screen.getByTestId("delta-style")).toHaveTextContent("—");
  });

  it("renders a tie with both candidates neutral", async () => {
    clientMocks.compareRuns.mockResolvedValue({
      ...COMPARISON,
      weighted_score_delta: 0,
      winner: "tie",
    });
    renderPanel([RUN_A, RUN_B]);

    pickAndCompare();
    await screen.findByTestId("compare-result");

    expect(screen.queryByText("winner")).not.toBeInTheDocument();
    expect(screen.getByText("tie")).toBeInTheDocument();
    expect(screen.getByTestId("candidate-a").className).not.toContain(
      "border-el-accent-strong"
    );
    expect(screen.getByTestId("candidate-b").className).not.toContain(
      "border-el-accent-strong"
    );
  });

  it("disallows picking the same run for both candidates", () => {
    renderPanel([RUN_A, RUN_B]);

    fireEvent.click(
      screen.getByRole("button", { name: /review_flow.*run-1.*for candidate A/i })
    );
    expect(
      screen.getByRole("button", { name: /review_flow.*run-1.*for candidate B/i })
    ).toBeDisabled();
    // The compare action stays disabled until both slots are filled.
    expect(screen.getByRole("button", { name: "Compare runs" })).toBeDisabled();
  });

  it("allows searching runs beyond the old 8-run cap and hides raw filenames as primary labels", () => {
    const manyRuns = Array.from({ length: 12 }, (_, idx) =>
      makeRun({
        filename: `raw-run-file-${idx}.json`,
        run_id: `id00${idx}`,
        workflow_name: idx === 10 ? "legacy_eval_flow" : "review_flow",
      })
    );
    renderPanel(manyRuns, "legacy_eval_flow");

    const candidateABtn = screen.getByRole("button", {
      name: /legacy_eval_flow.*id0010.*for candidate A/i,
    });
    expect(candidateABtn).toBeInTheDocument();
    expect(candidateABtn).not.toHaveTextContent("raw-run-file-10.json");
  });

  it("renders the server detail with a remedy instead of the raw status line", async () => {
    clientMocks.compareRuns.mockRejectedValue(
      new Error('API 422: {"detail": "rubric not found"}')
    );
    renderPanel([RUN_A, RUN_B]);

    pickAndCompare();

    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(
        /comparison failed: rubric not found/i
      )
    );
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(/fix the input and try again/i);
    expect(alert).not.toHaveTextContent(/API 422/);
    expect(screen.queryByTestId("compare-result")).not.toBeInTheDocument();
  });

  it("explains an unreachable API with the just-dev remedy", async () => {
    clientMocks.compareRuns.mockRejectedValue(new TypeError("Failed to fetch"));
    renderPanel([RUN_A, RUN_B]);

    pickAndCompare();

    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(
        /can't reach the api server/i
      )
    );
    expect(screen.getByRole("alert")).toHaveTextContent(/just dev/);
  });

  it("disables compare with a visible reason while the API is down", () => {
    availability.current = {
      apiDown: true,
      checking: false,
      reason: "The API server is unreachable. Start it with `just dev`, then retry.",
    };
    renderPanel([RUN_A, RUN_B]);

    fireEvent.click(
      screen.getByRole("button", { name: /review_flow.*run-1.*for candidate A/i })
    );
    fireEvent.click(
      screen.getByRole("button", { name: /review_flow.*run-2.*for candidate B/i })
    );

    const compare = screen.getByRole("button", { name: "Compare runs" });
    expect(compare).toBeDisabled();
    expect(compare).toHaveAccessibleDescription(/API server is unreachable/);
    expect(screen.getByText(/API server is unreachable/)).toBeVisible();
    fireEvent.click(compare);
    expect(clientMocks.compareRuns).not.toHaveBeenCalled();
  });

  it("marks an absent candidate score as no data rather than 0.0", async () => {
    clientMocks.compareRuns.mockResolvedValue({
      ...COMPARISON,
      // A score the server could not compute (NaN on the wire) and no grade.
      candidate_b: {
        ...COMPARISON.candidate_b,
        weighted_score: Number.NaN,
        grade: "",
      },
    });
    renderPanel([RUN_A, RUN_B]);

    pickAndCompare();
    const candidateB = await screen.findByTestId("candidate-b");

    expect(within(candidateB).queryByText("0.0")).not.toBeInTheDocument();
    expect(within(candidateB).getAllByText("no data")).toHaveLength(2);
  });

  it("sends rubric_id: null for Default rubric and supports optional custom rubric ID", async () => {
    clientMocks.compareRuns.mockResolvedValue(COMPARISON);
    renderPanel([RUN_A, RUN_B]);

    pickAndCompare();
    await screen.findByTestId("compare-result");
    expect(clientMocks.compareRuns).toHaveBeenCalledWith(
      {
        run_a: "run-1.json",
        run_b: "run-2.json",
        rubric_id: null,
      },
      expect.anything(),
    );

    // Switch to custom rubric ID and verify trimmed value is sent.
    fireEvent.change(screen.getByLabelText("Rubric"), {
      target: { value: "__custom__" },
    });
    fireEvent.change(screen.getByLabelText("Custom rubric ID"), {
      target: { value: "  custom_strict_v2  " },
    });
    fireEvent.click(screen.getByRole("button", { name: "Compare runs" }));

    await waitFor(() =>
      expect(clientMocks.compareRuns).toHaveBeenLastCalledWith(
        {
          run_a: "run-1.json",
          run_b: "run-2.json",
          rubric_id: "custom_strict_v2",
        },
        expect.anything(),
      ),
    );
  });

  it("filters Candidate A and Candidate B independently while keeping pinned summary chips visible", () => {
    const codeReviewRun = makeRun({
      filename: "cr-1.json",
      run_id: "a4f29b",
      workflow_name: "code_review",
      evaluation_score: 91,
      evaluation_grade: "A",
    });
    const prTriageRun = makeRun({
      filename: "pt-1.json",
      run_id: "91c80e",
      workflow_name: "pr_triage",
      evaluation_score: null,
      evaluation_grade: null,
    });
    renderPanel([codeReviewRun, prTriageRun]);

    // Pick Candidate A, then search Candidate B for a completely different workflow.
    fireEvent.click(
      screen.getByRole("button", { name: /code_review.*a4f29b.*for candidate A/i }),
    );
    fireEvent.change(screen.getByLabelText("Search Candidate B"), {
      target: { value: "pr_triage" },
    });

    // Candidate A's list is NOT filtered by Candidate B's search box.
    expect(
      screen.getByRole("button", { name: /code_review.*a4f29b.*for candidate A/i }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /code_review.*a4f29b.*for candidate B/i }),
    ).not.toBeInTheDocument();

    // Pick Candidate B and verify both pinned chips stay visible with remove buttons.
    fireEvent.click(
      screen.getByRole("button", { name: /pr_triage.*91c80e.*for candidate B/i }),
    );
    const chipA = screen.getByTestId("pinned-candidate-a");
    const chipB = screen.getByTestId("pinned-candidate-b");
    expect(chipA).toHaveTextContent("code_review · a4f29b · A");
    expect(chipB).toHaveTextContent("pr_triage · 91c80e · Unscored");

    // Removing Candidate A clears its chip and disables Compare runs.
    fireEvent.click(screen.getByRole("button", { name: "Remove Candidate A" }));
    expect(screen.queryByTestId("pinned-candidate-a")).not.toBeInTheDocument();
    expect(screen.getByTestId("pinned-candidate-b")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Compare runs" })).toBeDisabled();
  });

  it("clears prior comparison results immediately when Candidate A, Candidate B, rubric, or custom rubric changes", async () => {
    const runC = makeRun({ filename: "run-3.json" });
    clientMocks.compareRuns.mockResolvedValue(COMPARISON);
    renderPanel([RUN_A, RUN_B, runC]);

    // 1. Run comparison then change Candidate B -> clears result & shows hint.
    pickAndCompare();
    await screen.findByTestId("compare-result");

    fireEvent.click(
      screen.getByRole("button", { name: /review_flow.*run-3.*for candidate B/i }),
    );
    expect(screen.queryByTestId("compare-result")).not.toBeInTheDocument();
    expect(
      screen.getByText(
        "Selection changed — click Compare runs to score this pair.",
      ),
    ).toBeInTheDocument();

    // 2. Re-compare then change Candidate A -> clears result.
    fireEvent.click(screen.getByRole("button", { name: "Compare runs" }));
    await screen.findByTestId("compare-result");
    fireEvent.click(
      screen.getByRole("button", { name: /review_flow.*run-2.*for candidate A/i }),
    );
    expect(screen.queryByTestId("compare-result")).not.toBeInTheDocument();

    // 3. Re-compare then change rubric selector -> clears result.
    fireEvent.click(screen.getByRole("button", { name: "Compare runs" }));
    await screen.findByTestId("compare-result");
    fireEvent.change(screen.getByLabelText("Rubric"), {
      target: { value: "__custom__" },
    });
    expect(screen.queryByTestId("compare-result")).not.toBeInTheDocument();

    // 4. Re-compare with custom rubric then edit custom rubric input -> clears result.
    fireEvent.change(screen.getByLabelText("Custom rubric ID"), {
      target: { value: "strict_v1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Compare runs" }));
    await screen.findByTestId("compare-result");
    fireEvent.change(screen.getByLabelText("Custom rubric ID"), {
      target: { value: "strict_v2" },
    });
    expect(screen.queryByTestId("compare-result")).not.toBeInTheDocument();
  });

  it("clears prior comparison error alerts on input changes and on drawer close", async () => {
    const runC = makeRun({ filename: "run-3.json" });
    clientMocks.compareRuns.mockRejectedValue(
      new Error('API 422: {"detail": "rubric mismatch"}'),
    );
    const { rerender } = renderPanel([RUN_A, RUN_B, runC], "", true);

    pickAndCompare();
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(/rubric mismatch/i),
    );

    // Changing Candidate B clears the error alert immediately.
    fireEvent.click(
      screen.getByRole("button", { name: /review_flow.*run-3.*for candidate B/i }),
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    // Trigger error again, then close and reopen drawer via isOpen prop -> error cleared, selections preserved.
    fireEvent.click(screen.getByRole("button", { name: "Compare runs" }));
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(/rubric mismatch/i),
    );

    rerender(<RunComparePanel runs={[RUN_A, RUN_B, runC]} isOpen={false} />);
    rerender(<RunComparePanel runs={[RUN_A, RUN_B, runC]} isOpen={true} />);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByTestId("pinned-candidate-a")).toBeInTheDocument();
    expect(screen.getByTestId("pinned-candidate-b")).toBeInTheDocument();
  });
});
